"""FastAPI application entrypoint for PetroTwin (T44)."""

from __future__ import annotations

import json
import csv
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

logger = logging.getLogger("petrotwin.api")


def _parse_cors_origins() -> list[str]:
    raw = os.environ.get("PETROTWIN_CORS_ORIGINS", "*").strip()
    if not raw or raw == "*":
        return ["*"]
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    return origins or ["*"]

from backend.app.schemas import (
    ForecastRequest,
    ForecastResponse,
    HealthResponse,
    LiveResponse,
    ReadyResponse,
    ReconcileRequest,
    ReconciliationHistoryResponse,
    TaxScenarioRequest,
)
from petrotwin.tax_engine import TAX_ENGINE_VERSION, TaxPolicyEngine
from backend.app.service import PetroTwinForecastService


def create_app(service: PetroTwinForecastService | None = None) -> FastAPI:
    """Application factory supporting dependency injection for unit/integration tests."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not hasattr(app.state, "service") or app.state.service is None:
            cfg_path = os.environ.get("PETROTWIN_MLOPS_CONFIG", "configs/mlops.yaml")
            app.state.service = PetroTwinForecastService(config_path=cfg_path, auto_load=True)
        try:
            yield
        finally:
            svc: PetroTwinForecastService | None = getattr(app.state, "service", None)
            if svc is not None:
                svc.close()

    app = FastAPI(
        title="PetroTwin Forecasting & Monitoring API",
        version="1.0.0",
        description=(
            "Vietnamese domestic fuel price forecasting API serving verified SARIMAX model packages "
            "(Price forecast + Rule-based Tax Policy Engine V2 + Market & BOG scenarios) and monitoring."
        ),
        lifespan=lifespan,
    )

    if service is not None:
        app.state.service = service

    @app.middleware("http")
    async def _structured_request_logging(request: Request, call_next: Any) -> Any:
        req_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled API error on %s %s", request.method, request.url.path)
            response = JSONResponse(
                status_code=500,
                content={
                    "error": {
                        "code": "INTERNAL_SERVER_ERROR",
                        "message": "Internal server error.",
                        "details": {},
                    }
                },
            )
        duration_ms = max(0, round((time.perf_counter() - t0) * 1000))
        response.headers["X-Request-ID"] = req_id
        logger.info(
            json.dumps(
                {
                    "event": "http_request",
                    "request_id": req_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                }
            )
        )
        return response

    cors_origins = _parse_cors_origins()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=cors_origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _get_service(request: Request) -> PetroTwinForecastService:
        svc: PetroTwinForecastService | None = getattr(request.app.state, "service", None)
        if svc is None:
            raise HTTPException(
                status_code=503,
                detail="PetroTwinForecastService is not initialized.",
            )
        return svc

    @app.exception_handler(ValueError)
    async def _value_error_handler(_request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"error": {"code": "BAD_REQUEST", "message": str(exc), "details": {}}},
        )

    @app.exception_handler(RuntimeError)
    async def _runtime_error_handler(_request: Request, exc: RuntimeError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"error": {"code": "SERVICE_UNAVAILABLE", "message": str(exc), "details": {}}},
        )

    @app.exception_handler(Exception)
    async def _unhandled_error_handler(request: Request, _exc: Exception) -> JSONResponse:
        logger.exception("Unhandled API error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "Internal server error.",
                    "details": {},
                }
            },
        )

    @app.get("/live", response_model=LiveResponse, tags=["System"])
    def live(request: Request) -> dict[str, Any]:
        svc: PetroTwinForecastService | None = getattr(request.app.state, "service", None)
        if svc is not None:
            return svc.get_liveness()
        from datetime import UTC, datetime

        return {
            "alive": True,
            "status": "alive",
            "service": "petrotwin-api",
            "checked_at_utc": datetime.now(UTC).isoformat(),
        }

    @app.get("/health", response_model=HealthResponse, tags=["System"])
    def health(request: Request) -> dict[str, Any]:
        return _get_service(request).get_health()

    @app.get(
        "/ready",
        response_model=ReadyResponse,
        responses={503: {"description": "Model package is not loaded or failed verification."}},
        tags=["System"],
    )
    def ready(request: Request) -> Any:
        readiness = _get_service(request).get_readiness()
        if not readiness["ready"]:
            return JSONResponse(
                status_code=503,
                content={
                    **readiness,
                    "error": {
                        "code": "SERVICE_UNAVAILABLE",
                        "message": readiness["reason"] or "Model package not loaded.",
                        "details": {},
                    },
                },
            )
        return readiness

    @app.get("/status", tags=["System"])
    def status(request: Request) -> dict[str, Any]:
        return _get_service(request).get_status()

    @app.get("/api/v1/products", tags=["Reference"])
    def list_products(request: Request) -> dict[str, Any]:
        return _get_service(request).get_products_overview()

    @app.post("/api/v1/forecast", response_model=ForecastResponse, tags=["Forecast"])
    def create_forecast(payload: ForecastRequest, request: Request) -> dict[str, Any]:
        svc = _get_service(request)
        return svc.predict_unified(
            product_ids=payload.product_ids,
            target_effective_at_local=payload.target_effective_at_local,
            brent_usd_per_barrel=payload.brent_usd_per_barrel,
            brent_observation_date=payload.brent_observation_date,
            wti_usd_per_barrel=payload.wti_usd_per_barrel,
            wti_observation_date=payload.wti_observation_date,
            usd_vnd_rate=payload.usd_vnd_rate,
            fx_observation_date=payload.fx_observation_date,
            model_role=payload.model_role,
            persist_to_log=payload.persist_to_log,
            trigger_source=payload.trigger_source,
        )

    @app.get("/api/v1/forecasts/latest", tags=["Forecast"])
    def latest_forecasts(
        request: Request,
        model_role: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return _get_service(request).get_latest_forecasts(model_role=model_role)

    @app.get("/api/v1/forecasts/history", tags=["Forecast"])
    def forecast_history(
        request: Request,
        product_id: str | None = Query(default=None),
        limit: int = Query(default=500, ge=1, le=5000),
        official_tail: int = Query(default=500, ge=5, le=2000),
    ) -> dict[str, Any]:
        return _get_service(request).get_forecast_history(
            product_id=product_id, limit=limit, official_tail=official_tail
        )

    @app.get("/api/v1/monitoring/metrics", tags=["Monitoring"])
    def monitoring_metrics(
        request: Request,
        product_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return _get_service(request).get_monitoring_metrics(product_id=product_id)

    @app.get("/api/v1/monitoring/model-state", tags=["Monitoring"])
    def monitoring_model_state(
        request: Request,
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        return _get_service(request).get_model_state_diagnostics(refresh=refresh)

    @app.post("/api/v1/monitoring/reconcile", tags=["Monitoring"])
    def reconcile_actuals(
        request: Request,
        payload: ReconcileRequest | None = None,
    ) -> dict[str, Any]:
        tol = payload.tolerance_hours if payload is not None else 48.0
        return _get_service(request).run_reconciliation(tolerance_hours=tol)

    @app.get(
        "/api/v1/monitoring/reconciliation/history",
        response_model=ReconciliationHistoryResponse,
        tags=["Monitoring"],
    )
    def reconciliation_history(
        request: Request,
        limit: int = Query(default=50, ge=1, le=500),
    ) -> dict[str, Any]:
        return _get_service(request).get_reconciliation_history(limit=limit)

    _tax_cache: dict[str, Any] = {"engine_key": None, "engine": None, "history_key": None, "history_rows": None, "crude_key": None, "crude_series": None}

    def _repo_root(request: Request | None = None) -> Path:
        if request is not None:
            svc: PetroTwinForecastService | None = getattr(request.app.state, "service", None)
            if svc is not None and getattr(svc, "repo_root", None):
                return Path(svc.repo_root)
        return Path.cwd()

    def _get_tax_engine(request: Request | None = None) -> TaxPolicyEngine:
        csv_path = _repo_root(request) / "data/processed/taxes/tax_policy_history.csv"
        if not csv_path.is_file():
            raise HTTPException(status_code=503, detail="Historical tax policy dataset unavailable.")
        key = (str(csv_path), csv_path.stat().st_mtime_ns)
        if _tax_cache["engine_key"] != key or _tax_cache["engine"] is None:
            _tax_cache["engine"] = TaxPolicyEngine.from_csv(csv_path)
            _tax_cache["engine_key"] = key
        return _tax_cache["engine"]

    def _load_tax_history_rows(request: Request) -> list[dict[str, Any]]:
        csv_path = _repo_root(request) / "data/processed/taxes/tax_policy_history.csv"
        if not csv_path.is_file():
            raise HTTPException(status_code=503, detail="Historical tax policy dataset unavailable.")
        key = (str(csv_path), csv_path.stat().st_mtime_ns)
        if _tax_cache["history_key"] != key or _tax_cache["history_rows"] is None:
            parsed: list[dict[str, Any]] = []
            with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    parsed.append({
                        "policy_id": r.get("policy_id"),
                        "fuel_type": r.get("fuel_type"),
                        "tax_type": r.get("tax_type"),
                        "import_tax_regime": r.get("import_tax_regime") or "N/A",
                        "tax_rate": float(r["tax_rate"]) if (r.get("tax_rate") or "").strip() else None,
                        "tax_amount": float(r["tax_amount"]) if (r.get("tax_amount") or "").strip() else None,
                        "tax_unit": r.get("tax_unit") or None,
                        "tax_status": r.get("tax_status") or "unverified",
                        "verification_status": r.get("verification_status") or "unverified",
                        "effective_from": r.get("effective_from") or None,
                        "effective_to": r.get("effective_to") or None,
                        "published_date": r.get("published_date") or r.get("issued_date") or None,
                        "document_number": r.get("document_number") or None,
                        "source_url": r.get("source_url") or None,
                    })
            _tax_cache["history_rows"] = parsed
            _tax_cache["history_key"] = key
        return _tax_cache["history_rows"]

    def _load_crude_series(request: Request) -> list[dict[str, Any]]:
        daily_path = _repo_root(request) / "data/processed/crude_oil_daily.csv"
        if not daily_path.is_file():
            raise HTTPException(status_code=503, detail="Crude oil daily dataset unavailable.")
        key = (str(daily_path), daily_path.stat().st_mtime_ns)
        if _tax_cache["crude_key"] != key or _tax_cache["crude_series"] is None:
            series: list[dict[str, Any]] = []
            with daily_path.open("r", encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    b = float(r["brent_price"]) if (r.get("brent_price") or "").strip() else None
                    w = float(r["wti_price"]) if (r.get("wti_price") or "").strip() else None
                    fx = float(r["usd_vnd"]) if (r.get("usd_vnd") or "").strip() else None
                    sp = float(r["brent_wti_spread"]) if (r.get("brent_wti_spread") or "").strip() else None
                    if b is None and w is None:
                        continue
                    series.append({
                        "date": r["date"],
                        "brent_spot": b,
                        "wti_spot": w,
                        "brent_wti_spread": sp,
                        "usd_vnd": fx,
                    })
            _tax_cache["crude_series"] = series
            _tax_cache["crude_key"] = key
        return _tax_cache["crude_series"]

    @app.get("/api/v1/tax-policy/{product_id}", tags=["Tax Policy V2"])
    def get_tax_policy_snapshot(
        product_id: str,
        request: Request,
        target_date: str = Query(..., description="ISO date YYYY-MM-DD"),
        as_of_date: str | None = Query(default=None, description="Point-in-time knowledge date YYYY-MM-DD"),
    ) -> dict[str, Any]:
        engine = _get_tax_engine(request)
        snap = engine.resolve_snapshot(product_id, target_date=target_date, as_of_date=as_of_date)
        is_e10 = product_id == "gasoline_e10_ron95_iii"
        return {
            "tax_engine_version": TAX_ENGINE_VERSION,
            "product_id": product_id,
            "is_e10_provisional": is_e10,
            "e10_release_policy": (
                {
                    "status": "provisional",
                    "approved_for_production_promotion": False,
                    "note": "Experimental/provisional RON95 transfer model (short actual E10 history since 2025-07-31).",
                }
                if is_e10
                else None
            ),
            "snapshot": snap.to_dict(),
        }

    @app.get("/api/v1/tax-history/{product_id}", tags=["Tax Policy V2"])
    def get_tax_policy_history(
        product_id: str,
        request: Request,
        tax_type: str | None = Query(default=None, description="Optional filter: VAT, EPT, SCT, IMPORT_DUTY"),
    ) -> dict[str, Any]:
        all_rows = _load_tax_history_rows(request)
        tt_filter = tax_type.upper() if tax_type else None
        rows = [
            r for r in all_rows
            if r.get("fuel_type") == product_id and (tt_filter is None or r.get("tax_type") == tt_filter)
        ]
        rows.sort(key=lambda x: (x["tax_type"] or "", x["effective_from"] or ""))
        return {
            "tax_engine_version": TAX_ENGINE_VERSION,
            "product_id": product_id,
            "count": len(rows),
            "policies": rows,
        }

    @app.get("/api/v1/market/crude-oil", tags=["Market"])
    def get_crude_oil_market(
        request: Request,
        limit: int = Query(default=365, ge=7, le=3500),
    ) -> dict[str, Any]:
        series = _load_crude_series(request)
        sliced = series[-limit:]
        latest_brent = next((x for x in reversed(series) if x["brent_spot"] is not None), None)
        latest_wti = next((x for x in reversed(series) if x["wti_spot"] is not None), None)
        latest_fx = next((x for x in reversed(series) if x["usd_vnd"] is not None), None)
        return {
            "provider": "EIA/FRED Official Spot",
            "instrument_type": "spot",
            "brent_series_id": "DCOILBRENTEU",
            "wti_series_id": "DCOILWTICO",
            "unit": "USD/barrel",
            "latest": {
                "brent_spot": latest_brent["brent_spot"] if latest_brent else None,
                "brent_date": latest_brent["date"] if latest_brent else None,
                "wti_spot": latest_wti["wti_spot"] if latest_wti else None,
                "wti_date": latest_wti["date"] if latest_wti else None,
                "brent_wti_spread": (
                    round(latest_brent["brent_spot"] - latest_wti["wti_spot"], 4)
                    if (latest_brent and latest_wti and latest_brent["brent_spot"] is not None and latest_wti["wti_spot"] is not None)
                    else None
                ),
                "usd_vnd": latest_fx["usd_vnd"] if latest_fx else None,
                "fx_date": latest_fx["date"] if latest_fx else None,
            },
            "count": len(sliced),
            "series": sliced,
        }

    @app.post("/api/v1/tax-scenario", tags=["Tax Policy V2"])
    def simulate_tax_scenario(payload: TaxScenarioRequest, request: Request) -> dict[str, Any]:
        engine = _get_tax_engine(request)
        result = engine.simulate_scenario(
            scenario_name=payload.scenario_name,
            fuel_type=payload.product_id,
            target_date=payload.target_date,
            baseline_forecast_vnd=payload.baseline_forecast_vnd,
            as_of_date=payload.as_of_date,
            hypothetical_vat_rate=payload.hypothetical_vat_rate,
            hypothetical_ept_amount=payload.hypothetical_ept_amount,
            hypothetical_sct_rate=payload.hypothetical_sct_rate,
            hypothetical_import_duty_rate=payload.hypothetical_import_duty_rate,
            cif_vnd=payload.cif_vnd,
            cif_plus_import_duty_vnd=payload.cif_plus_import_duty_vnd,
        )
        return result.to_dict()

    def _load_backtest_rows(request: Request) -> list[dict[str, Any]]:
        root = _repo_root(request)
        oof_path = root / "reports/t31/selected_oof_predictions.csv"
        v2_path = root / "reports/v2_sarimax/window_optimization/forecast_predictions.csv"
        key = (
            str(oof_path),
            oof_path.stat().st_mtime_ns if oof_path.is_file() else 0,
            str(v2_path),
            v2_path.stat().st_mtime_ns if v2_path.is_file() else 0,
        )
        if _tax_cache.get("backtest_key") == key and _tax_cache.get("backtest_rows") is not None:
            return _tax_cache["backtest_rows"]

        rows: list[dict[str, Any]] = []
        if oof_path.is_file():
            with oof_path.open("r", encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    if r.get("model_name") != "sarimax" or r.get("mode") != "expanding":
                        continue
                    try:
                        y_pred = float(r["y_pred"])
                        y_true = float(r["y_true"])
                    except (KeyError, ValueError, TypeError):
                        continue
                    eff = str(r.get("effective_at_local") or "").strip()
                    origin = str(r.get("forecast_origin_local") or eff).strip()
                    pid = str(r.get("product_id") or "").strip()
                    abs_err = abs(y_pred - y_true)
                    rows.append({
                        "forecast_id": f"oof_{pid}_{eff[:10]}",
                        "batch_id": f"t31_{r.get('fold_id', 'oof')}",
                        "forecasted_at_utc": origin.replace(" ", "T"),
                        "target_effective_at_local": eff.replace(" ", "T"),
                        "product_id": pid,
                        "unit_code": str(r.get("unit_code") or "VND/liter"),
                        "horizon": int(float(r.get("horizon") or 1)),
                        "model_version": str(r.get("model_version") or "sarimax-t31-oof"),
                        "model_role": "backtest_oof",
                        "trigger_source": "training_oof_validation",
                        "latest_domestic_price": float(r["y_prev"]) if (r.get("y_prev") or "").strip() else None,
                        "scenario_no_bog": round(y_pred, 2),
                        "scenario_with_bog": None,
                        "assumed_bog_amount": None,
                        "bog_probability": None,
                        "actual_price": round(y_true, 2),
                        "abs_error": round(abs_err, 2),
                        "used_fallback": str(r.get("used_fallback") or "").strip().lower() == "true",
                        "status": "backtest_oof",
                    })

        if v2_path.is_file():
            with v2_path.open("r", encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    try:
                        y_pred = float(r.get("opt_tax_pred") or r.get("w4_tax_pred") or r.get("opt_pred") or "")
                        y_true = float(r["y_true"])
                    except (KeyError, ValueError, TypeError):
                        continue
                    t_date = str(r.get("target_date") or "").strip()[:10]
                    pid = str(r.get("product_id") or "").strip()
                    abs_err = abs(y_pred - y_true)
                    rows.append({
                        "forecast_id": f"v2_{pid}_{t_date}",
                        "batch_id": f"v2_{r.get('selected_strategy', 'w4')}",
                        "forecasted_at_utc": f"{t_date}T14:59:59+07:00",
                        "target_effective_at_local": f"{t_date}T15:00:00+07:00",
                        "product_id": pid,
                        "unit_code": "VND/kg" if pid == "fuel_oil_35s" else "VND/liter",
                        "horizon": 1,
                        "model_version": f"sarimax-v2-{r.get('selected_strategy', 'W4')}",
                        "model_role": "backtest_2026",
                        "trigger_source": "v2_retrospective_2026",
                        "latest_domestic_price": float(r["y_prev"]) if (r.get("y_prev") or "").strip() else None,
                        "scenario_no_bog": round(y_pred, 2),
                        "scenario_with_bog": None,
                        "assumed_bog_amount": None,
                        "bog_probability": None,
                        "actual_price": round(y_true, 2),
                        "abs_error": round(abs_err, 2),
                        "status": "backtest_2026",
                    })

        rows.sort(key=lambda x: x["target_effective_at_local"])
        _tax_cache["backtest_rows"] = rows
        _tax_cache["backtest_key"] = key
        return rows

    def _load_v3_backtest_rows(request: Request, *, unified: bool = True) -> list[dict[str, Any]]:
        root = _repo_root(request)
        oof_rows = [r for r in _load_backtest_rows(request) if r["status"] == "backtest_oof"]
        v3_path = root / "reports/v3_direct/v3_predictions_2026.csv"
        cache_tag = "unified_bt" if unified else "v3_bt"
        key = (
            str(v3_path),
            v3_path.stat().st_mtime_ns if v3_path.is_file() else 0,
            _tax_cache.get("backtest_key"),
            unified,
        )
        if _tax_cache.get(f"{cache_tag}_key") == key and _tax_cache.get(f"{cache_tag}_rows") is not None:
            return _tax_cache[f"{cache_tag}_rows"]

        rows = list(oof_rows)
        col = "unified_pred" if unified else "v3_pred"
        status_label = "backtest_unified_2026" if unified else "backtest_v3_2026"
        model_ver = "petrotwin-unified-v2-v3.1" if unified else "v3.1-direct-dy-adaptive"
        prefix = "uni" if unified else "v3"
        if v3_path.is_file():
            with v3_path.open("r", encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    try:
                        y_pred = float(r.get(col) or r["v3_pred"])
                        y_true = float(r["y_true"])
                    except (KeyError, ValueError, TypeError):
                        continue
                    t_date = str(r.get("target_date") or "").strip()[:10]
                    pid = str(r.get("product_id") or "").strip()
                    def _opt_float(val: str | None) -> float | None:
                        s = (val or "").strip()
                        if not s:
                            return None
                        try:
                            return round(float(s), 2)
                        except ValueError:
                            return None

                    rows.append({
                        "forecast_id": f"{prefix}_{pid}_{t_date}",
                        "batch_id": "unified_v2_v31" if unified else "v3_direct_adaptive",
                        "forecasted_at_utc": f"{t_date}T14:59:59+07:00",
                        "target_effective_at_local": f"{t_date}T15:00:00+07:00",
                        "product_id": pid,
                        "unit_code": "VND/kg" if pid == "fuel_oil_35s" else "VND/liter",
                        "horizon": 1,
                        "model_version": model_ver,
                        "model_role": status_label,
                        "trigger_source": "unified_adaptive_v2_v31" if unified else "v3_direct_adaptive_2026",
                        "latest_domestic_price": float(r["y_prev"]) if (r.get("y_prev") or "").strip() else None,
                        "scenario_no_bog": round(y_pred, 2),
                        "scenario_with_bog": None,
                        "assumed_bog_amount": None,
                        "bog_probability": None,
                        "actual_price": round(y_true, 2),
                        "abs_error": round(abs(y_pred - y_true), 2),
                        "w_v3": _opt_float(r.get("w_v3")),
                        "pi80_low": _opt_float(r.get("pi80_low")),
                        "pi80_high": _opt_float(r.get("pi80_high")),
                        "pi90_low": _opt_float(r.get("pi90_low")),
                        "pi90_high": _opt_float(r.get("pi90_high")),
                        "status": status_label,
                    })
        rows.sort(key=lambda x: x["target_effective_at_local"])
        _tax_cache[f"{cache_tag}_rows"] = rows
        _tax_cache[f"{cache_tag}_key"] = key
        return rows

    @app.get("/api/v1/forecasts/backtest", tags=["Forecast"])
    def get_backtest_forecasts(
        request: Request,
        product_id: str | None = Query(default=None, description="Optional product_id filter"),
        source: str = Query(
            default="unified",
            description="2026 prediction source: unified (50/50 V2+V3.1), v3 (Direct Δy_t), or v2 (SARIMAX W4)",
        ),
    ) -> dict[str, Any]:
        src = source.lower()
        if src == "v2":
            all_rows = _load_backtest_rows(request)
        elif src == "v3":
            all_rows = _load_v3_backtest_rows(request, unified=False)
        else:
            all_rows = _load_v3_backtest_rows(request, unified=True)
        rows = [r for r in all_rows if product_id is None or r["product_id"] == product_id]
        # Fallback cleanly to V2 for products not in unified/V3 benchmark (e.g., E10)
        if src != "v2" and product_id and not any(r["status"] in ("backtest_unified_2026", "backtest_v3_2026") for r in rows):
            all_rows = _load_backtest_rows(request)
            rows = [r for r in all_rows if r["product_id"] == product_id]
        n = len(rows)
        fallback_excluded = sum(1 for r in rows if r.get("used_fallback"))
        eval_rows = [r for r in rows if r["actual_price"] is not None and not r.get("used_fallback")]
        eval_count = len(eval_rows)
        if eval_count > 0:
            errs = [r["scenario_no_bog"] - r["actual_price"] for r in eval_rows]
            abs_errs = [abs(e) for e in errs]
            sq_errs = [e * e for e in errs]
            pct_errs = [
                abs(r["scenario_no_bog"] - r["actual_price"]) / r["actual_price"] * 100.0
                for r in eval_rows
                if r["actual_price"] and r["actual_price"] > 0
            ]
            mae = round(sum(abs_errs) / len(abs_errs), 2) if abs_errs else None
            rmse = round((sum(sq_errs) / len(sq_errs)) ** 0.5, 2) if sq_errs else None
            mape = round(sum(pct_errs) / len(pct_errs), 2) if pct_errs else None
            bias = round(sum(errs) / len(errs), 2) if errs else None
            if len(errs) >= 2:
                mean_err = sum(errs) / len(errs)
                error_std = round((sum((e - mean_err) ** 2 for e in errs) / len(errs)) ** 0.5, 2)
            else:
                error_std = None
            sorted_abs = sorted(abs_errs)
            if sorted_abs:
                p90_idx = min(len(sorted_abs) - 1, int(round(0.90 * (len(sorted_abs) - 1))))
                p90_abs_error = round(sorted_abs[p90_idx], 2)
                max_abs_error = round(sorted_abs[-1], 2)
            else:
                p90_abs_error = max_abs_error = None
            rmse_mae_ratio = round(rmse / mae, 2) if (rmse is not None and mae and mae > 0) else None

            naive_abs_errs = [
                abs(r["actual_price"] - r["latest_domestic_price"])
                for r in eval_rows
                if r.get("latest_domestic_price") is not None
            ]
            naive_mae = round(sum(naive_abs_errs) / len(naive_abs_errs), 2) if naive_abs_errs else None
            mae_skill_pct = (
                round((1.0 - (mae / naive_mae)) * 100.0, 2)
                if (mae is not None and naive_mae and naive_mae > 0)
                else None
            )

            dy_true: list[float] = []
            dy_pred: list[float] = []
            dir_hits = 0
            dir_total = 0
            tp_hits = 0
            tp_total = 0
            for r in eval_rows:
                yp = r.get("latest_domestic_price")
                yt = r.get("actual_price")
                if yp is None or yt is None:
                    continue
                dt = yt - yp
                dp = r["scenario_no_bog"] - yp
                if abs(dt) > 1e-9:
                    dir_total += 1
                    if dt * dp > 0:
                        dir_hits += 1
                    if dy_true and dy_true[-1] * dt < 0:
                        tp_total += 1
                        if dt * dp > 0:
                            tp_hits += 1
                dy_true.append(dt)
                dy_pred.append(dp)

            directional_accuracy = round((dir_hits / dir_total) * 100.0, 2) if dir_total else None
            turning_point_accuracy = round((tp_hits / tp_total) * 100.0, 2) if tp_total else None

            def _pearson(xs: list[float], ys: list[float]) -> float | None:
                if len(xs) < 5 or len(xs) != len(ys):
                    return None
                mx = sum(xs) / len(xs)
                my = sum(ys) / len(ys)
                num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
                dx = sum((x - mx) ** 2 for x in xs) ** 0.5
                dy = sum((y - my) ** 2 for y in ys) ** 0.5
                if dx < 1e-12 or dy < 1e-12:
                    return None
                return round(num / (dx * dy), 4)

            lag0_corr = _pearson(dy_pred, dy_true)
            lag1_corr = _pearson(dy_pred[1:], dy_true[:-1]) if len(dy_true) >= 6 else None
        else:
            mae = rmse = mape = bias = error_std = p90_abs_error = max_abs_error = None
            rmse_mae_ratio = naive_mae = mae_skill_pct = None
            directional_accuracy = turning_point_accuracy = lag0_corr = lag1_corr = None
            dir_hits = dir_total = 0
        return {
            "product_id": product_id,
            "count": n,
            "summary": {
                "count": n,
                "eval_count": eval_count,
                "fallback_excluded": fallback_excluded,
                "mae": mae,
                "rmse": rmse,
                "mape": mape,
                "bias": bias,
                "error_std": error_std,
                "p90_abs_error": p90_abs_error,
                "max_abs_error": max_abs_error,
                "rmse_mae_ratio": rmse_mae_ratio,
                "naive_mae": naive_mae,
                "mae_skill_pct": mae_skill_pct,
                "directional_accuracy": directional_accuracy,
                "dir_hits": dir_hits,
                "dir_total": dir_total,
                "turning_point_accuracy": turning_point_accuracy,
                "lag0_corr": lag0_corr,
                "lag1_corr": lag1_corr,
            },
            "rows": rows,
        }

    @app.get("/api/v1/forecasts/v3-benchmark", tags=["Forecast"])
    def get_v3_benchmark(
        request: Request,
        product_id: str | None = Query(default=None, description="Optional product_id filter"),
    ) -> dict[str, Any]:
        report_path = _repo_root(request) / "reports/v3_direct/v3_benchmark_report.json"
        if not report_path.is_file():
            raise HTTPException(status_code=503, detail="V3 benchmark report unavailable.")
        key = (str(report_path), report_path.stat().st_mtime_ns)
        if _tax_cache.get("v3_bench_key") != key or _tax_cache.get("v3_bench") is None:
            _tax_cache["v3_bench"] = json.loads(report_path.read_text(encoding="utf-8"))
            _tax_cache["v3_bench_key"] = key
        rep = _tax_cache["v3_bench"]
        prod_metrics = rep.get("by_product", {}).get(product_id) if product_id else None
        return {
            "schema_version": rep.get("schema_version"),
            "generated_at_utc": rep.get("generated_at_utc"),
            "model_name": rep.get("model_name"),
            "leakage_safe": rep.get("leakage_safe", True),
            "crack_spread_active": bool(rep.get("crack_spread_active", False)),
            "overall": rep.get("overall"),
            "product_id": product_id,
            "product_metrics": prod_metrics,
            "notes": rep.get("notes", []),
        }

    return app


app = create_app()
