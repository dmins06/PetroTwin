"""TiDB / MySQL 8+ live integration tests for Migration 011 & SARIMAX W4 / E10 EW1 State Ledger.

Runs automatically when PETROTWIN_DB_HOST is configured (e.g. GitHub Actions MySQL 8.0 service
container or TiDB Cloud staging). Verifies:
1. Migration 011 (`database/mysql/011_sarimax_state_ledger.sql`) executes cleanly & idempotently.
2. SARIMAXStateManager (W4) and E10TransferStateManager (EW1) persist events to `sarimax_state_ledger`.
3. Duplicate observations are idempotently ignored (no duplicate rows in DB).
4. Concurrent requests via ThreadPoolExecutor are thread-safe.
5. Simulated Render container restart (no local disk checkpoint) restores exact state from MySQL/TiDB
   with 0.00 VND prediction drift.
6. Rollback to version 0 atomically clears ledger rows and restores exact base prediction.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import text

from petrotwin.db.tidb import DatabaseConfig, TiDBForecastLogStore, is_tidb_configured
from petrotwin.models.sarimax.state_manager import E10TransferStateManager, SARIMAXStateManager

REPO_ROOT = Path(__file__).resolve().parents[2]
V2_DIR = REPO_ROOT / "artifacts/models/petrotwin-v2"
MIGRATION_011 = REPO_ROOT / "database/mysql/011_sarimax_state_ledger.sql"

pytestmark = pytest.mark.skipif(
    not is_tidb_configured(),
    reason="PETROTWIN_DB_HOST not configured; skipping live MySQL/TiDB state ledger test.",
)


def _execute_sql_script(store: TiDBForecastLogStore, sql_path: Path) -> None:
    lines = [
        line
        for line in sql_path.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    ]
    cleaned = "\n".join(lines)
    statements = [s.strip() for s in cleaned.split(";") if s.strip()]
    assert statements, f"No SQL statements found in {sql_path}"
    with store.engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))


def test_mysql_tidb_migration_011_ledger_idempotency_concurrency_restart_and_rollback() -> None:
    cfg = DatabaseConfig.from_env()
    assert cfg is not None
    store = TiDBForecastLogStore.from_config(cfg)
    try:
        assert store.ping() is True

        # 1. Execute Migration 011 TWICE to prove idempotency
        _execute_sql_script(store, MIGRATION_011)
        _execute_sql_script(store, MIGRATION_011)

        pkg_id = "ci-mysql-ledger-test-pkg"
        d_bundle = V2_DIR / "sarimax/diesel_0001s_v.joblib"
        e10_bundle = V2_DIR / "e10_provisional/e10_transfer_bundle.joblib"

        # Clean any prior CI rows for this isolated test package_id
        with store.engine.begin() as conn:
            conn.execute(
                text("DELETE FROM sarimax_state_ledger WHERE package_id = :pkg"),
                {"pkg": pkg_id},
            )

        # 2. Persist W4 & EW1 observations strictly via MySQL/TiDB ledger (checkpoint_path=None)
        mgr = SARIMAXStateManager(d_bundle, checkpoint_path=None, package_id=pkg_id, ledger_store=store)
        e10 = E10TransferStateManager(e10_bundle, checkpoint_path=None, package_id=pkg_id, ledger_store=store)

        exog1 = {
            "brent_price": 76.0,
            "usd_vnd": 25400.0,
            "brent_wti_spread": 3.5,
            "brent_pct_change_safe": 0.01,
            "brent_volatility_7d": 0.015,
        }
        exog2 = {
            "brent_price": 78.5,
            "usd_vnd": 25450.0,
            "brent_wti_spread": 3.8,
            "brent_pct_change_safe": 0.02,
            "brent_volatility_7d": 0.018,
        }

        base_fc = mgr.forecast_next(exog2)
        out1 = mgr.apply_actual_observation(
            effective_at_local="2026-01-08T15:00:00+07:00",
            actual_price=18500.0,
            exog_values=exog1,
        )
        out2 = mgr.apply_actual_observation(
            effective_at_local="2026-01-15T15:00:00+07:00",
            actual_price=19100.0,
            exog_values=exog2,
        )
        assert out1.updated is True and out1.state_version == 1
        assert out2.updated is True and out2.state_version == 2
        assert mgr.last_persistence_error is None

        # 3. Duplicate observation MUST be idempotent and NOT create duplicate rows in DB
        dup = mgr.apply_actual_observation(
            effective_at_local="2026-01-15T15:00:00+07:00",
            actual_price=19100.0,
            exog_values=exog2,
        )
        assert dup.updated is False
        assert dup.reason == "duplicate_event_ignored"

        db_rows = store.load_state_ledger_events(
            package_id=pkg_id,
            product_id="diesel_0001s_v",
            base_artifact_sha256=mgr._base_sha256,
        )
        assert len(db_rows) == 2

        # Also test E10 EW1 persistence on MySQL/TiDB
        e10_out = e10.apply_actual_observation(
            effective_at_local="2026-01-08T15:00:00+07:00",
            actual_price=19400.0,
            exog_values=exog1,
        )
        assert e10_out.updated is True
        assert e10.last_persistence_error is None
        e10_fc_before = e10.forecast_next(exog2)

        # 4. Concurrent forecast requests MUST be thread-safe and deterministic
        with ThreadPoolExecutor(max_workers=4) as pool:
            preds = [f.result()["y_pred"] for f in [pool.submit(mgr.forecast_next, exog2) for _ in range(12)]]
        assert len(set(preds)) == 1
        fc_before_restart = mgr.forecast_next(exog2)

        # 5. Simulated Render restart (no disk checkpoint, fresh manager loading ONLY from MySQL/TiDB)
        mgr_restarted = SARIMAXStateManager(
            d_bundle, checkpoint_path=None, package_id=pkg_id, ledger_store=store
        )
        e10_restarted = E10TransferStateManager(
            e10_bundle, checkpoint_path=None, package_id=pkg_id, ledger_store=store
        )
        assert mgr_restarted.state_version == 2
        assert mgr_restarted.last_actual_price == pytest.approx(19100.0)
        assert mgr_restarted.forecast_next(exog2)["y_pred"] == fc_before_restart["y_pred"]
        assert e10_restarted.state_version == 1
        assert e10_restarted.forecast_next(exog2)["y_pred"] == e10_fc_before["y_pred"]

        # 6. Rollback to version 0 clears DB ledger atomically and restores exact base forecast
        mgr_restarted.rollback_to_version(0)
        assert mgr_restarted.state_version == 0
        assert mgr_restarted.forecast_next(exog2)["y_pred"] == base_fc["y_pred"]
        assert (
            store.load_state_ledger_events(
                package_id=pkg_id,
                product_id="diesel_0001s_v",
                base_artifact_sha256=mgr._base_sha256,
            )
            == []
        )

        # Clean up isolated test rows
        with store.engine.begin() as conn:
            conn.execute(
                text("DELETE FROM sarimax_state_ledger WHERE package_id = :pkg"),
                {"pkg": pkg_id},
            )
    finally:
        store.close()
