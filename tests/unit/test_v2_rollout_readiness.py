"""PetroTwin V2 Final Rollout Readiness Tests:
- W4 SARIMAXStateManager (actual-only, idempotent, restart-deterministic, rollback, thread-safe)
- FastAPI V2 Tax Policy & E10 Provisional Release Policy endpoints
- TiDB Migrations 008/009/010 non-destructive idempotency check
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from petrotwin.models.sarimax.state_manager import SARIMAXStateManager

REPO_ROOT = Path(__file__).resolve().parents[2]
RON95_BUNDLE = REPO_ROOT / "artifacts/models/petrotwin-v2/sarimax/gasoline_ron95_iii.joblib"


def test_w4_state_manager_actual_only_idempotency_restart_and_rollback(tmp_path: Path) -> None:
    ckpt = tmp_path / "ron95_state.json"
    mgr = SARIMAXStateManager(RON95_BUNDLE, checkpoint_path=ckpt)
    sample_exog = {
        "brent_price": 74.0,
        "usd_vnd": 25400.0,
        "brent_wti_spread": 3.5,
        "brent_pct_change_safe": 0.01,
        "brent_volatility_7d": 0.015,
    }
    base_fc = mgr.forecast_next(sample_exog)
    assert base_fc["state_version"] == 0

    # Reject predicted/synthetic prices and market-only updates without actual price
    with pytest.raises(ValueError, match="observation_type='actual'"):
        mgr.apply_actual_observation(
            effective_at_local="2026-01-08T15:00:00+07:00",
            actual_price=21500.0,
            exog_values=sample_exog,
            observation_type="predicted",
        )
    with pytest.raises(ValueError, match="actual_price"):
        mgr.apply_actual_observation(
            effective_at_local="2026-01-08T15:00:00+07:00",
            actual_price=None,
            exog_values=sample_exog,
        )

    # Apply genuine actual observation (W4 refit=False)
    out1 = mgr.apply_actual_observation(
        effective_at_local="2026-01-08T15:00:00+07:00",
        actual_price=21850.0,
        exog_values=sample_exog,
    )
    assert out1.updated is True
    assert out1.state_version == 1

    # Duplicate actual observation MUST be idempotent
    out_dup = mgr.apply_actual_observation(
        effective_at_local="2026-01-08T15:00:00+07:00",
        actual_price=21850.0,
        exog_values=sample_exog,
    )
    assert out_dup.updated is False
    assert out_dup.reason == "duplicate_event_ignored"
    assert out_dup.state_version == 1

    fc_after = mgr.forecast_next(sample_exog)

    # Simulated Render container restart: new manager reloads checkpoint and matches bit-for-bit
    mgr_restarted = SARIMAXStateManager(RON95_BUNDLE, checkpoint_path=ckpt)
    assert mgr_restarted.state_version == 1
    fc_restarted = mgr_restarted.forecast_next(sample_exog)
    assert fc_restarted["y_pred"] == fc_after["y_pred"]
    assert fc_restarted["pi95_low"] == fc_after["pi95_low"]
    assert fc_restarted["pi95_high"] == fc_after["pi95_high"]

    # Deterministic rollback to version 0 restores exact base prediction
    mgr_restarted.rollback_to_version(0)
    assert mgr_restarted.state_version == 0
    assert mgr_restarted.forecast_next(sample_exog)["y_pred"] == base_fc["y_pred"]


def test_w4_state_manager_concurrent_requests_thread_safe(tmp_path: Path) -> None:
    mgr = SARIMAXStateManager(RON95_BUNDLE, checkpoint_path=tmp_path / "conc.json")
    exog = {
        "brent_price": 75.0,
        "usd_vnd": 25450.0,
        "brent_wti_spread": 3.2,
        "brent_pct_change_safe": 0.005,
        "brent_volatility_7d": 0.012,
    }
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(mgr.forecast_next, exog) for _ in range(12)]
        preds = [f.result()["y_pred"] for f in futs]
    assert len(set(preds)) == 1


def test_fastapi_v2_tax_policy_and_e10_provisional_endpoints() -> None:
    with TestClient(app) as client:
        r_e10 = client.get("/api/v1/tax-policy/gasoline_e10_ron95_iii", params={"target_date": "2026-03-27"})
        assert r_e10.status_code == 200
        body = r_e10.json()
        assert body["is_e10_provisional"] is True
        assert body["e10_release_policy"]["status"] == "provisional"
        assert body["e10_release_policy"]["approved_for_production_promotion"] is False
        assert body["snapshot"]["ept"]["tax_amount"] == 0.0

        r_scen = client.post(
            "/api/v1/tax-scenario",
            json={
                "scenario_name": "staging_vat_10_check",
                "product_id": "gasoline_ron95_iii",
                "target_date": "2026-05-01",
                "baseline_forecast_vnd": 22000.0,
                "hypothetical_vat_rate": 10.0,
                "hypothetical_ept_amount": 4000.0,
            },
        )
        assert r_scen.status_code == 200
        sbody = r_scen.json()
        assert sbody["is_hypothetical_scenario"] is True
        assert sbody["adjusted_forecast_vnd"] > 22000.0


def test_tidb_v2_migrations_are_idempotent_and_non_destructive() -> None:
    for fname in (
        "008_tax_policy_tables.sql",
        "009_wti_and_crude_oil_tables.sql",
        "010_unified_dataset_registry.sql",
        "011_sarimax_state_ledger.sql",
    ):
        sql = (REPO_ROOT / "database/mysql" / fname).read_text(encoding="utf-8").upper()
        assert "CREATE TABLE IF NOT EXISTS" in sql
        assert "DROP TABLE" not in sql
        assert "TRUNCATE" not in sql


def test_v2_tax_history_crude_oil_and_status_endpoints_and_mlops_config() -> None:
    import yaml

    mlops = yaml.safe_load((REPO_ROOT / "configs/mlops.yaml").read_text(encoding="utf-8"))
    assert "fallback_model_role" not in mlops["package"]
    assert mlops["package"]["default_model_role"] == "primary"
    assert mlops["package"]["state_update_strategy"] == "W4_fixed_state_update"
    assert "wti" in mlops["trigger"]["watched_sources"]

    with TestClient(app) as client:
        st = client.get("/status")
        assert st.status_code == 200
        assert "health" in st.json()

        hist = client.get("/api/v1/tax-history/gasoline_ron95_iii")
        assert hist.status_code == 200
        hbody = hist.json()
        assert hbody["count"] > 10
        assert any(p["tax_type"] == "VAT" for p in hbody["policies"])
        assert any(p["tax_type"] == "EPT" for p in hbody["policies"])

        crude = client.get("/api/v1/market/crude-oil", params={"limit": 30})
        assert crude.status_code == 200
        cbody = crude.json()
        assert cbody["instrument_type"] == "spot"
        assert cbody["brent_series_id"] == "DCOILBRENTEU"
        assert cbody["wti_series_id"] == "DCOILWTICO"
        assert cbody["latest"]["brent_spot"] is not None
        assert cbody["latest"]["wti_spot"] is not None
