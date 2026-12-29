"""Unified TiDB Staging Loader with Atomic Publication and Rollback."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any


class UnifiedLoadError(RuntimeError):
    """Raised when unified TiDB staging/publication fails and rolls back."""


def publish_unified_to_tidb(run_dir: Path, *, batch_size: int = 500) -> dict[str, Any]:
    """Load versioned Gold features into TiDB staging, reconcile, and atomically promote pointer.

    Rolls back the entire transaction on any disconnect, constraint error, or reconciliation mismatch,
    preserving the previous Last Known Good serving pointer.
    """
    import pymysql
    from petrotwin.data.mysql_loader import _mysql_connection_config

    manifest_path = run_dir / "manifest.json"
    quality_path = run_dir / "quality_report.json"
    features_path = run_dir / "unified_all_features.csv"
    if not (manifest_path.is_file() and quality_path.is_file() and features_path.is_file()):
        raise UnifiedLoadError(f"Incomplete unified dataset bundle in {run_dir}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    quality = json.loads(quality_path.read_text(encoding="utf-8"))
    if quality.get("overall_status") not in {"PASS", "WARNING"}:
        raise UnifiedLoadError(f"Refusing to publish dataset with quality status={quality.get('overall_status')!r}")

    with features_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    config = _mysql_connection_config(pymysql)
    if not config["password"]:
        raise UnifiedLoadError("PETROTWIN_DB_PASSWORD must be set before --load-tidb")

    dataset_id = manifest["dataset_id"]
    conn = pymysql.connect(**config)
    try:
        with conn.cursor() as cur:
            conn.begin()
            # 1. Record dataset run metadata
            cur.execute(
                """INSERT INTO unified_dataset_run
                   (dataset_id, dataset_version, feature_schema_version, data_quality_status,
                    row_count, git_commit, manifest_json, created_at_utc)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,UTC_TIMESTAMP(6))
                   ON DUPLICATE KEY UPDATE
                     data_quality_status=VALUES(data_quality_status),
                     manifest_json=VALUES(manifest_json)""",
                (
                    dataset_id, manifest["dataset_version"], manifest["feature_schema_version"],
                    manifest["data_quality_status"], len(rows), manifest["git_commit"],
                    json.dumps(manifest, ensure_ascii=False),
                ),
            )

            # 2. Clear and batch-load staging table for this dataset_id
            cur.execute("DELETE FROM unified_gold_feature_staging WHERE dataset_id=%s", (dataset_id,))
            insert_sql = """INSERT INTO unified_gold_feature_staging
                (dataset_id, fuel_type, target_date, effective_date, forecast_cutoff,
                 target_fuel_price, historical_fuel_price, brent_price, wti_price,
                 brent_wti_spread, usd_vnd, vat_rate, vat_status, environmental_tax_amount,
                 special_consumption_tax_rate, import_duty_mfn_rate, import_duty_weighted_rate,
                 tax_verification_status, feature_availability_status)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"""
            payload = [
                (
                    dataset_id, r["fuel_type"], r["target_date"], r["effective_date"], r["forecast_cutoff"],
                    r["target_fuel_price"] or None, r["historical_fuel_price"] or None,
                    r["brent_price"] or None, r["wti_price"] or None,
                    r["brent_wti_spread"] or None, r["usd_vnd"] or None,
                    r["vat_rate"] or None, r["vat_status"], r["environmental_tax_amount"] or None,
                    r["special_consumption_tax_rate"] or None, r["import_duty_mfn_rate"] or None,
                    r["import_duty_weighted_rate"] or None, r["tax_verification_status"],
                    r["feature_availability_status"],
                )
                for r in rows
            ]
            for i in range(0, len(payload), max(1, batch_size)):
                cur.executemany(insert_sql, payload[i:i + batch_size])

            # 3. Reconcile staging count before atomic promotion
            cur.execute("SELECT COUNT(*) AS n FROM unified_gold_feature_staging WHERE dataset_id=%s", (dataset_id,))
            staged_count = int(cur.fetchone()["n"])
            if staged_count != len(rows):
                raise UnifiedLoadError(f"Staging count mismatch: expected {len(rows)}, got {staged_count}")

            # 4. Atomic promote staging -> serving & advance pointer
            cur.execute("DELETE FROM unified_gold_feature WHERE dataset_id=%s", (dataset_id,))
            cur.execute(
                """INSERT INTO unified_gold_feature
                   SELECT * FROM unified_gold_feature_staging WHERE dataset_id=%s""",
                (dataset_id,),
            )
            cur.execute(
                """INSERT INTO unified_dataset_pointer (singleton_id, dataset_id, updated_at_utc)
                   VALUES (1, %s, UTC_TIMESTAMP(6))
                   ON DUPLICATE KEY UPDATE dataset_id=%s, updated_at_utc=UTC_TIMESTAMP(6)""",
                (dataset_id, dataset_id),
            )
        conn.commit()
        return {"dataset_id": dataset_id, "promoted_rows": len(rows), "status": "promoted"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
