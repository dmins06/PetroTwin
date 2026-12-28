"""Unified Gold Dataset Builder, Versioned Registry, and Atomic Pointer / Rollback."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from petrotwin.taxes.normalizer import load_raw_tax_policies, load_sources_catalog, normalize_policies
from petrotwin.taxes.temporal import TaxPolicyRepository
from petrotwin.unified.alignment import AVAILABILITY_ASSUMPTIONS, build_aligned_feature_rows
from petrotwin.unified.quality_gate import evaluate_bronze_quality_gate, evaluate_gold_dataset_quality_gate

FEATURE_SCHEMA_VERSION = "petrotwin-unified-v2.0"

GOLD_COLUMNS: list[str] = [
    "fuel_type",
    "target_date",
    "effective_date",
    "forecast_cutoff",
    "target_fuel_price",
    "historical_fuel_price",
    "fuel_price_change_1",
    "fuel_price_lag_2",
    "fuel_price_rolling_mean_4",
    "days_since_last_cycle",
    "brent_price",
    "wti_price",
    "brent_wti_spread",
    "usd_vnd",
    "brent_lag_1",
    "brent_change_1",
    "brent_pct_change_safe",
    "brent_rolling_mean_7",
    "brent_volatility_7d",
    "wti_lag_1",
    "wti_change_1",
    "wti_pct_change_safe",
    "wti_rolling_mean_7",
    "wti_volatility_7d",
    "usd_vnd_lag_1",
    "usd_vnd_change_1",
    "usd_vnd_rolling_mean_7",
    "vat_rate",
    "vat_status",
    "environmental_tax_amount",
    "ept_status",
    "special_consumption_tax_rate",
    "sct_status",
    "import_duty_mfn_rate",
    "import_duty_weighted_rate",
    "tax_verification_status",
    "feature_availability_status",
    "brent_observation_date",
    "brent_available_at",
    "brent_age_days",
    "wti_observation_date",
    "wti_available_at",
    "wti_age_days",
    "fx_observation_date",
    "fx_available_at",
    "fx_age_days",
    "dataset_version",
]

INFERENCE_COLUMNS: list[str] = [c for c in GOLD_COLUMNS if c != "target_fuel_price"]


class UnifiedDatasetError(RuntimeError):
    """Raised when the unified dataset fails the Data Quality Gate and cannot be published."""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_csv(path: Path, rows: Sequence[dict[str, Any]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in columns})


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}_", suffix=".json")
    tmp_path = Path(tmp_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False, sort_keys=True)
            fh.write("\n")
        tmp_path.replace(path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _git_commit(repo_root: Path) -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=repo_root, text=True).strip()
    except Exception:
        return "unknown"


def rollback_unified_pointer(unified_dir: Path, target_dataset_id: str) -> dict[str, Any]:
    """Atomically roll back ``unified/current.json`` to an existing verified dataset version."""
    run_dir = unified_dir / "runs" / target_dataset_id
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.is_file():
        raise UnifiedDatasetError(f"Cannot rollback: dataset {target_dataset_id!r} manifest not found")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pointer = {
        "dataset_id": target_dataset_id,
        "dataset_version": manifest["dataset_version"],
        "path": f"runs/{target_dataset_id}",
        "feature_schema_version": manifest["feature_schema_version"],
        "updated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rolled_back": True,
    }
    _atomic_write_json(unified_dir / "current.json", pointer)
    return pointer


def build_unified_dataset(
    *,
    raw_dir: Path,
    unified_dir: Path,
    repo_root: Path | None = None,
    reference_date: date | None = None,
    staging_only: bool = False,
) -> dict[str, Any]:
    """Build versioned Gold training/validation/test/inference datasets behind the Quality Gate."""
    root = repo_root or Path(__file__).resolve().parents[3]
    today = reference_date or date.today()

    # 1. Bronze Quality Gate
    bronze_gate = evaluate_bronze_quality_gate(raw_dir, reference_date=today)
    if not bronze_gate["can_publish"]:
        raise UnifiedDatasetError(f"Bronze Data Quality Gate FAILED: {bronze_gate['checks']}")

    # 2. Compute deterministic source checksums & dataset_id
    source_files = [
        raw_dir / "brent_crude_prices.csv",
        raw_dir / "wti_crude_prices.csv",
        raw_dir / "usd_vnd_rates.csv",
        raw_dir / "data_price_petro.csv",
        raw_dir / "comeco_fuel_prices.csv",
        raw_dir / "taxes" / "sources.csv",
        raw_dir / "taxes" / "vat_rates.csv",
        raw_dir / "taxes" / "environmental_tax_rates.csv",
        raw_dir / "taxes" / "special_consumption_tax_rates.csv",
        raw_dir / "taxes" / "import_duty_rates.csv",
    ]
    checksums = {
        str(p.relative_to(raw_dir)): _sha256_file(p)
        for p in source_files
        if p.is_file()
    }
    seed = json.dumps({"schema": FEATURE_SCHEMA_VERSION, "checksums": checksums}, sort_keys=True, separators=(",", ":"))
    dataset_id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:20]
    dataset_version = f"v2-{dataset_id[:8]}"

    # 3. Load normalized tax repository & build point-in-time aligned rows
    tax_dir = raw_dir / "taxes"
    tax_sources = load_sources_catalog(tax_dir)
    known_docs = {s["document_number"] for s in tax_sources if s.get("document_number")}
    tax_policies = normalize_policies(load_raw_tax_policies(tax_dir), known_source_docs=known_docs)
    tax_repo = TaxPolicyRepository(tax_policies)

    all_rows = build_aligned_feature_rows(
        raw_dir=raw_dir,
        tax_repo=tax_repo,
        dataset_version=dataset_version,
    )

    # 4. Chronological split: Train (< 2025-07-01), Validation (2025-07-01..2025-12-31), Test (>= 2026-01-01)
    train_rows = [r for r in all_rows if r["effective_date"] < "2025-07-01"]
    val_rows = [r for r in all_rows if "2025-07-01" <= r["effective_date"] <= "2025-12-31"]
    test_rows = [r for r in all_rows if r["effective_date"] >= "2026-01-01"]

    # Inference dataset: latest row per fuel_type with target_fuel_price REMOVED
    latest_by_fuel: dict[str, dict[str, Any]] = {}
    for r in all_rows:
        latest_by_fuel[r["fuel_type"]] = {c: r[c] for c in INFERENCE_COLUMNS}
    inference_rows = [latest_by_fuel[k] for k in sorted(latest_by_fuel)]

    # 5. Gold Quality Gate
    gold_gate = evaluate_gold_dataset_quality_gate(all_rows, inference_rows)
    if not gold_gate["can_publish"]:
        raise UnifiedDatasetError(f"Gold Data Quality Gate FAILED: {gold_gate['checks']}")

    # 6. Write versioned immutable run directory atomically
    runs_dir = unified_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_dir = runs_dir / dataset_id
    staging_dir = Path(tempfile.mkdtemp(prefix=f".{dataset_id}.", dir=runs_dir))

    try:
        _write_csv(staging_dir / "unified_all_features.csv", all_rows, GOLD_COLUMNS)
        _write_csv(staging_dir / "unified_training_dataset.csv", train_rows, GOLD_COLUMNS)
        _write_csv(staging_dir / "unified_validation_dataset.csv", val_rows, GOLD_COLUMNS)
        _write_csv(staging_dir / "unified_test_dataset.csv", test_rows, GOLD_COLUMNS)
        _write_csv(staging_dir / "unified_inference_dataset.csv", inference_rows, INFERENCE_COLUMNS)

        dates = [r["effective_date"] for r in all_rows]
        overall_quality = "WARNING" if ("WARNING" in {bronze_gate["overall_status"], gold_gate["overall_status"]}) else "PASS"
        manifest = {
            "dataset_id": dataset_id,
            "dataset_version": dataset_version,
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "date_range": {"start": min(dates), "end": max(dates)},
            "row_count": {
                "all": len(all_rows),
                "train": len(train_rows),
                "validation": len(val_rows),
                "test": len(test_rows),
                "inference": len(inference_rows),
            },
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "source_versions": {"count": len(checksums), "files": sorted(checksums.keys())},
            "source_checksums": checksums,
            "data_quality_status": overall_quality,
            "git_commit": _git_commit(root),
            "availability_assumptions": AVAILABILITY_ASSUMPTIONS,
        }
        quality_report = {
            "dataset_id": dataset_id,
            "overall_status": overall_quality,
            "bronze_gate": bronze_gate,
            "gold_gate": gold_gate,
        }
        (staging_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        (staging_dir / "quality_report.json").write_text(json.dumps(quality_report, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")

        if run_dir.exists():
            # Idempotent: existing identical dataset_id is preserved without overwriting served artifacts
            shutil.rmtree(staging_dir)
        else:
            os.replace(staging_dir, run_dir)
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    pointer_updated = False
    if not staging_only:
        _atomic_write_json(unified_dir / "current.json", {
            "dataset_id": dataset_id,
            "dataset_version": dataset_version,
            "path": f"runs/{dataset_id}",
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "updated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "rolled_back": False,
        })
        pointer_updated = True

    return {
        "dataset_id": dataset_id,
        "dataset_version": dataset_version,
        "run_dir": str(run_dir),
        "pointer_updated": pointer_updated,
        "manifest": manifest,
        "quality_report": quality_report,
    }
