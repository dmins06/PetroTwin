"""Strict validator for PetroTwin V2 historical tax policy records."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from petrotwin.taxes.schema import (
    NON_NUMERIC_TAX_STATUSES,
    POLICY_COLUMNS,
    VALID_FUEL_TYPES,
    VALID_IMPORT_REGIMES,
    VALID_TAX_STATUSES,
    VALID_TAX_TYPES,
    VALID_TAX_UNITS,
    VALID_VERIFICATION_STATUSES,
)


class TaxValidationError(ValueError):
    """Raised when raw or normalized tax policy data violates integrity rules."""


def _parse_iso_date(value: str, field: str, row_label: str, *, allow_blank: bool = False) -> date | None:
    text = (value or "").strip()
    if not text:
        if allow_blank:
            return None
        raise TaxValidationError(f"{row_label}: required date field '{field}' is blank")
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise TaxValidationError(f"{row_label}: invalid ISO date in '{field}': {text!r}") from exc
    if parsed.isoformat() != text:
        raise TaxValidationError(f"{row_label}: non-ISO date format in '{field}': {text!r}")
    return parsed


def _parse_decimal(value: str, field: str, row_label: str) -> Decimal | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        dec = Decimal(text)
    except InvalidOperation as exc:
        raise TaxValidationError(f"{row_label}: non-numeric value in '{field}': {text!r}") from exc
    if not dec.is_finite():
        raise TaxValidationError(f"{row_label}: non-finite value in '{field}': {text!r}")
    return dec


def _validate_iso_timestamp(value: str, row_label: str) -> None:
    text = (value or "").strip()
    if not text:
        raise TaxValidationError(f"{row_label}: 'retrieved_at' is required")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise TaxValidationError(f"{row_label}: invalid ISO timestamp in 'retrieved_at': {text!r}") from exc
    if parsed.tzinfo is None:
        raise TaxValidationError(f"{row_label}: 'retrieved_at' must include timezone offset/Z: {text!r}")


def validate_policies(
    rows: list[dict[str, Any]],
    *,
    known_source_docs: set[str] | None = None,
) -> dict[str, Any]:
    """Validate tax policy records for schema, units, rates, traceability, and non-overlapping periods.

    Returns a summary dict with conflict count and verification counts.
    Raises TaxValidationError on any violation.
    """
    seen_policy_ids: set[str] = set()
    intervals_by_key: dict[tuple[str, str, str], list[tuple[date, date, str]]] = {}
    verified_count = 0
    unverified_count = 0

    for idx, row in enumerate(rows, start=1):
        missing_cols = [c for c in POLICY_COLUMNS if c not in row]
        if missing_cols:
            raise TaxValidationError(f"row {idx}: missing schema columns {missing_cols}")

        policy_id = str(row["policy_id"]).strip()
        row_label = f"policy '{policy_id or f'row#{idx}'}'"
        if not policy_id:
            raise TaxValidationError(f"row {idx}: 'policy_id' is blank")
        if policy_id in seen_policy_ids:
            raise TaxValidationError(f"{row_label}: duplicate policy_id")
        seen_policy_ids.add(policy_id)

        fuel_type = str(row["fuel_type"]).strip()
        if fuel_type not in VALID_FUEL_TYPES:
            raise TaxValidationError(f"{row_label}: invalid fuel_type {fuel_type!r}")

        tax_type = str(row["tax_type"]).strip()
        if tax_type not in VALID_TAX_TYPES:
            raise TaxValidationError(f"{row_label}: invalid tax_type {tax_type!r}")

        tax_unit = str(row["tax_unit"]).strip()
        if tax_unit not in VALID_TAX_UNITS[tax_type]:
            raise TaxValidationError(
                f"{row_label}: invalid tax_unit {tax_unit!r} for tax_type {tax_type!r} "
                f"(allowed: {sorted(VALID_TAX_UNITS[tax_type])})"
            )

        tax_status = str(row["tax_status"]).strip()
        if tax_status not in VALID_TAX_STATUSES:
            raise TaxValidationError(f"{row_label}: invalid tax_status {tax_status!r}")

        import_regime = str(row["import_tax_regime"]).strip() or "N/A"
        if import_regime not in VALID_IMPORT_REGIMES:
            raise TaxValidationError(f"{row_label}: invalid import_tax_regime {import_regime!r}")
        if tax_type == "IMPORT_DUTY" and import_regime == "N/A":
            raise TaxValidationError(f"{row_label}: IMPORT_DUTY requires explicit import_tax_regime (e.g. MFN, FTA, weighted_average_actual)")
        if tax_type != "IMPORT_DUTY" and import_regime != "N/A":
            raise TaxValidationError(f"{row_label}: non-import tax {tax_type!r} must use import_tax_regime='N/A'")

        verification_status = str(row["verification_status"]).strip()
        if verification_status not in VALID_VERIFICATION_STATUSES:
            raise TaxValidationError(f"{row_label}: invalid verification_status {verification_status!r}")

        tax_rate = _parse_decimal(str(row["tax_rate"]), "tax_rate", row_label)
        tax_amount = _parse_decimal(str(row["tax_amount"]), "tax_amount", row_label)

        # Enforce strict separation between percentage rates, absolute amounts, and non-numeric statuses
        if tax_unit == "%":
            if tax_amount is not None:
                raise TaxValidationError(f"{row_label}: percentage tax must not populate tax_amount")
            if tax_status in NON_NUMERIC_TAX_STATUSES:
                if tax_rate is not None:
                    raise TaxValidationError(
                        f"{row_label}: status {tax_status!r} must leave tax_rate blank (do not conflate with zero_rated)"
                    )
            else:
                if tax_rate is None:
                    raise TaxValidationError(f"{row_label}: status {tax_status!r} requires tax_rate")
                if tax_status == "zero_rated" and tax_rate != Decimal("0"):
                    raise TaxValidationError(f"{row_label}: zero_rated must have tax_rate=0, got {tax_rate}")
                if tax_status == "taxable_positive" and tax_rate <= Decimal("0"):
                    raise TaxValidationError(f"{row_label}: taxable_positive must have tax_rate > 0, got {tax_rate}")
                if tax_rate < 0 or tax_rate > 100:
                    raise TaxValidationError(f"{row_label}: percentage tax_rate {tax_rate} outside [0, 100]")
                if Decimal("0") < tax_rate < Decimal("1"):
                    raise TaxValidationError(
                        f"{row_label}: tax_rate={tax_rate} looks like decimal fraction; store 8% as 8, not 0.08"
                    )
        else:
            if tax_rate is not None:
                raise TaxValidationError(f"{row_label}: absolute tax ({tax_unit}) must not populate tax_rate")
            if tax_status in NON_NUMERIC_TAX_STATUSES:
                if tax_amount is not None:
                    raise TaxValidationError(
                        f"{row_label}: status {tax_status!r} must leave tax_amount blank (do not conflate with zero_rated)"
                    )
            else:
                if tax_amount is None:
                    raise TaxValidationError(f"{row_label}: status {tax_status!r} requires tax_amount")
                if tax_status == "zero_rated" and tax_amount != Decimal("0"):
                    raise TaxValidationError(f"{row_label}: zero_rated must have tax_amount=0, got {tax_amount}")
                if tax_status == "taxable_positive" and tax_amount <= Decimal("0"):
                    raise TaxValidationError(f"{row_label}: taxable_positive must have tax_amount > 0, got {tax_amount}")
                if tax_amount < 0 or tax_amount > 50000:
                    raise TaxValidationError(f"{row_label}: tax_amount {tax_amount} outside [0, 50000]")

        issued_date = _parse_iso_date(str(row["issued_date"]), "issued_date", row_label, allow_blank=(verification_status == "unverified"))
        published_date = _parse_iso_date(str(row["published_date"]), "published_date", row_label, allow_blank=True)
        effective_from = _parse_iso_date(str(row["effective_from"]), "effective_from", row_label, allow_blank=False)
        effective_to = _parse_iso_date(str(row["effective_to"]), "effective_to", row_label, allow_blank=True)

        assert effective_from is not None
        if effective_to is not None and effective_to < effective_from:
            raise TaxValidationError(
                f"{row_label}: effective_to ({effective_to}) precedes effective_from ({effective_from})"
            )
        if issued_date is not None and published_date is not None and published_date < issued_date:
            raise TaxValidationError(
                f"{row_label}: published_date ({published_date}) precedes issued_date ({issued_date})"
            )

        _validate_iso_timestamp(str(row["retrieved_at"]), row_label)

        # Source traceability
        doc_num = str(row["document_number"]).strip()
        src_url = str(row["source_url"]).strip()
        if verification_status == "verified":
            if not doc_num:
                raise TaxValidationError(f"{row_label}: verified policy requires document_number")
            if not src_url.startswith("https://"):
                raise TaxValidationError(f"{row_label}: verified policy requires HTTPS source_url")
            if known_source_docs is not None and doc_num not in known_source_docs:
                raise TaxValidationError(
                    f"{row_label}: document_number {doc_num!r} is missing from sources.csv catalog"
                )
            verified_count += 1
        else:
            unverified_count += 1

        end_bound = effective_to or date.max
        key = (fuel_type, tax_type, import_regime)
        intervals_by_key.setdefault(key, []).append((effective_from, end_bound, issued_date or date.min, policy_id))

    # Reject ambiguous overlapping periods (same effective_from OR same issued_date).
    # Legitimate later-issued superseding decrees (e.g. emergency 482/QD-TTg issued 2026-03-26
    # superseding base law 204/2025/QH15 issued 2025-06-17) are allowed so point-in-time
    # backtesting preserves the full legal version history without mutating past knowledge.
    for key, spans in intervals_by_key.items():
        spans.sort(key=lambda item: (item[0], item[2], item[1]))
        for (s1, e1, iss1, id1), (s2, e2, iss2, id2) in zip(spans, spans[1:]):
            if s2 <= e1 and iss2 <= iss1:
                raise TaxValidationError(
                    f"conflicting overlapping policy periods for {key}: "
                    f"{id1} [{s1}..{e1}, issued={iss1}] conflicts with {id2} [{s2}..{e2}, issued={iss2}]"
                )

    return {
        "total_policies": len(rows),
        "verified_policies": verified_count,
        "unverified_policies": unverified_count,
        "conflicts": 0,
    }
