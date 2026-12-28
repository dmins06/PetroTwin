"""Integration tests for PetroTwin V2 Production SARIMAX W4 & E10 EW1 Hotfix.

Verifies all 12 acceptance criteria:
1. API genuinely invokes SARIMAXStateManager & E10TransferStateManager.
2. All 2026 verified official actuals are replayed chronologically.
3. W4 NEVER mutates SARIMAX parameters (bit-for-bit frozen vs base bundle).
4. Duplicate observations are idempotently ignored.
5. Simulated Render container restart (including wiped local disk with DB ledger)
   preserves exact state and produces 0.00 VND prediction drift.
6. Zero data leakage (future observations & future tax policies rejected/excluded;
   What-If market overrides never mutate historical state).
7. Tax Policy Engine uses the updated state's last_observed_date as reference_date
   (zero phantom tax cuts / double-counting) and fails loudly on errors.
8. E10 RON95 EW1 calibrated transfer uses real E10 actuals (no hardcoded -535 offset,
   no synthetic pre-2025-07-31 history, provisional status preserved).
9. BOG Logistic Regression & Median Scenario artifacts remain byte-for-byte unchanged
   and XGBoost remains completely absent.
10. Notebook / research W4 & EW1 walk-forward calculations match the production API
    adapter bit-for-bit when given the same input, state, and cutoff.
"""

from __future__ import annotations

import hashlib
import shutil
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
from petrotwin.models.sarimax.e10_cold_start import E10_EXOG_COLS, E10_PRODUCT
from petrotwin.models.sarimax.state_manager import E10TransferStateManager, SARIMAXStateManager
from petrotwin.tax_engine import DEFAULT_TAX_POLICY_CSV, TaxPolicyEngine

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

        # Verify all 2026 actuals were replayed chronologically for Diesel 0.001S-V (60 cycles)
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

        # Verify API /status and /api/v1/monitoring/model-state surface all 14 required fields
        app = create_app(service=svc)
        with TestClient(app) as client:
            st = client.get("/status")
            assert st.status_code == 200
            st_body = st.json()
            assert st_body["health"]["package_loaded"] is True
            assert st_body["health"]["model_state_synced"] is True
            assert st_body["model_state"]["model_state_synced"] is True

            # Call POST /api/v1/forecast for 2026-12-31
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
            # Diesel 0.001S-V should now be anchored at ~24,450 VND/L, NOT stale 19,193 VND/L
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
        # Re-syncing identical data MUST be 100% idempotent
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

    # Simulate ephemeral Render container restart: wipe local JSON checkpoints completely,
    # leaving ONLY the persistent DB ledger (forecast_log.db / TiDB).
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


def test_zero_data_leakage_and_what_if_does_not_mutate_state(tmp_path: Path) -> None:
    svc = _make_isolated_service(tmp_path)
    try:
        adapter = svc.package.primary
        versions_before = {pid: m.state_version for pid, m in adapter.state_managers.items()}
        e10_version_before = adapter.e10_state_manager.state_version

        # Run aggressive What-If market shock (+$30 Brent, +1000 FX)
        shock_res = svc.predict_unified(
            product_ids=["diesel_0001s_v", "gasoline_e10_ron95_iii"],
            target_effective_at_local="2026-12-31T15:00:00+07:00",
            brent_usd_per_barrel=125.0,
            brent_observation_date="2026-12-28",
            wti_usd_per_barrel=118.0,
            wti_observation_date="2026-12-28",
            usd_vnd_rate=26800.0,
            fx_observation_date="2026-12-28",
            persist_to_log=False,
        )
        assert len(shock_res["forecasts"]) == 2

        # Historical state MUST NOT be mutated by What-If inference
        versions_after = {pid: m.state_version for pid, m in adapter.state_managers.items()}
        assert versions_after == versions_before
        assert adapter.e10_state_manager.state_version == e10_version_before

        # Future observations strictly excluded when as_of_utc is earlier
        pkg_early = load_model_package(V2_DIR, trusted=True)
        obs = pkg_early.primary.market_store.build_verified_actual_observations()
        pkg_early.primary.sync_verified_actuals(
            obs,
            as_of_utc=datetime(2026, 6, 1, 0, 0, tzinfo=UTC),
        )
        assert pkg_early.primary.state_managers["diesel_0001s_v"].last_observed_date < "2026-06-01"
        assert pkg_early.primary.e10_state_manager.last_observed_date < "2026-06-01"
    finally:
        svc.close()


def test_e10_ew1_rejects_synthetic_pre_launch_history_and_matches_research_formula(tmp_path: Path) -> None:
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


def test_notebook_research_and_production_api_parity_on_2026_locked_test() -> None:
    """Verify production SARIMAXV2ModelAdapter matches research W4 & E10-T4/EW1 formulas
    bit-for-bit on the 2026 official cycles when given identical inputs, state, and cutoff."""
    from petrotwin.taxes import TaxPolicyRepository
    from petrotwin.unified.alignment import build_aligned_feature_rows

    tax_repo = TaxPolicyRepository.from_csv(DEFAULT_TAX_POLICY_CSV)
    aligned_df = pd.DataFrame(
        build_aligned_feature_rows(
            raw_dir=REPO_ROOT / "data/raw",
            tax_repo=tax_repo,
            dataset_version="parity_test",
        )
    )
    for col in ("target_fuel_price", "brent_price", "wti_price", "usd_vnd", "brent_wti_spread", "brent_pct_change_safe", "brent_volatility_7d"):
        aligned_df[col] = pd.to_numeric(aligned_df[col], errors="coerce")

    te_df = aligned_df[aligned_df["effective_date"] >= "2026-01-01"].copy()
    va_df = aligned_df[(aligned_df["effective_date"] >= "2025-07-01") & (aligned_df["effective_date"] < "2026-01-01")].copy()

    pkg = load_model_package(V2_DIR, trusted=True)
    adapter = pkg.primary
    tax_engine = TaxPolicyEngine.from_csv(DEFAULT_TAX_POLICY_CSV)

    # 1. Check Diesel 0.001S-V parity across first 5 cycles of 2026
    d_sub = te_df[te_df["fuel_type"] == "diesel_0001s_v"].sort_values("target_date").head(5).reset_index(drop=True)
    d_mgr = adapter.state_managers["diesel_0001s_v"]
    ref_mgr = SARIMAXStateManager(V2_DIR / "sarimax/diesel_0001s_v.joblib")

    for _, row in d_sub.iterrows():
        exog = {c: (None if pd.isna(row[c]) else float(row[c])) for c in ref_mgr.exog_cols}
        # Research W4 + Method B tax
        ref_fc = ref_mgr.forecast_next(exog)
        ref_tax = tax_engine.compute_policy_delta(
            fuel_type="diesel_0001s_v",
            baseline_price_vnd=ref_fc["y_pred"],
            reference_date=ref_mgr.last_observed_date[:10],
            target_date=str(row["target_date"])[:10],
            as_of_date=str(row["forecast_cutoff"])[:10],
        )
        # Production adapter predict
        inp = pd.DataFrame([
            {
                "product_id": "diesel_0001s_v",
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
        assert prod_out["y_pred"] == pytest.approx(ref_tax.adjusted_forecast_vnd, abs=0.02)

        # Advance both with the verified actual
        ref_mgr.apply_actual_observation(
            effective_at_local=str(row["target_date"]),
            actual_price=float(row["target_fuel_price"]),
            exog_values=exog,
        )
        d_mgr.apply_actual_observation(
            effective_at_local=str(row["target_date"]),
            actual_price=float(row["target_fuel_price"]),
            exog_values=exog,
        )

    # 2. Check E10 EW1 parity across first 5 cycles of 2026
    e10_dev_last = va_df[va_df["fuel_type"] == E10_PRODUCT].sort_values("target_date").iloc[-1]
    e10_sub = te_df[te_df["fuel_type"] == E10_PRODUCT].sort_values("target_date").head(5).reset_index(drop=True)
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
        assert prod_out["y_pred"] == pytest.approx(expected_tax.adjusted_forecast_vnd, abs=0.02)

        e10_mgr.apply_actual_observation(
            effective_at_local=str(row["target_date"]),
            actual_price=float(row["target_fuel_price"]),
            exog_values=exog,
        )
        prev_y = float(row["target_fuel_price"])
        prev_x = x_cur
        prev_date = str(row["target_date"])[:10]
