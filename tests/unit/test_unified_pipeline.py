"""Comprehensive 10-scenario unit & integration test suite for PetroTwin V2 Unified Pipeline."""

from __future__ import annotations

import csv
import json
import math
import shutil
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from petrotwin.unified import (
    CollectorRegistry,
    INFERENCE_COLUMNS,
    SourceSpec,
    UnifiedDatasetError,
    build_unified_dataset,
    evaluate_bronze_quality_gate,
    publish_unified_to_tidb,
    rollback_unified_pointer,
    run_ingestion,
)
from petrotwin.unified.cli import execute_cli

REPO_ROOT = Path(__file__).resolve().parents[2]


# Scenario 1: One collector fails -> other sources succeed cleanly, required failure blocks overall_status
def test_scenario_1_partial_collector_failure_isolation(tmp_path: Path) -> None:
    reg = CollectorRegistry()
    reg.register(SourceSpec("brent", "market", True, "b.csv", True, max_retries=1, base_backoff_seconds=0.0,
                            runner=lambda **kw: {"new_records": 3}))
    reg.register(SourceSpec("wti", "market", True, "w.csv", True, max_retries=1, base_backoff_seconds=0.0,
                            runner=lambda **kw: (_ for _ in ()).throw(RuntimeError("upstream timeout"))))
    ckpt = tmp_path / "ckpt.json"
    res = run_ingestion(reg, checkpoint_path=ckpt, sleep_fn=lambda _: None)
    assert res["overall_status"] == "failed"
    assert res["failed_required_sources"] == ["wti"]
    by_id = {o["source_id"]: o for o in res["outcomes"]}
    assert by_id["brent"]["status"] == "ok" and by_id["brent"]["new_records"] == 3
    assert by_id["wti"]["status"] == "failed" and by_id["wti"]["attempts"] == 2


# Scenario 2 & 4 & 5 & 6: Delayed market data, tax transitions, unverified weighted duty, safe negative WTI returns
def test_scenarios_2_4_5_6_end_to_end_gold_build_and_point_in_time_integrity(tmp_path: Path) -> None:
    unified_dir = tmp_path / "unified"
    built = build_unified_dataset(
        raw_dir=REPO_ROOT / "data" / "raw",
        unified_dir=unified_dir,
        repo_root=REPO_ROOT,
        reference_date=date(2026, 12, 27),
    )
    assert built["pointer_updated"] is True
    assert built["manifest"]["data_quality_status"] == "WARNING"  # unverified weighted_average_actual

    run_dir = Path(built["run_dir"])
    with (run_dir / "unified_all_features.csv").open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) > 1000

    # Strict available_at <= forecast_cutoff & finite safe returns (including April 2020 negative WTI)
    for r in rows:
        cutoff = r["forecast_cutoff"]
        for av_col in ("brent_available_at", "wti_available_at", "fx_available_at"):
            if r[av_col]:
                assert r[av_col] <= cutoff
        for num_col in ("brent_pct_change_safe", "wti_pct_change_safe", "brent_volatility_7d", "wti_volatility_7d"):
            if r[num_col] != "":
                assert math.isfinite(float(r[num_col]))
        # Weighted average import duty must remain blank/unverified (never replaced with MFN)
        assert r["import_duty_weighted_rate"] == ""

    # Scenario 4: Check 2026-12-24 event has 43/2026/NQ-CP VAT no_declaration & 45/2026/NQ-CP SCT 0%
    dec24 = [r for r in rows if r["effective_date"] == "2026-12-24" and r["fuel_type"] == "gasoline_e10_ron95_iii"]
    assert len(dec24) == 1
    assert dec24[0]["vat_status"] == "no_declaration_payment_required"
    assert dec24[0]["vat_rate"] == ""
    assert float(dec24[0]["special_consumption_tax_rate"]) == 0.0
    assert dec24[0]["tax_verification_status"] == "verified_statutory_only"

    # Inference dataset MUST exclude target_fuel_price
    with (run_dir / "unified_inference_dataset.csv").open("r", encoding="utf-8", newline="") as fh:
        inf_reader = csv.DictReader(fh)
        assert inf_reader.fieldnames == INFERENCE_COLUMNS
        assert "target_fuel_price" not in (inf_reader.fieldnames or [])


# Scenario 3 & 10: Duplicate source data fails Bronze Quality Gate & blocks publication
def test_scenarios_3_and_10_duplicate_data_fails_quality_gate_and_blocks_publish(tmp_path: Path) -> None:
    raw_copy = tmp_path / "raw"
    shutil.copytree(REPO_ROOT / "data" / "raw", raw_copy)
    # Inject duplicate date row into WTI CSV
    wti_csv = raw_copy / "wti_crude_prices.csv"
    lines = wti_csv.read_text(encoding="utf-8").splitlines()
    wti_csv.write_text("\n".join(lines + [lines[-1]]) + "\n", encoding="utf-8")

    gate = evaluate_bronze_quality_gate(raw_copy, reference_date=date(2026, 12, 27))
    assert gate["overall_status"] == "FAIL"
    assert gate["can_publish"] is False

    with pytest.raises(UnifiedDatasetError, match="Bronze Data Quality Gate FAILED"):
        build_unified_dataset(raw_dir=raw_copy, unified_dir=tmp_path / "unified", reference_date=date(2026, 12, 27))


# Scenario 7: TiDB disconnect mid-load triggers full transaction rollback
def test_scenario_7_tidb_disconnect_rolls_back_atomically(tmp_path: Path, monkeypatch) -> None:
    built = build_unified_dataset(
        raw_dir=REPO_ROOT / "data" / "raw",
        unified_dir=tmp_path / "unified",
        repo_root=REPO_ROOT,
        reference_date=date(2026, 12, 27),
    )
    import pymysql

    fake_cur = MagicMock()
    fake_cur.executemany.side_effect = RuntimeError("Lost connection to TiDB server during query")
    fake_conn = MagicMock()
    fake_conn.cursor.return_value.__enter__.return_value = fake_cur
    monkeypatch.setenv("PETROTWIN_DB_PASSWORD", "test_only_not_real")
    monkeypatch.setenv("PETROTWIN_DB_SSL", "false")
    monkeypatch.setattr(pymysql, "connect", lambda **kwargs: fake_conn)

    with pytest.raises(RuntimeError, match="Lost connection to TiDB"):
        publish_unified_to_tidb(Path(built["run_dir"]))
    assert fake_conn.rollback.call_count == 1
    assert fake_conn.commit.call_count == 0


# Scenario 8: Interrupted pipeline resumes cleanly from checkpoint
def test_scenario_8_checkpoint_resume_skips_completed_sources(tmp_path: Path) -> None:
    calls: list[str] = []
    ckpt = tmp_path / "ckpt.json"

    reg1 = CollectorRegistry()
    reg1.register(SourceSpec("s1", "market", True, "1.csv", True, max_retries=0, runner=lambda **kw: (calls.append("s1"), {"new_records": 1})[1]))
    reg1.register(SourceSpec("s2", "market", True, "2.csv", True, max_retries=0, runner=lambda **kw: (_ for _ in ()).throw(RuntimeError("crash"))))
    res1 = run_ingestion(reg1, checkpoint_path=ckpt)
    assert res1["overall_status"] == "failed"

    # Second run with resume=True fixes s2 and MUST skip already-completed s1
    reg2 = CollectorRegistry()
    reg2.register(SourceSpec("s1", "market", True, "1.csv", True, max_retries=0, runner=lambda **kw: (calls.append("s1_again"), {"new_records": 1})[1]))
    reg2.register(SourceSpec("s2", "market", True, "2.csv", True, max_retries=0, runner=lambda **kw: (calls.append("s2"), {"new_records": 2})[1]))
    res2 = run_ingestion(reg2, checkpoint_path=ckpt, resume=True)
    assert res2["overall_status"] == "ok"
    assert "s1_again" not in calls
    assert "s2" in calls


# Scenario 9 & Rollback: Idempotent re-run + atomic pointer rollback + Migration 010 check
def test_scenario_9_idempotency_rollback_and_cli_validate(tmp_path: Path) -> None:
    unified_dir = tmp_path / "unified"
    b1 = build_unified_dataset(raw_dir=REPO_ROOT / "data" / "raw", unified_dir=unified_dir, repo_root=REPO_ROOT, reference_date=date(2026, 12, 27))
    b2 = build_unified_dataset(raw_dir=REPO_ROOT / "data" / "raw", unified_dir=unified_dir, repo_root=REPO_ROOT, reference_date=date(2026, 12, 27))
    assert b1["dataset_id"] == b2["dataset_id"]

    ptr = rollback_unified_pointer(unified_dir, b1["dataset_id"])
    assert ptr["rolled_back"] is True and ptr["dataset_id"] == b1["dataset_id"]

    code, out = execute_cli(["validate", "--raw-dir", str(REPO_ROOT / "data" / "raw"), "--unified-dir", str(unified_dir)])
    assert code == 0 and out["status"] == "ok"

    mig = (REPO_ROOT / "database" / "mysql" / "010_unified_dataset_registry.sql").read_text(encoding="utf-8")
    for tbl in ("unified_dataset_run", "unified_dataset_pointer", "unified_gold_feature_staging", "unified_gold_feature"):
        assert f"CREATE TABLE IF NOT EXISTS {tbl}" in mig
