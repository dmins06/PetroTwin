"""Performance and reliability regression tests for Render /health & /ready checks.

Guards against the Render deployment hang ("Waiting for internal health check to return
a successful response code at port 10000/health") by verifying:
1. /health and /ready respond well under 1.0s (far below Render's 5s timeout).
2. /health and /ready NEVER scan full fuel/market history or replay SARIMAX/E10 state.
3. State diagnostics are cached on sync_model_state() and updated after re-sync.
4. Degraded / HTTP 503 not_ready semantics remain intact for unsynced, lagging,
   persistence-failed, sync-errored, or DB-timed-out states (never hardcoded healthy).
5. Bounded health-probe timeouts prevent hung DB calls from exceeding Render's 5s limit.
6. Concurrent slow ledger persistence does not block or deadlock /health.
7. render.yaml keeps healthCheckPath == '/health' (never bypassed to '/live').
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.service import PetroTwinForecastService

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_isolated_service(tmp_path: Path) -> PetroTwinForecastService:
    base_cfg = yaml.safe_load((REPO_ROOT / "configs/mlops.yaml").read_text(encoding="utf-8"))
    base_cfg["monitoring"]["db_path"] = str(tmp_path / "forecast_log.db")
    base_cfg["package"]["registry_path"] = str(tmp_path / "registry.json")
    base_cfg["trigger"]["state_path"] = str(tmp_path / "trigger_state.json")
    cfg_path = tmp_path / "mlops.yaml"
    cfg_path.write_text(yaml.safe_dump(base_cfg, sort_keys=False), encoding="utf-8")
    return PetroTwinForecastService(config_path=cfg_path, repo_root=REPO_ROOT, auto_load=True)


def test_render_yaml_preserves_health_check_path() -> None:
    """Requirement 11: Never bypass readiness by switching healthCheckPath to /live."""
    render_cfg = yaml.safe_load((REPO_ROOT / "render.yaml").read_text(encoding="utf-8"))
    api_svc = next(s for s in render_cfg["services"] if s["name"] == "petrotwin-api")
    assert api_svc["healthCheckPath"] == "/health"


def test_health_and_ready_are_fast_and_never_scan_history_or_replay_sarimax(
    tmp_path: Path,
) -> None:
    """/health and /ready must respond < 1s with zero full-history scans and zero SARIMAX replays."""
    svc = _make_isolated_service(tmp_path)
    app = create_app(service=svc)
    try:
        primary = svc.package.primary
        assert svc._cached_official_dates is not None
        assert svc._cached_state_diagnostics is not None

        with (
            patch.object(
                svc,
                "_collect_verified_actual_observations",
                side_effect=AssertionError("Health/ready must NEVER scan full verified history!"),
            ),
            patch.object(
                primary.market_store,
                "build_verified_actual_observations",
                side_effect=AssertionError("Health/ready must NEVER call build_verified_actual_observations!"),
            ),
            patch.object(
                primary.market_store,
                "refresh_from_tidb",
                side_effect=AssertionError("Health/ready must NEVER call refresh_from_tidb!"),
            ),
            patch.object(
                primary,
                "sync_verified_actuals",
                side_effect=AssertionError("Health/ready must NEVER replay SARIMAX state!"),
            ),
            TestClient(app) as client,
        ):
            for mgr in primary.state_managers.values():
                mgr._replay_events = MagicMock(
                    side_effect=AssertionError("Health/ready must NEVER call _replay_events!")
                )
            if primary.e10_state_manager is not None:
                primary.e10_state_manager._replay_events = MagicMock(
                    side_effect=AssertionError("Health/ready must NEVER call E10 _replay_events!")
                )

            health_latencies_ms: list[float] = []
            ready_latencies_ms: list[float] = []
            for _ in range(5):
                t0 = time.perf_counter()
                h_resp = client.get("/health")
                health_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                assert h_resp.status_code == 200
                h_body = h_resp.json()
                assert h_body["status"] == "ok"
                assert h_body["model_state_synced"] is True
                assert h_body["state_freshness_status"] == "up_to_date"

                t1 = time.perf_counter()
                r_resp = client.get("/ready")
                ready_latencies_ms.append((time.perf_counter() - t1) * 1000.0)
                assert r_resp.status_code == 200
                r_body = r_resp.json()
                assert r_body["ready"] is True
                assert r_body["model_state_synced"] is True

            assert max(health_latencies_ms) < 1000.0, f"/health too slow: {health_latencies_ms}"
            assert max(ready_latencies_ms) < 1000.0, f"/ready too slow: {ready_latencies_ms}"
    finally:
        svc.close()


def test_health_and_ready_still_report_degraded_and_503_on_unsynced_lag_or_errors(
    tmp_path: Path,
) -> None:
    """Cached diagnostics must NEVER hardcode healthy status when state is unsynced, lagging, or errored."""
    svc = _make_isolated_service(tmp_path)
    app = create_app(service=svc)
    try:
        with TestClient(app) as client:
            # 1. Uninitialized / never synced cache -> degraded + 503
            saved_dates = svc._cached_official_dates
            svc._cached_official_dates = None
            h_uninit = client.get("/health").json()
            r_uninit = client.get("/ready")
            assert h_uninit["status"] == "degraded"
            assert h_uninit["model_state_synced"] is False
            assert h_uninit["state_freshness_status"] == "uninitialized"
            assert r_uninit.status_code == 503
            assert r_uninit.json()["ready"] is False
            svc._cached_official_dates = saved_dates

            # 2. Lagging state -> degraded + 503 (detected immediately without full history scan)
            d_mgr = svc.package.primary.state_managers["diesel_0001s_v"]
            full_v = d_mgr.state_version
            d_mgr.rollback_to_version(full_v - 2)
            h_lag = client.get("/health").json()
            r_lag = client.get("/ready")
            assert h_lag["status"] == "degraded"
            assert h_lag["state_freshness_status"] == "lagging"
            assert h_lag["model_state_synced"] is False
            assert r_lag.status_code == 503

            # Re-sync updates cache and recovers healthy/ready
            svc.sync_model_state()
            assert client.get("/health").json()["status"] == "ok"
            assert client.get("/ready").status_code == 200

            # 3. Persistence error -> degraded + 503
            d_mgr._last_persistence_error = "ledger_write_failed(SimulatedTiDBError)"
            h_pers = client.get("/health").json()
            r_pers = client.get("/ready")
            assert h_pers["status"] == "degraded"
            assert h_pers["dependencies"]["state_persistence"] == "error"
            assert r_pers.status_code == 503
            d_mgr._last_persistence_error = None

            # 4. Sync error -> degraded + 503
            svc._last_state_sync_error = "TimeoutError: TiDB ledger unreachable"
            h_sync = client.get("/health").json()
            r_sync = client.get("/ready")
            assert h_sync["status"] == "degraded"
            assert h_sync["state_freshness_status"] == "sync_error"
            assert r_sync.status_code == 503
            svc._last_state_sync_error = None
            assert client.get("/ready").status_code == 200
    finally:
        svc.close()


def test_health_and_ready_enforce_bounded_timeout_on_hung_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hung DB ping must time out cleanly well below Render's 5s limit."""
    monkeypatch.setenv("PETROTWIN_HEALTH_CHECK_TIMEOUT_SECONDS", "0.2")
    svc = _make_isolated_service(tmp_path)
    app = create_app(service=svc)
    release_event = threading.Event()
    try:
        def _hung_ping() -> bool:
            release_event.wait(timeout=3.0)
            return True

        with patch.object(svc.store, "ping", side_effect=_hung_ping), TestClient(app) as client:
            t0 = time.perf_counter()
            h_resp = client.get("/health")
            h_elapsed = time.perf_counter() - t0
            assert h_resp.status_code == 200
            h_body = h_resp.json()
            assert h_body["status"] == "degraded"
            assert h_body["dependencies"]["database"] == "unavailable"
            assert h_elapsed < 1.5, f"/health hung too long: {h_elapsed:.2f}s"

            t1 = time.perf_counter()
            r_resp = client.get("/ready")
            r_elapsed = time.perf_counter() - t1
            assert r_resp.status_code == 503
            assert r_resp.json()["ready"] is False
            assert r_elapsed < 1.5, f"/ready hung too long: {r_elapsed:.2f}s"
    finally:
        release_event.set()
        svc.close()


def test_health_does_not_block_on_concurrent_slow_ledger_write(tmp_path: Path) -> None:
    """Slow TiDB ledger persistence in state_manager._save_checkpoint must not block /health."""
    svc = _make_isolated_service(tmp_path)
    app = create_app(service=svc)
    write_started = threading.Event()
    allow_finish = threading.Event()
    try:
        d_mgr = svc.package.primary.state_managers["diesel_0001s_v"]

        def _slow_save(**_kwargs) -> None:
            write_started.set()
            allow_finish.wait(timeout=3.0)

        d_mgr._ledger_store = MagicMock()
        d_mgr._ledger_store.save_state_ledger_events.side_effect = _slow_save

        worker = threading.Thread(target=d_mgr._save_checkpoint, daemon=True)
        worker.start()
        assert write_started.wait(timeout=2.0), "Background ledger write did not start"

        with TestClient(app) as client:
            t0 = time.perf_counter()
            h_resp = client.get("/health")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert h_resp.status_code == 200
            assert h_resp.json()["status"] == "ok"
            assert elapsed_ms < 500.0, f"/health blocked on slow ledger write: {elapsed_ms:.1f} ms"
    finally:
        allow_finish.set()
        svc.close()
