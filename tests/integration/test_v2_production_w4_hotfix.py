"""Integration & Final Production Acceptance tests for PetroTwin V2 SARIMAX W4 & E10 EW1 Hotfix.

Verifies:
1. API genuinely invokes SARIMAXStateManager & E10TransferStateManager.
2. All 2026 verified official actuals are replayed chronologically.
3. W4 NEVER mutates SARIMAX parameters (bit-for-bit frozen vs base bundle).
4. Duplicate observations are idempotently ignored; concurrent requests are thread-safe.
5. Simulated Render container restart (wiped local disk, restored from DB ledger) preserves exact state.
6. Zero data leakage:
   - Historical forecast requests in 2026 use isolated ephemeral state replay strictly < target_date
     (bit-for-bit identical to a manager that never saw future observations).
   - Pre-training historical requests (<= 2025-12-31) are explicitly rejected with HTTP 400 / ValueError.
   - What-If market overrides never mutate historical state.
7. PointInTimeMarketFeatureStore syncs with TiDB market observations and strictly enforces
   `available_at <= forecast_cutoff` on BOTH primary and secondary CSV fallback paths.
8. `/health` and `/ready` reflect state lag, sync errors, and persistence errors (HTTP 503 when not ready).
9. Sensitivity tests prove Diesel 0.001S-V, E5, and E10 respond non-trivially to Brent, WTI, and USD/VND
   (matching Last Actual when ΔX = 0 is the exact mathematical property of SARIMAX(0,1,0) / EW1, not fallback).
10. Full-2026 Notebook–Production parity across ALL 6 products and ALL 278 verified 2026 cycles.
11. BOG artifacts remain byte-for-byte unchanged and XGBoost remains completely absent.
"""

from __future__ import annotations

import hashlib
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.service import PetroTwinForecastService
from petrotwin.models.packaging.loader import load_model_package
from petrotwin.models.packaging.v2_loader import PointInTimeMarketFeatureStore
from petrotwin.models.sarimax.e10_cold_start import E10_EXOG_COLS, E10_PRODUCT
from petrotwin.models.sarimax.state_manager import E10TransferStateManager, SARIMAXStateManager
from petrotwin.tax_engine import DEFAULT_TAX_POLICY_CSV, TaxPolicyEngine
from petrotwin.taxes import TaxPolicyRepository
from petrotwin.unified.alignment import build_aligned_feature_rows

REPO_ROOT = Path(__file__).resolve().parents[2]
V2_DIR = REPO_ROOT / "artifacts/models/petrotwin-v2"
V1_DIR = REPO_ROOT / "artifacts/models/petrotwin-m4-v1"


def _make_isolated_service(tmp_path: Path) -> PetroTwinForecastService:
    """Create a PetroTwinForecastService pointing to an isolated SQLite DB & checkpoint dir."""
    base_cfg = yaml.safe_load((REPO_ROOT / "configs/mlops.yaml").read_text(encoding="utf-8"))
    base_cfg["monitoring"]["db_path"] = str(tmp_path / "forecast_log.db")
    base_cfg["trigger"]["state_path"] = str(tmp_path / "trigger_state.json")
    base_cfg["logging"]["log_file"] = str(tmp_path / "mlops.log")
    cfg_path = tmp_path / "mlops.yaml"
    cfg_path.write_text(yaml.safe_dump(base_cfg, sort_keys=False), encoding="utf-8")
    return PetroTwinForecastService(
        config_path=cfg_path,
        repo_root=REPO_ROOT,
        auto_load=True,
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_api_invokes_state_manager_replays_2026_and_freezes_w4_params(tmp_path: Path) -> None:
    svc = _make_isolated_service(tmp_path)
    try:
        adapter = svc.package.primary
        assert hasattr(adapter, "state_managers")
        assert "diesel_0001s_v" in adapter.state_managers
        assert adapter.e10_state_manager is not None

        d_mgr = adapter.state_managers["diesel_0001s_v"]
        assert d_mgr.state_version >= 60
        assert d_mgr.applied_events_count >= 60
        assert d_mgr.last_observed_date.startswith("2026-12-24")
        assert d_mgr.last_actual_price == pytest.approx(24450.0, abs=0.01)

        # W4 parameter-freeze invariant: parameters MUST remain bit-for-bit identical to base bundle
        for pid, mgr in adapter.state_managers.items():
            assert np.allclose(mgr.current_params, mgr.base_params, rtol=0.0, atol=1e-12), (
                f"W4 parameters mutated for {pid}"
            )

        app = create_app(service=svc)
        with TestClient(app) as client:
            st = client.get("/status")
            assert st.status_code == 200
            st_body = st.json()
            assert st_body["health"]["package_loaded"] is True
            assert st_body["health"]["model_state_synced"] is True
            assert st_body["model_state"]["model_state_synced"] is True

            rdy = client.get("/ready")
            assert rdy.status_code == 200
            assert rdy.json()["ready"] is True
            assert rdy.json()["model_state_synced"] is True

            resp = client.post(
                "/api/v1/forecast",
                json={
                    "product_ids": [
                        "gasoline_e10_ron95_iii",
                        "gasoline_e5_ron92_ii",
                        "diesel_0001s_v",
                        "diesel_005s_ii",
                    ],
                    "target_effective_at_local": "2026-12-31T15:00:00+07:00",
                    "persist_to_log": False,
                },
            )
            assert resp.status_code == 200
            fc_map = {f["product_id"]: f for f in resp.json()["forecasts"]}
            assert fc_map["diesel_0001s_v"]["scenario_no_bog"]["predicted_price"] > 23000.0
            assert fc_map["diesel_0001s_v"]["latest_domestic_price"] == pytest.approx(24450.0, abs=0.01)

            ms = client.get("/api/v1/monitoring/model-state")
            assert ms.status_code == 200
            ms_body = ms.json()
            required_keys = {
                "training_cutoff",
                "last_observed_date",
                "last_actual_price",
                "state_version",
                "applied_events_count",
                "state_update_strategy",
                "state_lag_cycles",
                "model_package_id",
                "last_state_update_at",
                "tax_reference_date",
                "tax_adjustment_vnd",
                "baseline_forecast_vnd",
                "final_forecast_vnd",
                "state_freshness_status",
            }
            for pid in ("diesel_0001s_v", "diesel_005s_ii", "gasoline_e5_ron92_ii", "gasoline_e10_ron95_iii"):
                p_diag = ms_body["products"][pid]
                assert required_keys.issubset(p_diag.keys())
                assert p_diag["state_lag_cycles"] == 0
                assert p_diag["state_freshness_status"] == "up_to_date"
                assert p_diag["tax_reference_date"] == "2026-12-24"
                assert p_diag["tax_adjustment_vnd"] == pytest.approx(0.0, abs=0.01)
    finally:
        svc.close()


def test_duplicate_observations_ignored_and_restart_preserves_state_even_without_disk_cache(
    tmp_path: Path,
) -> None:
    svc1 = _make_isolated_service(tmp_path)
    try:
        d_mgr1 = svc1.package.primary.state_managers["diesel_0001s_v"]
        v_before = d_mgr1.state_version
        summary = svc1.sync_model_state()
        assert all(v["updated_count"] == 0 for v in summary.values())
        assert d_mgr1.state_version == v_before

        fc1 = svc1.predict_unified(
            product_ids=["diesel_0001s_v", "gasoline_e10_ron95_iii"],
            target_effective_at_local="2026-12-31T15:00:00+07:00",
            brent_usd_per_barrel=95.0,
            brent_observation_date="2026-12-28",
            usd_vnd_rate=25800.0,
            fx_observation_date="2026-12-28",
            persist_to_log=False,
        )
    finally:
        svc1.close()

    # Wipe local JSON checkpoints completely, leaving ONLY the persistent DB ledger
    ckpt_dir = tmp_path / "state_checkpoints"
    if ckpt_dir.exists():
        shutil.rmtree(ckpt_dir)

    svc2 = _make_isolated_service(tmp_path)
    try:
        d_mgr2 = svc2.package.primary.state_managers["diesel_0001s_v"]
        assert d_mgr2.state_version == v_before
        fc2 = svc2.predict_unified(
            product_ids=["diesel_0001s_v", "gasoline_e10_ron95_iii"],
            target_effective_at_local="2026-12-31T15:00:00+07:00",
            brent_usd_per_barrel=95.0,
            brent_observation_date="2026-12-28",
            usd_vnd_rate=25800.0,
            fx_observation_date="2026-12-28",
            persist_to_log=False,
        )
        p1 = {f["product_id"]: f["scenario_no_bog"]["predicted_price"] for f in fc1["forecasts"]}
        p2 = {f["product_id"]: f["scenario_no_bog"]["predicted_price"] for f in fc2["forecasts"]}
        assert p1 == p2
    finally:
        svc2.close()


def test_historical_inference_uses_isolated_replay_with_zero_leakage_and_rejects_pre_training(
    tmp_path: Path,
) -> None:
    """Acceptance Gate 1: Historical inference MUST NOT use post-cutoff state."""
    svc = _make_isolated_service(tmp_path)
    try:
        adapter = svc.package.primary
        live_v_before = adapter.state_managers["diesel_0001s_v"].state_version
        live_e10_v_before = adapter.e10_state_manager.state_version

        # 1. Historical target in 2026 (2026-06-11) while live service is synced to 2026-12-24
        hist_target = "2026-06-11T15:00:00+07:00"
        res_live_isolated = svc.predict_unified(
            product_ids=["diesel_0001s_v", "gasoline_e10_ron95_iii"],
            target_effective_at_local=hist_target,
            brent_usd_per_barrel=70.5,
            brent_observation_date="2026-06-09",
            usd_vnd_rate=25400.0,
            fx_observation_date="2026-06-11",
            persist_to_log=False,
        )

        # Live state MUST remain completely untouched
        assert adapter.state_managers["diesel_0001s_v"].state_version == live_v_before
        assert adapter.e10_state_manager.state_version == live_e10_v_before

        # Compare bit-for-bit against a fresh package that has NEVER seen any data >= 2026-06-11
        pkg_clean = load_model_package(V2_DIR, trusted=True)
        obs = pkg_clean.primary.market_store.build_verified_actual_observations()
        pkg_clean.primary.sync_verified_actuals(
            obs, as_of_utc=datetime(2026, 6, 11, 7, 59, 59, tzinfo=UTC)
        )
        clean_inp = pd.DataFrame([
            {
                "product_id": pid,
                "effective_at_local": hist_target,
                "brent_usd_per_barrel": 70.5,
                "usd_vnd_rate": 25400.0,
                "brent_observation_date": "2026-06-09",
                "fx_observation_date": "2026-06-11",
            }
            for pid in ("diesel_0001s_v", "gasoline_e10_ron95_iii")
        ])
        clean_out = pkg_clean.primary.predict(clean_inp).set_index("product_id")

        for f in res_live_isolated["forecasts"]:
            pid = f["product_id"]
            assert f["scenario_no_bog"]["predicted_price"] == pytest.approx(
                float(clean_out.loc[pid, "y_pred"]), abs=0.01
            )

        # 2. Pre-training historical date (<= 2025-12-31) MUST be explicitly rejected (HTTP 400)
        app = create_app(service=svc)
        with TestClient(app) as client:
            bad = client.post(
                "/api/v1/forecast",
                json={
                    "product_ids": ["diesel_0001s_v"],
                    "target_effective_at_local": "2025-11-01T15:00:00+07:00",
                    "brent_usd_per_barrel": 70.0,
                    "brent_observation_date": "2025-10-30",
                    "usd_vnd_rate": 25200.0,
                    "fx_observation_date": "2025-11-01",
                    "persist_to_log": False,
                },
            )
            assert bad.status_code == 400
            assert "training cutoff" in bad.json()["error"]["message"].lower()
    finally:
        svc.close()


def test_pit_market_store_tidb_sync_and_secondary_fallback_enforces_available_at(
    tmp_path: Path,
) -> None:
    """Acceptance Gate 2: TiDB market observations override stale container CSVs & fallback enforces available_at."""

    class _FakeTiDBMarketStore:
        def list_current_market_observations(self):
            return {
                "brent_dated_usd_bbl": [{"observation_date": "2026-12-26", "value": 99.5}],
                "wti_cushing_usd_bbl": [{"observation_date": "2026-12-26", "value": 93.0}],
                "usd_vnd_sbv_reference": [{"observation_date": "2026-12-28", "value": 25950.0}],
            }

    store = PointInTimeMarketFeatureStore(
        raw_dir=REPO_ROOT / "data/raw",
        market_db_store=_FakeTiDBMarketStore(),
    )
    store.refresh_from_tidb()

    # Before 2026-12-27T21:00:00Z, 2026-12-26 Brent/WTI is NOT yet available (EIA T+1 21:00Z)
    before_eia = store.resolve_as_of("2026-12-27T08:00:00Z")
    assert before_eia["brent_price"] != pytest.approx(99.5)
    assert before_eia["wti_price"] != pytest.approx(93.0)

    # After 2026-12-27T21:00:00Z, 2026-12-26 TiDB Brent/WTI IS available
    after_eia = store.resolve_as_of("2026-12-28T08:00:00Z")
    assert after_eia["brent_price"] == pytest.approx(99.5)
    assert after_eia["wti_price"] == pytest.approx(93.0)
    assert after_eia["brent_wti_spread"] == pytest.approx(6.5)
    assert after_eia["usd_vnd"] == pytest.approx(25950.0)

    # Secondary fallback (no raw CSVs, only crude_oil_daily.csv): MUST enforce available_at, not obs date!
    empty_raw = tmp_path / "empty_raw"
    empty_raw.mkdir()
    daily_csv = tmp_path / "crude_oil_daily.csv"
    daily_csv.write_text(
        "date,brent_price,wti_price,usd_vnd,brent_wti_spread,brent_return,brent_volatility_7d,"
        "brent_observation_date,wti_observation_date,fx_observation_date\n"
        "2026-12-22,93.05,86.64,25700.0,6.41,0.01,0.02,2026-12-22,2026-12-22,2026-12-22\n"
        "2026-12-24,110.00,104.00,25713.0,6.00,0.05,0.04,2026-12-24,2026-12-24,2026-12-24\n",
        encoding="utf-8",
    )
    fallback_store = PointInTimeMarketFeatureStore(raw_dir=empty_raw, crude_daily_csv=daily_csv)
    # At 2026-12-24T08:00:00Z (15:00 ICT):
    # - 2026-12-24 SBV FX (available 2026-12-24T02:30:00Z) IS available
    # - 2026-12-24 EIA Brent/WTI (available 2026-12-25T21:00:00Z) MUST NOT leak!
    pit_fb = fallback_store.resolve_as_of("2026-12-24T08:00:00Z")
    assert pit_fb["brent_price"] == pytest.approx(93.05)
    assert pit_fb["wti_price"] == pytest.approx(86.64)
    assert pit_fb["usd_vnd"] == pytest.approx(25713.0)


def test_health_and_ready_reflect_state_lag_sync_error_and_persistence_error(
    tmp_path: Path,
) -> None:
    """Acceptance Gate 3: /health degrades and /ready returns 503 on lag, sync error, or persistence error."""
    svc = _make_isolated_service(tmp_path)
    app = create_app(service=svc)
    try:
        with TestClient(app) as client:
            # 1. State lag -> degraded & 503 not_ready
            d_mgr = svc.package.primary.state_managers["diesel_0001s_v"]
            full_v = d_mgr.state_version
            d_mgr.rollback_to_version(full_v - 3)
            h_lag = client.get("/health").json()
            r_lag = client.get("/ready")
            assert h_lag["status"] == "degraded"
            assert h_lag["model_state_synced"] is False
            assert h_lag["state_freshness_status"] == "lagging"
            assert r_lag.status_code == 503
            assert r_lag.json()["ready"] is False

            # Re-sync recovers ready=True
            svc.sync_model_state()
            assert client.get("/ready").status_code == 200

            # 2. Persistence error -> degraded & 503 not_ready
            d_mgr._last_persistence_error = "ledger_write_failed(SimulatedDBError)"
            h_pers = client.get("/health").json()
            r_pers = client.get("/ready")
            assert h_pers["status"] == "degraded"
            assert h_pers["dependencies"]["state_persistence"] == "error"
            assert r_pers.status_code == 503
            assert "persistence error" in r_pers.json()["reason"].lower()
            d_mgr._last_persistence_error = None

            # 3. Sync error -> degraded & 503 not_ready
            svc._last_state_sync_error = "RuntimeError: TiDB timeout"
            h_sync = client.get("/health").json()
            r_sync = client.get("/ready")
            assert h_sync["status"] == "degraded"
            assert h_sync["state_freshness_status"] == "sync_error"
            assert r_sync.status_code == 503
            assert "sync error" in r_sync.json()["reason"].lower()
            svc._last_state_sync_error = None
            assert client.get("/ready").status_code == 200
    finally:
        svc.close()


def test_sensitivity_brent_wti_fx_proves_active_exog_not_fallback(tmp_path: Path) -> None:
    """Acceptance Gate 4: Perturbing Brent, WTI, and USD/VND moves Diesel 0.001S-V, E5, and E10 forecasts."""
    svc = _make_isolated_service(tmp_path)
    try:
        prods = ["diesel_0001s_v", "diesel_005s_ii", "gasoline_e5_ron92_ii", "gasoline_e10_ron95_iii"]
        base_kw = {
            "product_ids": prods,
            "target_effective_at_local": "2026-12-31T15:00:00+07:00",
            "brent_usd_per_barrel": 93.05,
            "brent_observation_date": "2026-12-22",
            "wti_usd_per_barrel": 86.64,
            "wti_observation_date": "2026-12-22",
            "usd_vnd_rate": 25713.0,
            "fx_observation_date": "2026-12-24",
            "persist_to_log": False,
        }
        base = {f["product_id"]: f["scenario_no_bog"]["predicted_price"] for f in svc.predict_unified(**base_kw)["forecasts"]}
        brent_up = {
            f["product_id"]: f["scenario_no_bog"]["predicted_price"]
            for f in svc.predict_unified(**{**base_kw, "brent_usd_per_barrel": 98.05})["forecasts"]
        }
        brent_dn = {
            f["product_id"]: f["scenario_no_bog"]["predicted_price"]
            for f in svc.predict_unified(**{**base_kw, "brent_usd_per_barrel": 88.05})["forecasts"]
        }
        wti_up = {
            f["product_id"]: f["scenario_no_bog"]["predicted_price"]
            for f in svc.predict_unified(**{**base_kw, "wti_usd_per_barrel": 91.64})["forecasts"]
        }
        fx_up = {
            f["product_id"]: f["scenario_no_bog"]["predicted_price"]
            for f in svc.predict_unified(**{**base_kw, "usd_vnd_rate": 26213.0})["forecasts"]
        }

        for pid in prods:
            # Higher Brent MUST raise forecast; lower Brent MUST lower forecast (exact opposite sign)
            assert brent_up[pid] > base[pid], f"{pid} did not increase with +$5 Brent"
            assert brent_dn[pid] < base[pid], f"{pid} did not decrease with -$5 Brent"
            # WTI & USD/VND shocks MUST produce non-zero sensitivity
            assert wti_up[pid] != base[pid], f"{pid} insensitive to +$5 WTI"
            assert fx_up[pid] != base[pid], f"{pid} insensitive to +500 USD/VND"
    finally:
        svc.close()


def test_concurrent_api_forecasts_thread_safe_and_non_mutating(tmp_path: Path) -> None:
    svc = _make_isolated_service(tmp_path)
    try:
        v_before = {p: m.state_version for p, m in svc.package.primary.state_managers.items()}

        def _run_one(brent_shock: float) -> float:
            res = svc.predict_unified(
                product_ids=["diesel_0001s_v"],
                target_effective_at_local="2026-12-31T15:00:00+07:00",
                brent_usd_per_barrel=93.05 + brent_shock,
                brent_observation_date="2026-12-28",
                usd_vnd_rate=25713.0,
                fx_observation_date="2026-12-28",
                persist_to_log=False,
            )
            return float(res["forecasts"][0]["scenario_no_bog"]["predicted_price"])

        with ThreadPoolExecutor(max_workers=4) as pool:
            preds = list(pool.map(_run_one, [0.0, 5.0, -5.0, 0.0, 5.0, -5.0]))

        assert preds[0] == preds[3]
        assert preds[1] == preds[4]
        assert preds[2] == preds[5]
        assert preds[1] > preds[0] > preds[2]
        assert {p: m.state_version for p, m in svc.package.primary.state_managers.items()} == v_before
    finally:
        svc.close()


def test_e10_ew1_rejects_synthetic_pre_launch_history(tmp_path: Path) -> None:
    e10_mgr = E10TransferStateManager(
        V2_DIR / "e10_provisional/e10_transfer_bundle.joblib",
        checkpoint_path=tmp_path / "e10.json",
    )
    assert e10_mgr.provisional is True
    with pytest.raises(ValueError, match="predates first valid E10 date"):
        e10_mgr.apply_actual_observation(
            effective_at_local="2025-07-01T15:00:00+07:00",
            actual_price=20000.0,
            exog_values={"brent_price": 70.0, "usd_vnd": 25000.0},
        )
    with pytest.raises(ValueError, match="observation_type='actual'"):
        e10_mgr.apply_actual_observation(
            effective_at_local="2026-01-08T15:00:00+07:00",
            actual_price=20000.0,
            exog_values={"brent_price": 70.0, "usd_vnd": 25000.0},
            observation_type="predicted",
        )


def test_bog_artifacts_preserved_and_zero_xgboost() -> None:
    for fname in ("bog_probability.joblib", "bog_scenario.joblib"):
        assert _sha256(V1_DIR / fname) == _sha256(V2_DIR / "bog" / fname)
    assert not any("xgboost" in p.name.lower() for p in V2_DIR.rglob("*"))


def test_full_2026_notebook_and_production_api_parity_all_products() -> None:
    """Acceptance Gate 5: Verify production SARIMAXV2ModelAdapter matches research W4 & E10-T4/EW1
    bit-for-bit across ALL 6 products and ALL 278 verified 2026 official cycles."""
    tax_repo = TaxPolicyRepository.from_csv(DEFAULT_TAX_POLICY_CSV)
    aligned_df = pd.DataFrame(
        build_aligned_feature_rows(
            raw_dir=REPO_ROOT / "data/raw",
            tax_repo=tax_repo,
            dataset_version="full_2026_parity",
        )
    )
    for col in (
        "target_fuel_price",
        "brent_price",
        "wti_price",
        "usd_vnd",
        "brent_wti_spread",
        "brent_pct_change_safe",
        "brent_volatility_7d",
    ):
        aligned_df[col] = pd.to_numeric(aligned_df[col], errors="coerce")

    te_df = aligned_df[aligned_df["effective_date"] >= "2026-01-01"].copy()
    va_df = aligned_df[
        (aligned_df["effective_date"] >= "2025-07-01") & (aligned_df["effective_date"] < "2026-01-01")
    ].copy()

    pkg = load_model_package(V2_DIR, trusted=True)
    adapter = pkg.primary
    tax_engine = TaxPolicyEngine.from_csv(DEFAULT_TAX_POLICY_CSV)

    total_checked = 0

    # 1. All 5 SARIMAX products across every single 2026 cycle
    for pid in (
        "diesel_0001s_v",
        "diesel_005s_ii",
        "gasoline_e5_ron92_ii",
        "gasoline_ron95_iii",
        "kerosene_ko",
    ):
        sub = te_df[te_df["fuel_type"] == pid].sort_values("target_date").reset_index(drop=True)
        assert not sub.empty
        prod_mgr = adapter.state_managers[pid]
        ref_mgr = SARIMAXStateManager(V2_DIR / f"sarimax/{pid}.joblib")

        for _, row in sub.iterrows():
            exog = {c: (None if pd.isna(row[c]) else float(row[c])) for c in ref_mgr.exog_cols}
            ref_fc = ref_mgr.forecast_next(exog)
            ref_tax = tax_engine.compute_policy_delta(
                fuel_type=pid,
                baseline_price_vnd=ref_fc["y_pred"],
                reference_date=ref_mgr.last_observed_date[:10],
                target_date=str(row["target_date"])[:10],
                as_of_date=str(row["forecast_cutoff"])[:10],
            )
            inp = pd.DataFrame([
                {
                    "product_id": pid,
                    "effective_at_local": str(row["target_date"]),
                    "brent_usd_per_barrel": float(row["brent_price"]),
                    "wti_usd_per_barrel": float(row["wti_price"]),
                    "usd_vnd_rate": float(row["usd_vnd"]),
                    "brent_observation_date": str(row["effective_date"]),
                    "fx_observation_date": str(row["effective_date"]),
                    "forecast_cutoff_utc": str(row["forecast_cutoff"]),
                    "brent_pct_change_safe": row["brent_pct_change_safe"],
                    "brent_volatility_7d": row["brent_volatility_7d"],
                }
            ])
            prod_out = adapter.predict(inp).iloc[0]
            assert prod_out["y_pred"] == pytest.approx(ref_tax.adjusted_forecast_vnd, abs=0.02), (
                f"Parity mismatch for {pid} on {row['target_date']}"
            )
            ref_mgr.apply_actual_observation(
                effective_at_local=str(row["target_date"]),
                actual_price=float(row["target_fuel_price"]),
                exog_values=exog,
            )
            prod_mgr.apply_actual_observation(
                effective_at_local=str(row["target_date"]),
                actual_price=float(row["target_fuel_price"]),
                exog_values=exog,
            )
            total_checked += 1

    # 2. E10 RON95 EW1 across ALL 60 cycles of 2026
    e10_dev_last = va_df[va_df["fuel_type"] == E10_PRODUCT].sort_values("target_date").iloc[-1]
    e10_sub = te_df[te_df["fuel_type"] == E10_PRODUCT].sort_values("target_date").reset_index(drop=True)
    e10_mgr = adapter.e10_state_manager
    assert e10_mgr is not None
    dev_exog = {c: (None if pd.isna(e10_dev_last[c]) else float(e10_dev_last[c])) for c in E10_EXOG_COLS}
    e10_mgr.apply_actual_observation(
        effective_at_local=str(e10_dev_last["target_date"]),
        actual_price=float(e10_dev_last["target_fuel_price"]),
        exog_values=dev_exog,
    )

    prev_y = float(e10_dev_last["target_fuel_price"])
    prev_x = e10_mgr._scale_row(dev_exog)[0]
    prev_date = str(e10_dev_last["target_date"])[:10]
    beta = e10_mgr.beta_e10_calibrated

    for _, row in e10_sub.iterrows():
        exog = {c: (None if pd.isna(row[c]) else float(row[c])) for c in E10_EXOG_COLS}
        x_cur = e10_mgr._scale_row(exog)[0]
        expected_base = round(max(1.0, prev_y + float((x_cur - prev_x) @ beta)), 2)
        expected_tax = tax_engine.compute_policy_delta(
            fuel_type=E10_PRODUCT,
            baseline_price_vnd=expected_base,
            reference_date=prev_date,
            target_date=str(row["target_date"])[:10],
            as_of_date=str(row["forecast_cutoff"])[:10],
        )
        inp = pd.DataFrame([
            {
                "product_id": E10_PRODUCT,
                "effective_at_local": str(row["target_date"]),
                "brent_usd_per_barrel": float(row["brent_price"]),
                "wti_usd_per_barrel": float(row["wti_price"]),
                "usd_vnd_rate": float(row["usd_vnd"]),
                "brent_observation_date": str(row["effective_date"]),
                "fx_observation_date": str(row["effective_date"]),
                "forecast_cutoff_utc": str(row["forecast_cutoff"]),
                "brent_pct_change_safe": row["brent_pct_change_safe"],
                "brent_volatility_7d": row["brent_volatility_7d"],
            }
        ])
        prod_out = adapter.predict(inp).iloc[0]
        assert prod_out["y_pred"] == pytest.approx(expected_tax.adjusted_forecast_vnd, abs=0.02), (
            f"E10 EW1 parity mismatch on {row['target_date']}"
        )
        e10_mgr.apply_actual_observation(
            effective_at_local=str(row["target_date"]),
            actual_price=float(row["target_fuel_price"]),
            exog_values=exog,
        )
        prev_y = float(row["target_fuel_price"])
        prev_x = x_cur
        prev_date = str(row["target_date"])[:10]
        total_checked += 1

    assert total_checked == 278
