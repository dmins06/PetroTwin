"""Production loader & inference adapter for PetroTwin V2 SARIMAX-only packages
(schema_version == 'petrotwin-model-package-v2').

Supports:
- Per-product SARIMAX V2 via SARIMAXStateManager (W4 `.append(..., refit=False)` state updates,
  S8: Brent, USD/VND, Brent-WTI spread, Brent return, Brent 7d volatility)
- E10 RON95 Cold-Start Transfer via E10TransferStateManager (EW1 / E10-T4 provisional)
- TiDB-synced Point-in-Time Market Feature Resolution matching `petrotwin.unified.alignment`
  (strict `available_at <= forecast_cutoff` on both primary & fallback paths, zero hardcoded prices)
- Isolated point-in-time historical state replay (zero future leakage when forecasting past cycles)
- Rule-Based Tax Policy Engine (Method B incremental policy delta, zero double-counting, loud error handling)
- Preserved BOG Logistic Regression & BOG Median Scenario (byte-for-byte from V1)
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import joblib
import pandas as pd

from petrotwin.models.sarimax.state_manager import (
    E10TransferStateManager,
    SARIMAXStateManager,
    _parse_iso_dt,
)
from petrotwin.tax_engine import DEFAULT_TAX_POLICY_CSV, TaxPolicyEngine
from petrotwin.unified.alignment import (
    _as_of_lookup,
    _load_fuel_events,
    _load_timed_series,
    _rolling_std,
    _safe_pct_change,
    _to_utc_iso,
)

logger = logging.getLogger("petrotwin.models.packaging.v2_loader")

DEFAULT_RAW_DIR = Path("data/raw")
CRUDE_OIL_DAILY_CSV = Path("data/processed/crude_oil_daily.csv")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _eia_available_at(obs_date_str: str) -> str:
    d = date.fromisoformat(obs_date_str[:10])
    return (d + timedelta(days=1)).isoformat() + "T21:00:00Z"


def _sbv_available_at(obs_date_str: str) -> str:
    d = date.fromisoformat(obs_date_str[:10])
    return d.isoformat() + "T02:30:00Z"


def _merge_timed_series(
    base_items: list[dict[str, Any]],
    override_rows: list[dict[str, Any]] | None,
    *,
    availability_mode: str,
) -> list[dict[str, Any]]:
    """Merge TiDB market observations on top of CSV series, deduplicated by observation_date."""
    by_date: dict[str, dict[str, Any]] = {
        str(item["observation_date"]): dict(item) for item in base_items
    }
    if override_rows:
        for row in override_rows:
            d_str = str(row.get("observation_date") or "").strip()[:10]
            val_raw = row.get("value")
            if not d_str or val_raw is None:
                continue
            val = float(val_raw)
            if not math.isfinite(val):
                continue
            avail = (
                _eia_available_at(d_str)
                if availability_mode == "eia_t_plus_1"
                else _sbv_available_at(d_str)
            )
            by_date[d_str] = {
                "observation_date": d_str,
                "available_at": avail,
                "value": val,
            }
    merged = list(by_date.values())
    merged.sort(key=lambda x: (x["available_at"], x["observation_date"]))
    return merged


class PointInTimeMarketFeatureStore:
    """Point-in-time market feature resolver synced with TiDB production & raw CSVs.

    Enforces `available_at <= forecast_cutoff` on BOTH primary and fallback paths:
    - Brent / WTI (EIA/FRED): `available_at = (observation_date + 1 day) 21:00:00Z`
    - USD/VND (SBV): `available_at = observation_date 02:30:00Z`

    Never substitutes hardcoded fake market prices when data is missing.
    """

    def __init__(
        self,
        *,
        raw_dir: Path = DEFAULT_RAW_DIR,
        crude_daily_csv: Path = CRUDE_OIL_DAILY_CSV,
        market_db_store: Any | None = None,
    ) -> None:
        self.raw_dir = Path(raw_dir)
        self.crude_daily_csv = Path(crude_daily_csv)
        self._market_db_store = market_db_store
        self._tidb_market_cache: dict[str, list[dict[str, Any]]] | None = None
        self._cache_sig: tuple[Any, ...] | None = None
        self._brent_series: list[dict[str, Any]] = []
        self._wti_series: list[dict[str, Any]] = []
        self._fx_series: list[dict[str, Any]] = []
        self._brent_keys: list[str] = []
        self._wti_keys: list[str] = []
        self._fx_keys: list[str] = []
        self._brent_stats: list[dict[str, float | None]] = []

    def refresh_from_tidb(self) -> bool:
        """Refresh Brent, WTI, and USD/VND market series from TiDB `v_current_market_observation`."""
        if self._market_db_store is None or not hasattr(
            self._market_db_store, "list_current_market_observations"
        ):
            return False
        self._tidb_market_cache = self._market_db_store.list_current_market_observations()
        self._cache_sig = None  # Force rebuild on next resolve
        return True

    def _file_signature(self) -> tuple[Any, ...]:
        sig: list[Any] = []
        for fname in ("brent_crude_prices.csv", "wti_crude_prices.csv", "usd_vnd_rates.csv"):
            p = self.raw_dir / fname
            if p.is_file():
                st = p.stat()
                sig.append((fname, st.st_mtime, st.st_size))
            else:
                sig.append((fname, -1.0, -1))
        if self._tidb_market_cache is not None:
            sig.append(
                tuple(
                    (k, len(v), v[-1]["observation_date"] if v else "")
                    for k, v in sorted(self._tidb_market_cache.items())
                )
            )
        return tuple(sig)

    @staticmethod
    def _precompute_brent_stats(series: list[dict[str, Any]]) -> list[dict[str, float | None]]:
        vals: list[float] = []
        safe_rets: list[float] = []
        stats: list[dict[str, float | None]] = []
        for item in series:
            v = float(item["value"])
            prev = vals[-1] if vals else None
            pct = _safe_pct_change(v, prev) if prev is not None else None
            vals.append(v)
            if pct is not None:
                safe_rets.append(pct)
            stats.append(
                {
                    "brent_pct_change_safe": pct,
                    "brent_volatility_7d": _rolling_std(safe_rets, 7),
                }
            )
        return stats

    def _ensure_loaded(self) -> None:
        if (
            self._tidb_market_cache is None
            and self._market_db_store is not None
            and hasattr(self._market_db_store, "list_current_market_observations")
        ):
            self.refresh_from_tidb()

        sig = self._file_signature()
        if self._cache_sig == sig:
            return
        brent_p = self.raw_dir / "brent_crude_prices.csv"
        wti_p = self.raw_dir / "wti_crude_prices.csv"
        fx_p = self.raw_dir / "usd_vnd_rates.csv"

        base_brent = (
            _load_timed_series(brent_p, price_col="price_usd_per_barrel", availability_mode="eia_t_plus_1")
            if brent_p.is_file()
            else []
        )
        base_wti = (
            _load_timed_series(wti_p, price_col="close", availability_mode="eia_t_plus_1")
            if wti_p.is_file()
            else []
        )
        base_fx = (
            _load_timed_series(fx_p, price_col="rate_vnd_per_usd", availability_mode="sbv_same_day")
            if fx_p.is_file()
            else []
        )

        tidb_map = self._tidb_market_cache or {}
        self._brent_series = _merge_timed_series(
            base_brent, tidb_map.get("brent_dated_usd_bbl"), availability_mode="eia_t_plus_1"
        )
        self._wti_series = _merge_timed_series(
            base_wti, tidb_map.get("wti_cushing_usd_bbl"), availability_mode="eia_t_plus_1"
        )
        self._fx_series = _merge_timed_series(
            base_fx, tidb_map.get("usd_vnd_sbv_reference"), availability_mode="sbv_same_day"
        )

        self._brent_keys = [x["available_at"] for x in self._brent_series]
        self._wti_keys = [x["available_at"] for x in self._wti_series]
        self._fx_keys = [x["available_at"] for x in self._fx_series]
        self._brent_stats = self._precompute_brent_stats(self._brent_series)
        self._cache_sig = sig

    def resolve_as_of(self, cutoff_utc_iso: str) -> dict[str, float | None]:
        """Resolve Last Known Good market features strictly satisfying `available_at <= cutoff_utc_iso`."""
        self._ensure_loaded()
        b_idx, b_rec = _as_of_lookup(self._brent_series, self._brent_keys, cutoff_utc_iso)
        _, w_rec = _as_of_lookup(self._wti_series, self._wti_keys, cutoff_utc_iso)
        _, f_rec = _as_of_lookup(self._fx_series, self._fx_keys, cutoff_utc_iso)

        b_val = float(b_rec["value"]) if b_rec is not None else None
        w_val = float(w_rec["value"]) if w_rec is not None else None
        f_val = float(f_rec["value"]) if f_rec is not None else None
        spread = round(b_val - w_val, 4) if (b_val is not None and w_val is not None) else None
        b_st = self._brent_stats[b_idx] if b_idx >= 0 else {}

        result: dict[str, float | None] = {
            "brent_price": b_val,
            "wti_price": w_val,
            "usd_vnd": f_val,
            "brent_wti_spread": spread,
            "brent_pct_change_safe": b_st.get("brent_pct_change_safe"),
            "brent_volatility_7d": b_st.get("brent_volatility_7d"),
        }

        # Secondary fallback: processed crude_oil_daily.csv strictly enforcing available_at <= cutoff_utc_iso
        if (
            any(result[k] is None for k in ("brent_price", "wti_price", "brent_pct_change_safe", "brent_volatility_7d"))
            and self.crude_daily_csv.is_file()
        ):
            last_seen: dict[str, float] = {}
            with self.crude_daily_csv.open("r", encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    row_date = (row.get("date") or "").strip()[:10]
                    if not row_date:
                        continue
                    b_obs = (row.get("brent_observation_date") or row_date).strip()[:10]
                    w_obs = (row.get("wti_observation_date") or row_date).strip()[:10]
                    f_obs = (row.get("fx_observation_date") or row_date).strip()[:10]

                    b_avail = _eia_available_at(b_obs)
                    w_avail = _eia_available_at(w_obs)
                    f_avail = _sbv_available_at(f_obs)

                    if b_avail <= cutoff_utc_iso:
                        for dst, src in (
                            ("brent_price", "brent_price"),
                            ("brent_pct_change_safe", "brent_return"),
                            ("brent_volatility_7d", "brent_volatility_7d"),
                        ):
                            raw_v = (row.get(src) or "").strip()
                            if raw_v:
                                try:
                                    fv = float(raw_v)
                                    if math.isfinite(fv):
                                        last_seen[dst] = fv
                                except ValueError:
                                    pass
                    if w_avail <= cutoff_utc_iso:
                        raw_v = (row.get("wti_price") or "").strip()
                        if raw_v:
                            try:
                                fv = float(raw_v)
                                if math.isfinite(fv):
                                    last_seen["wti_price"] = fv
                            except ValueError:
                                pass
                    if b_avail <= cutoff_utc_iso and w_avail <= cutoff_utc_iso:
                        raw_v = (row.get("brent_wti_spread") or "").strip()
                        if raw_v:
                            try:
                                fv = float(raw_v)
                                if math.isfinite(fv):
                                    last_seen["brent_wti_spread"] = fv
                            except ValueError:
                                pass
                    if f_avail <= cutoff_utc_iso:
                        raw_v = (row.get("usd_vnd") or "").strip()
                        if raw_v:
                            try:
                                fv = float(raw_v)
                                if math.isfinite(fv):
                                    last_seen["usd_vnd"] = fv
                            except ValueError:
                                pass

            for k, v in last_seen.items():
                if result.get(k) is None:
                    result[k] = v
            if (
                result["brent_wti_spread"] is None
                and result["brent_price"] is not None
                and result["wti_price"] is not None
            ):
                result["brent_wti_spread"] = round(result["brent_price"] - result["wti_price"], 4)

        return result

    def build_verified_actual_observations(
        self,
        *,
        extra_observations: list[dict[str, Any]] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Build point-in-time aligned verified actual observations per product.

        Combines raw official CSVs (`data_price_petro.csv`, `comeco_fuel_prices.csv`) with
        optional `extra_observations` (e.g. from TiDB `v_current_fuel_price_observation`),
        deduplicated by `(product_id, effective_at_local)` with `extra_observations` taking priority.
        """
        by_key: dict[tuple[str, str], dict[str, Any]] = {}
        if self.raw_dir.is_dir():
            for ev in _load_fuel_events(self.raw_dir):
                pid = str(ev["fuel_type"])
                eff = str(ev["effective_at_local"])
                by_key[(pid, eff)] = {
                    "product_id": pid,
                    "effective_at_local": eff,
                    "actual_price": float(ev["target_fuel_price"]),
                    "forecast_cutoff": str(ev["forecast_cutoff"]),
                    "observation_type": "actual",
                }

        if extra_observations:
            for obs in extra_observations:
                pid = str(obs.get("product_id") or "").strip()
                eff = str(obs.get("effective_at_local") or "").strip()
                price_raw = obs.get("actual_price", obs.get("price_value"))
                if not (pid and eff and price_raw is not None):
                    continue
                price = float(price_raw)
                if not (math.isfinite(price) and price > 0):
                    continue
                eff_dt = _parse_iso_dt(eff)
                by_key[(pid, eff)] = {
                    "product_id": pid,
                    "effective_at_local": eff,
                    "actual_price": price,
                    "forecast_cutoff": _to_utc_iso(eff_dt),
                    "observation_type": "actual",
                }

        by_product: dict[str, list[dict[str, Any]]] = {}
        for item in by_key.values():
            exog = self.resolve_as_of(item["forecast_cutoff"])
            by_product.setdefault(item["product_id"], []).append(
                {
                    "product_id": item["product_id"],
                    "effective_at_local": item["effective_at_local"],
                    "actual_price": item["actual_price"],
                    "exog_values": exog,
                    "observation_type": "actual",
                }
            )

        for evs in by_product.values():
            evs.sort(key=lambda r: _parse_iso_dt(r["effective_at_local"]))
        return by_product


class SARIMAXV2ModelAdapter:
    """Adapter exposing `.predict(inputs_df)` backed by W4 SARIMAXStateManager & EW1 E10TransferStateManager."""

    def __init__(
        self,
        *,
        product_bundles: dict[str, dict[str, Any]],
        state_managers: dict[str, SARIMAXStateManager],
        e10_state_manager: E10TransferStateManager | None = None,
        e10_bundle: dict[str, Any] | None = None,
        market_store: PointInTimeMarketFeatureStore | None = None,
        tax_engine: TaxPolicyEngine | None = None,
        package_id: str = "petrotwin-v2-sarimax-candidate",
    ) -> None:
        self.model_version = "sarimax-v2"
        self.package_id = package_id
        self.product_bundles = product_bundles
        self.state_managers = state_managers
        self.e10_state_manager = e10_state_manager
        self.e10_bundle = e10_bundle
        self.market_store = market_store or PointInTimeMarketFeatureStore()
        self.is_fitted_ = True
        self._tax_engine: TaxPolicyEngine = tax_engine if tax_engine is not None else TaxPolicyEngine.from_csv()
        self._refresh_legacy_views()

    def _refresh_legacy_views(self) -> None:
        """Keep `.models_` and `.histories_` synchronized with active state managers."""
        self.models_ = {p: mgr._res for p, mgr in self.state_managers.items()}
        self.histories_ = {
            p: {"last_price": mgr.last_actual_price, "last_date": mgr.last_observed_date}
            for p, mgr in self.state_managers.items()
        }
        if self.e10_state_manager is not None and self.e10_state_manager.last_observed_date is not None:
            self.histories_[self.e10_state_manager.product_id] = {
                "last_price": self.e10_state_manager.last_actual_price,
                "last_date": self.e10_state_manager.last_observed_date,
            }

    def sync_verified_actuals(
        self,
        observations_by_product: dict[str, list[dict[str, Any]]],
        *,
        as_of_utc: datetime | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Replay all verified official actual observations into SARIMAX W4 & E10 EW1 managers."""
        summary: dict[str, dict[str, Any]] = {}
        for pid, mgr in self.state_managers.items():
            obs_list = observations_by_product.get(pid, [])
            outcomes = mgr.sync_actual_observations(obs_list, as_of_utc=as_of_utc)
            updated_n = sum(1 for o in outcomes if o.updated)
            summary[pid] = {
                "updated_count": updated_n,
                "state_version": mgr.state_version,
                "last_observed_date": mgr.last_observed_date,
                "last_actual_price": mgr.last_actual_price,
            }

        if self.e10_state_manager is not None:
            e10_pid = self.e10_state_manager.product_id
            obs_list = observations_by_product.get(e10_pid, [])
            outcomes = self.e10_state_manager.sync_actual_observations(obs_list, as_of_utc=as_of_utc)
            updated_n = sum(1 for o in outcomes if o.updated)
            summary[e10_pid] = {
                "updated_count": updated_n,
                "state_version": self.e10_state_manager.state_version,
                "last_observed_date": self.e10_state_manager.last_observed_date,
                "last_actual_price": self.e10_state_manager.last_actual_price,
            }

        self._refresh_legacy_views()
        return summary

    def get_state_diagnostics(
        self,
        *,
        latest_official_dates: dict[str, list[str]] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Return per-product W4 / EW1 MLOps state diagnostics."""
        diag: dict[str, dict[str, Any]] = {}
        for pid, mgr in sorted(self.state_managers.items()):
            lag = 0
            if latest_official_dates and pid in latest_official_dates:
                last_dt = _parse_iso_dt(mgr.last_observed_date)
                lag = sum(1 for d in latest_official_dates[pid] if _parse_iso_dt(d) > last_dt)
            diag[pid] = mgr.get_diagnostics(state_lag_cycles=lag)

        if self.e10_state_manager is not None:
            e10_pid = self.e10_state_manager.product_id
            lag = 0
            if latest_official_dates and e10_pid in latest_official_dates:
                if self.e10_state_manager.last_observed_date is None:
                    lag = len(latest_official_dates[e10_pid])
                else:
                    last_dt = _parse_iso_dt(self.e10_state_manager.last_observed_date)
                    lag = sum(1 for d in latest_official_dates[e10_pid] if _parse_iso_dt(d) > last_dt)
            diag[e10_pid] = self.e10_state_manager.get_diagnostics(state_lag_cycles=lag)
        return diag

    def _build_isolated_sarimax_manager_as_of(
        self,
        mgr: SARIMAXStateManager,
        *,
        strictly_before_utc: datetime,
    ) -> SARIMAXStateManager:
        """Build a read-only ephemeral SARIMAXStateManager containing ONLY actuals < strictly_before_utc."""
        with mgr._lock:
            prior_events = [
                dict(ev)
                for ev in mgr._applied_events
                if _parse_iso_dt(str(ev["effective_at_local"])) < strictly_before_utc
            ]
        isolated = SARIMAXStateManager(
            mgr.bundle_path,
            checkpoint_path=None,
            package_id=mgr.package_id,
            state_update_strategy=mgr.state_update_strategy,
            training_cutoff=mgr.training_cutoff,
            ledger_store=None,
        )
        if prior_events:
            isolated._replay_events(prior_events)
        return isolated

    def _build_isolated_e10_manager_as_of(
        self,
        e10_mgr: E10TransferStateManager,
        *,
        strictly_before_utc: datetime,
    ) -> E10TransferStateManager:
        """Build a read-only ephemeral E10TransferStateManager containing ONLY actuals < strictly_before_utc."""
        with e10_mgr._lock:
            prior_events = [
                dict(ev)
                for ev in e10_mgr._applied_events
                if _parse_iso_dt(str(ev["effective_at_local"])) < strictly_before_utc
            ]
        if not prior_events:
            raise ValueError(
                f"Historical E10 forecast before {strictly_before_utc.isoformat()} has no prior verified "
                "E10 actuals; synthetic E10 history is forbidden."
            )
        isolated = E10TransferStateManager(
            e10_mgr.bundle_path,
            checkpoint_path=None,
            package_id=e10_mgr.package_id,
            state_update_strategy=e10_mgr.state_update_strategy,
            ledger_store=None,
        )
        isolated._replay_events(prior_events)
        return isolated

    def _build_live_exog_dict(
        self,
        *,
        row: pd.Series,
        brent_val: float,
        fx_val: float,
        wti_val: float | None,
        cutoff_utc_iso: str,
    ) -> dict[str, float | None]:
        """Build point-in-time exogenous feature dict matching training schema without hardcoded fakes."""
        pit_market = self.market_store.resolve_as_of(cutoff_utc_iso)

        wti_ref = (
            float(wti_val)
            if (wti_val is not None and math.isfinite(float(wti_val)) and float(wti_val) > 0)
            else pit_market.get("wti_price")
        )
        spread: float | None
        if wti_ref is not None and math.isfinite(float(wti_ref)):
            spread = round(brent_val - float(wti_ref), 4)
        else:
            spread = pit_market.get("brent_wti_spread")

        raw_ret = row.get("brent_pct_change_safe") if hasattr(row, "get") else None
        brent_ret = (
            float(raw_ret)
            if (raw_ret is not None and pd.notna(raw_ret) and math.isfinite(float(raw_ret)))
            else pit_market.get("brent_pct_change_safe")
        )

        raw_vol = row.get("brent_volatility_7d") if hasattr(row, "get") else None
        brent_vol = (
            float(raw_vol)
            if (raw_vol is not None and pd.notna(raw_vol) and math.isfinite(float(raw_vol)))
            else pit_market.get("brent_volatility_7d")
        )

        return {
            "brent_price": brent_val,
            "wti_price": wti_ref,
            "usd_vnd": fx_val,
            "brent_wti_spread": spread,
            "brent_pct_change_safe": brent_ret,
            "brent_volatility_7d": brent_vol,
        }

    def predict(self, inputs: pd.DataFrame) -> pd.DataFrame:
        """Read-only 1-step-ahead forecast from updated W4 / EW1 state + Method B Tax Engine.

        Anti-leakage guarantee:
        - If `target_effective_at_local` is at or before a live manager's `last_observed_date`,
          uses an isolated ephemeral state replay strictly containing actuals `< target_effective_at_local`
          (never leaking post-cutoff observations and never mutating live state).
        - If `target_effective_at_local` predates the model's training cutoff (`<= base_last_observed_date`),
          explicitly raises `ValueError`.
        """
        rows: list[dict[str, Any]] = []
        now_utc = datetime.now(UTC)

        for _, row in inputs.iterrows():
            pid = str(row["product_id"])
            eff_ts = pd.Timestamp(row["effective_at_local"])
            origin_ts = eff_ts - pd.Timedelta(seconds=1)
            eff_utc = (
                eff_ts.tz_convert("UTC").to_pydatetime()
                if eff_ts.tzinfo
                else eff_ts.to_pydatetime().replace(tzinfo=UTC)
            )
            brent_val = float(row["brent_usd_per_barrel"])
            fx_val = float(row["usd_vnd_rate"])
            raw_wti = row.get("wti_usd_per_barrel") if hasattr(row, "get") else None
            wti_val = float(raw_wti) if raw_wti is not None and pd.notna(raw_wti) else None

            raw_cutoff = row.get("forecast_cutoff_utc") if hasattr(row, "get") else None
            if raw_cutoff is not None and pd.notna(raw_cutoff) and str(raw_cutoff).strip():
                cutoff_dt = _parse_iso_dt(str(raw_cutoff))
            else:
                cutoff_dt = min(now_utc, eff_utc)
            cutoff_utc_iso = _to_utc_iso(cutoff_dt)
            cutoff_date_str = cutoff_utc_iso[:10]

            exog_values = self._build_live_exog_dict(
                row=row,
                brent_val=brent_val,
                fx_val=fx_val,
                wti_val=wti_val,
                cutoff_utc_iso=cutoff_utc_iso,
            )

            used_fallback = False
            fallback_reason: str | None = None
            ref_date_str: str | None = None
            state_version: int | None = None
            last_obs_date: str | None = None
            strategy_name: str | None = None
            pi95_low: float | None = None
            pi95_high: float | None = None
            isolated_replay = False
            live_mgr: SARIMAXStateManager | E10TransferStateManager | None = None

            if pid in self.state_managers:
                mgr = self.state_managers[pid]
                if eff_utc <= mgr._base_last_dt:
                    raise ValueError(
                        f"Historical forecast target {eff_ts.isoformat()} predates or equals model "
                        f"training cutoff {mgr.base_last_observed_date} for {pid}; pre-training "
                        "historical forecasts are rejected to prevent in-sample leakage."
                    )
                if _parse_iso_dt(mgr.last_observed_date) >= eff_utc:
                    eval_mgr = self._build_isolated_sarimax_manager_as_of(
                        mgr, strictly_before_utc=eff_utc
                    )
                    isolated_replay = True
                else:
                    eval_mgr = mgr
                    live_mgr = mgr

                fc = eval_mgr.forecast_next(exog_values)
                baseline_yhat = float(fc["y_pred"])
                pi95_low = float(fc["pi95_low"])
                pi95_high = float(fc["pi95_high"])
                state_version = int(fc["state_version"])
                last_obs_date = str(fc["last_observed_date"])
                strategy_name = str(fc["state_update_strategy"])
                ref_date_str = last_obs_date[:10]

                if not (math.isfinite(baseline_yhat) and baseline_yhat > 0):
                    baseline_yhat = float(eval_mgr.last_actual_price)
                    used_fallback = True
                    fallback_reason = "non_positive_sarimax_v2_forecast"
            elif pid == "gasoline_e10_ron95_iii" and self.e10_state_manager is not None:
                e10_mgr = self.e10_state_manager
                if (
                    e10_mgr.last_observed_date is not None
                    and _parse_iso_dt(e10_mgr.last_observed_date) >= eff_utc
                ):
                    eval_e10 = self._build_isolated_e10_manager_as_of(
                        e10_mgr, strictly_before_utc=eff_utc
                    )
                    isolated_replay = True
                else:
                    eval_e10 = e10_mgr
                    live_mgr = e10_mgr

                fc = eval_e10.forecast_next(exog_values)
                baseline_yhat = float(fc["y_pred"])
                pi95_low = float(fc["pi95_low"])
                pi95_high = float(fc["pi95_high"])
                state_version = int(fc["state_version"])
                last_obs_date = str(fc["last_observed_date"])
                strategy_name = str(fc["state_update_strategy"])
                ref_date_str = last_obs_date[:10]
                used_fallback = False
                fallback_reason = "e10_provisional_transfer_ew1"
            else:
                raise ValueError(
                    f"Product {pid!r} has no fitted SARIMAX V2 or E10 EW1 state manager in package {self.package_id}."
                )

            # Apply Method B Tax Policy Engine using the active/isolated state's reference_date
            # and strict point-in-time as_of_date (never silently swallowing exceptions).
            t_date_str = eff_ts.date().isoformat()
            tax_delta_vnd = 0.0
            final_yhat = baseline_yhat
            if ref_date_str:
                try:
                    delta = self._tax_engine.compute_policy_delta(
                        fuel_type=pid,
                        baseline_price_vnd=baseline_yhat,
                        reference_date=ref_date_str,
                        target_date=t_date_str,
                        as_of_date=cutoff_date_str,
                    )
                    tax_delta_vnd = float(delta.verified_delta_vnd)
                    final_yhat = float(delta.adjusted_forecast_vnd)
                    if pi95_low is not None and pi95_high is not None:
                        pi95_low = round(pi95_low + tax_delta_vnd, 2)
                        pi95_high = round(pi95_high + tax_delta_vnd, 2)
                except Exception as exc:
                    logger.error(
                        "TaxPolicyEngine failed for product=%s ref=%s target=%s as_of=%s: %s",
                        pid,
                        ref_date_str,
                        t_date_str,
                        cutoff_date_str,
                        exc,
                    )
                    raise RuntimeError(
                        f"TaxPolicyEngine failed for {pid} (ref={ref_date_str}, target={t_date_str}): {exc}"
                    ) from exc

            # Only update live diagnostics when forecasting from live state (not isolated historical replay)
            if live_mgr is not None and not isolated_replay:
                live_mgr.record_last_forecast_diagnostics(
                    tax_reference_date=ref_date_str,
                    tax_adjustment_vnd=round(tax_delta_vnd, 2),
                    baseline_forecast_vnd=round(baseline_yhat, 2),
                    final_forecast_vnd=round(final_yhat, 2),
                )

            rows.append(
                {
                    "product_id": pid,
                    "effective_at_local": eff_ts,
                    "forecast_origin_local": origin_ts,
                    "horizon": 1,
                    "y_pred": round(float(final_yhat), 2),
                    "baseline_forecast_vnd": round(float(baseline_yhat), 2),
                    "tax_adjustment_vnd": round(float(tax_delta_vnd), 2),
                    "tax_reference_date": ref_date_str,
                    "final_forecast_vnd": round(float(final_yhat), 2),
                    "pi95_low": pi95_low,
                    "pi95_high": pi95_high,
                    "state_version": state_version,
                    "last_observed_date": last_obs_date,
                    "state_update_strategy": strategy_name,
                    "isolated_historical_replay": isolated_replay,
                    "model_version": self.model_version,
                    "used_fallback": used_fallback,
                    "fallback_reason": fallback_reason,
                }
            )

        return pd.DataFrame(rows)


def load_v2_model_package(
    root: Path,
    manifest: dict[str, Any],
    *,
    checkpoint_dir: Path | None = None,
    ledger_store: Any | None = None,
    raw_dir: Path | None = None,
    tax_policy_csv: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Verify SHA-256 of every V2 artifact and construct (models, feature_schema, dependencies)."""
    for rel_path, meta in manifest["artifacts"].items():
        if "xgboost" in rel_path.lower():
            raise ValueError(f"Legacy XGBoost artifact forbidden in V2 package: {rel_path}")
        art_path = root / rel_path
        if not art_path.is_file():
            raise FileNotFoundError(f"Missing V2 artifact: {art_path}")
        actual_sha = _sha256_file(art_path)
        if actual_sha != meta["sha256"]:
            raise ValueError(f"V2 artifact SHA-256 mismatch: {rel_path}")

    package_id = str(manifest["package_id"])
    product_bundles: dict[str, dict[str, Any]] = {}
    state_managers: dict[str, SARIMAXStateManager] = {}

    for prod, pmeta in manifest["models"]["primary"]["products"].items():
        bundle_path = root / pmeta["artifact"]
        ckpt_path = (checkpoint_dir / f"{prod}.state.json") if checkpoint_dir is not None else None
        mgr = SARIMAXStateManager(
            bundle_path,
            checkpoint_path=ckpt_path,
            package_id=package_id,
            state_update_strategy=str(pmeta.get("refit_strategy") or "W4_fixed_state_update"),
            training_cutoff=str(
                pmeta.get("training_cutoff")
                or manifest.get("dataset", {}).get("training_cutoff_exclusive", "2026-01-01")
            ),
            ledger_store=ledger_store,
        )
        state_managers[prod] = mgr
        product_bundles[prod] = mgr._base_bundle

    e10_bundle = None
    e10_state_manager: E10TransferStateManager | None = None
    e10_art = root / "e10_provisional" / "e10_transfer_bundle.joblib"
    if e10_art.is_file():
        e10_ckpt = (checkpoint_dir / "gasoline_e10_ron95_iii.state.json") if checkpoint_dir is not None else None
        e10_state_manager = E10TransferStateManager(
            e10_art,
            checkpoint_path=e10_ckpt,
            package_id=package_id,
            state_update_strategy="EW1_fixed_transfer_state_update",
            ledger_store=ledger_store,
        )
        e10_bundle = e10_state_manager._base_bundle

    market_store = PointInTimeMarketFeatureStore(
        raw_dir=raw_dir or DEFAULT_RAW_DIR,
        market_db_store=ledger_store,
    )
    tax_engine = TaxPolicyEngine.from_csv(tax_policy_csv or DEFAULT_TAX_POLICY_CSV)

    primary_adapter = SARIMAXV2ModelAdapter(
        product_bundles=product_bundles,
        state_managers=state_managers,
        e10_state_manager=e10_state_manager,
        e10_bundle=e10_bundle,
        market_store=market_store,
        tax_engine=tax_engine,
        package_id=package_id,
    )
    bog_prob = joblib.load(root / manifest["models"]["bog_probability"]["artifact"])
    bog_scen = joblib.load(root / manifest["models"]["bog_scenario"]["artifact"])

    feature_schema = {
        "schema_version": "petrotwin-feature-schema-v2",
        "package_id": package_id,
        "timezone": manifest["forecast"].get("timezone", "Asia/Ho_Chi_Minh"),
        "price_forecast": {
            "required_input_columns": [
                "product_id",
                "effective_at_local",
                "brent_usd_per_barrel",
                "usd_vnd_rate",
                "brent_observation_date",
                "fx_observation_date",
            ],
            "forbidden_prediction_inputs": ["price_value", "y_true", "target_fuel_price"],
            "optional_metadata_columns": [
                "unit_code",
                "wti_usd_per_barrel",
                "wti_observation_date",
                "forecast_cutoff_utc",
                "brent_pct_change_safe",
                "brent_volatility_7d",
            ],
        },
        "models": {
            "primary": {
                "name": "sarimax_v2_per_product",
                "version": "sarimax-v2",
                "family": "sarimax",
                "known_products": sorted(set(product_bundles.keys()) | {"gasoline_e10_ron95_iii"}),
            },
            "bog_probability": {
                "required_feature_columns": list(bog_prob.feature_columns),
                "required_metadata_columns": ["product_id", "effective_at_local", "forecast_origin_local"],
            },
            "bog_scenario": {
                "required_input_columns": [
                    "product_id",
                    "effective_at_local",
                    "forecast_origin_local",
                    "unit_code",
                    "y_pred",
                    "p_spend",
                ],
            },
        },
    }

    metadata_text = (root / "metadata.json").read_text(encoding="utf-8")
    deps = json.loads(metadata_text).get("dependencies", {})
    models = {
        "primary": primary_adapter,
        "bog_probability": bog_prob,
        "bog_scenario": bog_scen,
    }
    return models, feature_schema, deps
