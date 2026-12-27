"""Raw tax CSV loading, canonical normalization, and idempotent incremental merging."""

from __future__ import annotations

import csv
import os
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

from petrotwin.taxes.schema import POLICY_COLUMNS, RAW_TAX_FILES, SOURCE_COLUMNS
from petrotwin.taxes.validator import TaxValidationError, validate_policies


def _clean_numeric_text(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    dec = Decimal(text)
    if dec == dec.to_integral():
        return str(dec.to_integral())
    return format(dec.normalize(), "f")


def load_sources_catalog(raw_tax_dir: Path) -> list[dict[str, str]]:
    """Load official legal document catalog from ``data/raw/taxes/sources.csv``."""
    path = raw_tax_dir / "sources.csv"
    if not path.is_file():
        raise TaxValidationError(f"Missing required sources catalog: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != SOURCE_COLUMNS:
            raise TaxValidationError(
                f"{path.name}: header mismatch; expected {SOURCE_COLUMNS}, got {reader.fieldnames}"
            )
        return [{k: (row.get(k) or "").strip() for k in SOURCE_COLUMNS} for row in reader]


def load_raw_tax_policies(raw_tax_dir: Path) -> list[dict[str, str]]:
    """Load all four raw tax CSVs from ``raw_tax_dir`` without mutating them."""
    combined: list[dict[str, str]] = []
    for expected_tax_type, filename in RAW_TAX_FILES.items():
        path = raw_tax_dir / filename
        if not path.is_file():
            raise TaxValidationError(f"Missing required raw tax CSV: {path}")
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames != POLICY_COLUMNS:
                raise TaxValidationError(
                    f"{path.name}: header mismatch; expected {POLICY_COLUMNS}, got {reader.fieldnames}"
                )
            for row_num, row in enumerate(reader, start=2):
                cleaned = {col: (row.get(col) or "").strip() for col in POLICY_COLUMNS}
                if cleaned["tax_type"] != expected_tax_type:
                    raise TaxValidationError(
                        f"{path.name} row {row_num}: expected tax_type={expected_tax_type!r}, "
                        f"got {cleaned['tax_type']!r}"
                    )
                combined.append(cleaned)
    return combined


def normalize_policies(
    rows: Sequence[dict[str, Any]],
    *,
    known_source_docs: set[str] | None = None,
) -> list[dict[str, str]]:
    """Validate, normalize numbers/whitespace, and deterministically sort tax policies."""
    normalized: list[dict[str, str]] = []
    for row in rows:
        item = {col: str(row.get(col) or "").strip() for col in POLICY_COLUMNS}
        if not item["import_tax_regime"]:
            item["import_tax_regime"] = "N/A"
        if item["tax_rate"]:
            item["tax_rate"] = _clean_numeric_text(item["tax_rate"])
        if item["tax_amount"]:
            item["tax_amount"] = _clean_numeric_text(item["tax_amount"])
        normalized.append(item)

    validate_policies(normalized, known_source_docs=known_source_docs)

    normalized.sort(
        key=lambda r: (
            r["tax_type"],
            r["import_tax_regime"],
            r["fuel_type"],
            r["effective_from"],
            r["policy_id"],
        )
    )
    return normalized


def merge_incremental_policies(
    existing: Sequence[dict[str, str]],
    incoming: Sequence[dict[str, str]],
) -> list[dict[str, str]]:
    """Idempotently merge incoming policies into existing ones.

    Guarantees:
    - Never creates duplicate ``policy_id`` rows.
    - Never overwrites an already-verified policy with an unverified/partially_verified record.
    - Preserves historical policy versions.
    """
    by_id: dict[str, dict[str, str]] = {r["policy_id"]: dict(r) for r in existing}
    for inc in incoming:
        pid = str(inc["policy_id"]).strip()
        if pid in by_id:
            prev = by_id[pid]
            if prev.get("verification_status") == "verified" and inc.get("verification_status") != "verified":
                # Never downgrade or overwrite verified data with unverified data
                continue
            by_id[pid] = {col: str(inc.get(col) or "").strip() for col in POLICY_COLUMNS}
        else:
            by_id[pid] = {col: str(inc.get(col) or "").strip() for col in POLICY_COLUMNS}
    return normalize_policies(list(by_id.values()))


def atomic_write_csv(path: Path, rows: Sequence[dict[str, Any]], columns: list[str]) -> None:
    """Atomically write CSV rows with UTF-8 LF line endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(prefix=f".{path.stem}_", suffix=".csv", dir=path.parent)
    tmp_path = Path(tmp_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({col: row.get(col, "") for col in columns})
        tmp_path.replace(path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
