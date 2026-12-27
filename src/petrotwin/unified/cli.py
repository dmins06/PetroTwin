"""Unified CLI Orchestrator for PetroTwin V2 (backfill, update, validate, build-dataset, run, status)."""

from __future__ import annotations

import argparse
import json
import sys
import time
import tracemalloc
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from petrotwin.collectors.locks import file_lock
from petrotwin.unified.dataset_builder import build_unified_dataset
from petrotwin.unified.loader import publish_unified_to_tidb
from petrotwin.unified.quality_gate import evaluate_bronze_quality_gate
from petrotwin.unified.registry import build_default_registry, load_checkpoint, run_ingestion


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def execute_cli(argv: Sequence[str] | None = None) -> tuple[int, dict[str, Any]]:
    parser = argparse.ArgumentParser(prog="petrotwin pipeline", description="PetroTwin V2 Unified Data Pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd in ("backfill", "update", "validate", "build-dataset", "run", "status"):
        p = sub.add_parser(cmd)
        p.add_argument("--raw-dir", type=Path, default=None)
        p.add_argument("--unified-dir", type=Path, default=None)
        p.add_argument("--start", type=date.fromisoformat, default=date(2018, 8, 21))
        p.add_argument("--end", type=date.fromisoformat, default=None)
        p.add_argument("--sources", nargs="*", default=None)
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--resume", action="store_true")
        p.add_argument("--staging-only", action="store_true")
        p.add_argument("--load-tidb", action="store_true")

    args = parser.parse_args(argv)
    root = _repo_root()
    raw_dir = args.raw_dir or (root / "data" / "raw")
    unified_dir = args.unified_dir or (root / "data" / "processed" / "unified")
    ckpt_path = root / "data" / "interim" / "unified_checkpoint.json"
    report_path = root / "data" / "interim" / "unified_run_report.json"

    if args.command == "status":
        ptr_path = unified_dir / "current.json"
        ptr = json.loads(ptr_path.read_text(encoding="utf-8")) if ptr_path.is_file() else None
        ckpt = load_checkpoint(ckpt_path)
        last_rep = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else None
        out = {"command": "status", "current_pointer": ptr, "checkpoint": ckpt, "last_run_report": last_rep}
        return 0, out

    run_id = f"unified-{uuid.uuid4().hex[:12]}"
    started_at = _utcnow_iso()
    t0 = time.perf_counter()
    tracemalloc.start()

    with file_lock("unified_pipeline", non_blocking=True) as acquired:
        if not acquired:
            tracemalloc.stop()
            return 0, {"run_id": run_id, "status": "skipped_lock_busy"}

        result: dict[str, Any] = {
            "run_id": run_id,
            "command": args.command,
            "started_at_utc": started_at,
            "dry_run": args.dry_run,
            "staging_only": args.staging_only,
            "status": "ok",
        }
        exit_code = 0

        try:
            reg = build_default_registry()
            if args.command in {"backfill", "update", "run"}:
                ing = run_ingestion(
                    reg,
                    mode="backfill" if args.command == "backfill" else "update",
                    selected_sources=args.sources,
                    start_date=args.start,
                    end_date=args.end,
                    dry_run=args.dry_run,
                    checkpoint_path=ckpt_path,
                    resume=args.resume,
                )
                result["ingestion"] = ing
                if ing["overall_status"] != "ok":
                    result["status"] = "failed"
                    exit_code = 1

            if args.command == "validate":
                gate = evaluate_bronze_quality_gate(raw_dir)
                result["quality_gate"] = gate
                if not gate["can_publish"]:
                    result["status"] = "failed"
                    exit_code = 1

            if args.command in {"build-dataset", "run"} and exit_code == 0:
                if args.dry_run:
                    result["dataset_build"] = {"status": "skipped_dry_run"}
                else:
                    built = build_unified_dataset(
                        raw_dir=raw_dir,
                        unified_dir=unified_dir,
                        repo_root=root,
                        staging_only=args.staging_only,
                    )
                    result["dataset_build"] = {
                        "dataset_id": built["dataset_id"],
                        "dataset_version": built["dataset_version"],
                        "pointer_updated": built["pointer_updated"],
                        "row_count": built["manifest"]["row_count"],
                        "data_quality_status": built["manifest"]["data_quality_status"],
                    }
                    if args.load_tidb:
                        result["tidb_sync"] = publish_unified_to_tidb(Path(built["run_dir"]))
        except Exception as exc:
            result["status"] = "failed"
            result["error"] = f"{type(exc).__name__}: {exc}"
            exit_code = 1
        finally:
            _, peak_bytes = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            result["finished_at_utc"] = _utcnow_iso()
            result["runtime_seconds"] = round(time.perf_counter() - t0, 4)
            result["peak_memory_mb"] = round(peak_bytes / (1024 * 1024), 2)
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        return exit_code, result


def main(argv: Sequence[str] | None = None) -> int:
    code, payload = execute_cli(argv)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
