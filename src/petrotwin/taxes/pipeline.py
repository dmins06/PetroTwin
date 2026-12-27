"""Idempotent ETL pipeline and optional TiDB loader for PetroTwin V2 tax datasets."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from petrotwin.data.pipeline import PRODUCT_IDS, _parse_effective_at
from petrotwin.taxes.collector import fetch_document_metadata
from petrotwin.taxes.normalizer import (
    atomic_write_csv,
    load_raw_tax_policies,
    load_sources_catalog,
    normalize_policies,
)
from petrotwin.taxes.schema import (
    DAILY_TAX_COLUMNS,
    FUEL_CYCLE_TAX_COLUMNS,
    HISTORICAL_START_DATE,
    POLICY_COLUMNS,
)
from petrotwin.taxes.temporal import (
    TaxPolicyRepository,
    build_daily_tax_rates,
    build_fuel_cycle_tax_rates,
    compute_coverage_report,
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def collect_fuel_events_from_raw(raw_dir: Path) -> list[tuple[str, str]]:
    """Read-only scan of PetroTwin raw fuel CSVs to extract canonical (product_id, effective_at_local) events."""
    events: set[tuple[str, str]] = set()
    for fname in ("data_price_petro.csv", "comeco_fuel_prices.csv"):
        path = raw_dir / fname
        if not path.is_file():
            continue
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            for row_num, row in enumerate(csv.DictReader(fh), start=2):
                pname = (row.get("product_name") or "").strip()
                pid = PRODUCT_IDS.get(pname)
                eff_date = (row.get("effective_date") or "").strip()
                eff_time = (row.get("effective_time") or "").strip()
                if not pid or not eff_date or not eff_time:
                    continue
                eff_at_local, _ = _parse_effective_at(eff_date, eff_time, fname, row_num)
                events.add((pid, eff_at_local))
    return sorted(events, key=lambda x: (x[1], x[0]))


def run_tax_pipeline(
    *,
    raw_tax_dir: Path | None = None,
    raw_fuel_dir: Path | None = None,
    processed_tax_dir: Path | None = None,
    start_date: date = HISTORICAL_START_DATE,
    end_date: date | None = None,
    check_sources: bool = False,
) -> dict[str, Any]:
    """Execute the complete idempotent tax ETL pipeline (Validate -> Normalize -> Temporal Join)."""
    root = _repo_root()
    r_tax = raw_tax_dir or (root / "data" / "raw" / "taxes")
    r_fuel = raw_fuel_dir or (root / "data" / "raw")
    p_tax = processed_tax_dir or (root / "data" / "processed" / "taxes")
    effective_end = end_date or date.today()

    sources = load_sources_catalog(r_tax)
    known_docs = {s["document_number"] for s in sources if s.get("document_number")}

    source_checks: list[dict[str, Any]] = []
    if check_sources:
        for src in sources:
            url = src.get("source_url", "")
            if url.startswith("https://vanban.chinhphu.vn/"):
                try:
                    meta = fetch_document_metadata(url)
                    source_checks.append({"document_number": src["document_number"], "status": "ok", "fetched_doc": meta.get("document_number")})
                except Exception as exc:
                    source_checks.append({"document_number": src["document_number"], "status": "error", "error": str(exc)})

    raw_policies = load_raw_tax_policies(r_tax)
    normalized = normalize_policies(raw_policies, known_source_docs=known_docs)

    repo = TaxPolicyRepository(normalized)
    daily_rows = build_daily_tax_rates(repo, start_date=start_date, end_date=effective_end)
    fuel_events = collect_fuel_events_from_raw(r_fuel)
    cycle_rows = build_fuel_cycle_tax_rates(repo, fuel_events, as_of_date=effective_end)

    atomic_write_csv(p_tax / "tax_policy_history.csv", normalized, POLICY_COLUMNS)
    atomic_write_csv(p_tax / "daily_tax_rates.csv", daily_rows, DAILY_TAX_COLUMNS)
    atomic_write_csv(p_tax / "fuel_cycle_tax_rates.csv", cycle_rows, FUEL_CYCLE_TAX_COLUMNS)

    report = compute_coverage_report(
        sources=sources,
        policies=normalized,
        daily_rows=daily_rows,
        cycle_rows=cycle_rows,
        start_date=start_date,
        end_date=effective_end,
    )
    report["generated_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if source_checks:
        report["source_live_checks"] = source_checks

    (p_tax / "coverage_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return report


def load_taxes_to_tidb(processed_tax_dir: Path, raw_tax_dir: Path) -> dict[str, int]:
    """Idempotently upsert tax_policy_source, tax_policy_history, and fuel_cycle_tax_rate into TiDB.

    Only executes when explicitly invoked with ``--load-tidb`` and PETROTWIN_DB_* credentials.
    """
    import pymysql
    from petrotwin.data.mysql_loader import _mysql_connection_config

    config = _mysql_connection_config(pymysql)
    if not config["password"]:
        raise RuntimeError("PETROTWIN_DB_PASSWORD must be set before --load-tidb")

    sources = load_sources_catalog(raw_tax_dir)
    with (processed_tax_dir / "tax_policy_history.csv").open("r", encoding="utf-8", newline="") as fh:
        policies = list(csv.DictReader(fh))
    with (processed_tax_dir / "fuel_cycle_tax_rates.csv").open("r", encoding="utf-8", newline="") as fh:
        cycles = list(csv.DictReader(fh))

    conn = pymysql.connect(**config)
    try:
        with conn.cursor() as cur:
            conn.begin()
            cur.executemany(
                """INSERT INTO tax_policy_source
                   (document_number, title, issuing_authority, tax_types_covered,
                    issued_date, published_date, effective_from, effective_to,
                    source_url, attachment_url, verification_status, retrieved_at_utc, notes)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON DUPLICATE KEY UPDATE
                     title=VALUES(title), attachment_url=VALUES(attachment_url),
                     verification_status=VALUES(verification_status), notes=VALUES(notes)""",
                [
                    (
                        s["document_number"], s["title"], s["issuing_authority"], s["tax_types_covered"],
                        s["issued_date"] or None, s["published_date"] or None,
                        s["effective_from"] or None, s["effective_to"] or None,
                        s["source_url"], s["attachment_url"] or None,
                        s["verification_status"], s["retrieved_at"].replace("T", " ").replace("Z", ""),
                        s["notes"] or None,
                    )
                    for s in sources
                ],
            )
            cur.executemany(
                """INSERT INTO tax_policy_history
                   (policy_id, fuel_type, tax_type, tax_rate, tax_amount, tax_unit, tax_status,
                    hs_code, import_tax_regime, country_of_origin, issued_date, published_date,
                    effective_from, effective_to, document_number, source_url, source_section,
                    retrieved_at_utc, verification_status, notes)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON DUPLICATE KEY UPDATE
                     tax_rate=VALUES(tax_rate), tax_amount=VALUES(tax_amount),
                     tax_status=VALUES(tax_status), effective_to=VALUES(effective_to),
                     verification_status=VALUES(verification_status), notes=VALUES(notes)""",
                [
                    (
                        p["policy_id"], p["fuel_type"], p["tax_type"],
                        p["tax_rate"] or None, p["tax_amount"] or None, p["tax_unit"], p["tax_status"],
                        p["hs_code"] or None, p["import_tax_regime"], p["country_of_origin"] or None,
                        p["issued_date"] or None, p["published_date"] or None,
                        p["effective_from"], p["effective_to"] or None,
                        p["document_number"] or None, p["source_url"] or None, p["source_section"] or None,
                        p["retrieved_at"].replace("T", " ").replace("Z", ""),
                        p["verification_status"], p["notes"] or None,
                    )
                    for p in policies
                ],
            )
            cur.executemany(
                """INSERT INTO fuel_cycle_tax_rate
                   (effective_at_local, effective_date, fuel_type, tax_type, import_tax_regime,
                    tax_rate, tax_amount, tax_unit, tax_status, policy_id, document_number,
                    source_url, verification_status, is_verified)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON DUPLICATE KEY UPDATE
                     tax_rate=VALUES(tax_rate), tax_amount=VALUES(tax_amount),
                     tax_status=VALUES(tax_status), policy_id=VALUES(policy_id),
                     verification_status=VALUES(verification_status), is_verified=VALUES(is_verified)""",
                [
                    (
                        c["effective_at_local"][:19].replace("T", " "),
                        c["effective_date"], c["fuel_type"], c["tax_type"], c["import_tax_regime"],
                        c["tax_rate"] or None, c["tax_amount"] or None, c["tax_unit"] or None,
                        c["tax_status"], c["policy_id"] or None, c["document_number"] or None,
                        c["source_url"] or None, c["verification_status"],
                        1 if c["is_verified"] == "true" else 0,
                    )
                    for c in cycles
                ],
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"sources": len(sources), "policies": len(policies), "fuel_cycles": len(cycles)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PetroTwin V2 Historical Tax ETL Pipeline")
    parser.add_argument("--raw-tax-dir", type=Path, default=None)
    parser.add_argument("--raw-fuel-dir", type=Path, default=None)
    parser.add_argument("--processed-tax-dir", type=Path, default=None)
    parser.add_argument("--start-date", type=date.fromisoformat, default=HISTORICAL_START_DATE)
    parser.add_argument("--end-date", type=date.fromisoformat, default=None)
    parser.add_argument("--check-sources", action="store_true", help="Live-check vanban.chinhphu.vn URLs")
    parser.add_argument("--load-tidb", action="store_true", help="Upsert tax datasets into TiDB (requires credentials)")
    args = parser.parse_args(argv)

    report = run_tax_pipeline(
        raw_tax_dir=args.raw_tax_dir,
        raw_fuel_dir=args.raw_fuel_dir,
        processed_tax_dir=args.processed_tax_dir,
        start_date=args.start_date,
        end_date=args.end_date,
        check_sources=args.check_sources,
    )
    if args.load_tidb:
        root = _repo_root()
        p_tax = args.processed_tax_dir or (root / "data" / "processed" / "taxes")
        r_tax = args.raw_tax_dir or (root / "data" / "raw" / "taxes")
        report["tidb_load"] = load_taxes_to_tidb(p_tax, r_tax)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
