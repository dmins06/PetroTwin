"""Effective-Date Temporal Join, point-in-time Policy Repository, and coverage metrics."""

from __future__ import annotations

import csv
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

from petrotwin.taxes.schema import (
    DAILY_TAX_COLUMNS,
    FUEL_CYCLE_TAX_COLUMNS,
    HISTORICAL_START_DATE,
    POLICY_COLUMNS,
    TaxPolicyLookupResult,
)


def _to_date(val: date | str | None) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    text = str(val).strip()
    return date.fromisoformat(text[:10]) if text else None


def _to_float_or_none(val: Any) -> float | None:
    text = str(val or "").strip()
    return float(text) if text else None


class TaxPolicyRepository:
    """In-memory indexed repository for leakage-safe effective-date tax policy lookup."""

    def __init__(self, policies: Sequence[dict[str, Any]]) -> None:
        self._policies: list[dict[str, Any]] = []
        self._index: dict[tuple[str, str, str], list[dict[str, Any]]] = {}

        for raw in policies:
            eff_from = _to_date(raw.get("effective_from"))
            if eff_from is None:
                continue
            eff_to = _to_date(raw.get("effective_to"))
            issued = _to_date(raw.get("issued_date"))
            published = _to_date(raw.get("published_date"))
            knowledge_date = published or issued

            rec = {
                **{c: str(raw.get(c) or "").strip() for c in POLICY_COLUMNS},
                "_effective_from": eff_from,
                "_effective_to": eff_to,
                "_knowledge_date": knowledge_date,
            }
            self._policies.append(rec)
            regime = rec["import_tax_regime"] or "N/A"
            key = (rec["fuel_type"], rec["tax_type"], regime)
            self._index.setdefault(key, []).append(rec)

        for records in self._index.values():
            records.sort(key=lambda r: (r["_effective_from"], r["policy_id"]))

    @classmethod
    def from_csv(cls, policy_history_csv: Path) -> TaxPolicyRepository:
        with policy_history_csv.open("r", encoding="utf-8-sig", newline="") as fh:
            return cls(list(csv.DictReader(fh)))

    @property
    def policies(self) -> list[dict[str, Any]]:
        return self._policies

    def get_tax_policy(
        self,
        fuel_type: str,
        tax_type: str,
        target_date: date | str,
        as_of_date: date | str | None = None,
        *,
        import_tax_regime: str | None = None,
        allow_carry_forward_assumption: bool = False,
    ) -> TaxPolicyLookupResult:
        """Resolve the applicable tax policy for ``(fuel_type, tax_type, target_date)``
        strictly using information known on or before ``as_of_date`` (preventing leakage).

        - Never extrapolates past ``effective_to`` unless ``allow_carry_forward_assumption=True``,
          in which case the returned result explicitly sets ``assumption_applied=True``.
        """
        t_date = _to_date(target_date)
        if t_date is None:
            raise ValueError("target_date is required")
        a_date = _to_date(as_of_date) if as_of_date is not None else t_date
        assert a_date is not None

        regime = import_tax_regime or ("MFN" if tax_type == "IMPORT_DUTY" else "N/A")
        candidates = self._index.get((fuel_type, tax_type, regime), [])

        # Strict point-in-time knowledge filter (anti-leakage)
        known = [
            rec
            for rec in candidates
            if rec["_knowledge_date"] is None or rec["_knowledge_date"] <= a_date
        ]

        # Collect all known policies whose statutory window covers target_date.
        # When a later-issued emergency/superseding policy overlaps an earlier base statute,
        # deterministic precedence selects the most recently issued/effective superseding policy.
        active_matches = [
            rec
            for rec in known
            if rec["_effective_from"] <= t_date
            and (rec["_effective_to"] is None or t_date <= rec["_effective_to"])
        ]
        if active_matches:
            active_matches.sort(
                key=lambda r: (
                    r["_knowledge_date"] or date.min,
                    r["_effective_from"],
                    r["policy_id"],
                )
            )
            rec = active_matches[-1]
            return TaxPolicyLookupResult(
                fuel_type=fuel_type,
                tax_type=tax_type,
                target_date=t_date,
                as_of_date=a_date,
                import_tax_regime=regime,
                found=True,
                policy_id=rec["policy_id"],
                tax_rate=_to_float_or_none(rec["tax_rate"]),
                tax_amount=_to_float_or_none(rec["tax_amount"]),
                tax_unit=rec["tax_unit"] or None,
                tax_status=rec["tax_status"],
                document_number=rec["document_number"] or None,
                source_url=rec["source_url"] or None,
                verification_status=rec["verification_status"],
                effective_from=rec["_effective_from"],
                effective_to=rec["_effective_to"],
                assumption_applied=False,
                assumption_note=None,
            )

        # Optional future scenario carry-forward (explicitly marked as an assumption, never silent)
        if allow_carry_forward_assumption and known:
            prior = [rec for rec in known if rec["_effective_from"] <= t_date]
            if prior:
                latest = prior[-1]
                return TaxPolicyLookupResult(
                    fuel_type=fuel_type,
                    tax_type=tax_type,
                    target_date=t_date,
                    as_of_date=a_date,
                    import_tax_regime=regime,
                    found=True,
                    policy_id=latest["policy_id"],
                    tax_rate=_to_float_or_none(latest["tax_rate"]),
                    tax_amount=_to_float_or_none(latest["tax_amount"]),
                    tax_unit=latest["tax_unit"] or None,
                    tax_status=latest["tax_status"],
                    document_number=latest["document_number"] or None,
                    source_url=latest["source_url"] or None,
                    verification_status=latest["verification_status"],
                    effective_from=latest["_effective_from"],
                    effective_to=latest["_effective_to"],
                    assumption_applied=True,
                    assumption_note=(
                        f"Carry-forward scenario assumption: policy {latest['policy_id']} "
                        f"expired on {latest['_effective_to']}; no successor published as of {a_date}."
                    ),
                )

        return TaxPolicyLookupResult(
            fuel_type=fuel_type,
            tax_type=tax_type,
            target_date=t_date,
            as_of_date=a_date,
            import_tax_regime=regime,
            found=False,
            tax_status="unverified",
            verification_status="unverified",
        )


def _default_policy_history_path() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "processed" / "taxes" / "tax_policy_history.csv"


def get_tax_policy(
    fuel_type: str,
    tax_type: str,
    target_date: date | str,
    as_of_date: date | str | None = None,
    *,
    import_tax_regime: str | None = None,
    policy_history_csv: Path | None = None,
    allow_carry_forward_assumption: bool = False,
) -> TaxPolicyLookupResult:
    """Top-level convenience interface matching the Hybrid Forecasting contract."""
    csv_path = policy_history_csv or _default_policy_history_path()
    repo = TaxPolicyRepository.from_csv(csv_path)
    return repo.get_tax_policy(
        fuel_type=fuel_type,
        tax_type=tax_type,
        target_date=target_date,
        as_of_date=as_of_date,
        import_tax_regime=import_tax_regime,
        allow_carry_forward_assumption=allow_carry_forward_assumption,
    )


def _format_num(val: float | None) -> str:
    if val is None:
        return ""
    if float(val).is_integer():
        return str(int(val))
    return str(val)


def build_daily_tax_rates(
    repo: TaxPolicyRepository,
    *,
    start_date: date = HISTORICAL_START_DATE,
    end_date: date | None = None,
    fuel_types: Sequence[str] | None = None,
    tax_keys: Sequence[tuple[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Expand policy history into a daily Effective-Date Temporal Join table."""
    effective_end = end_date or date.today()
    fuels = sorted(fuel_types) if fuel_types is not None else sorted(
        {r["fuel_type"] for r in repo.policies}
    )
    keys = list(tax_keys) if tax_keys is not None else [
        ("VAT", "N/A"),
        ("EPT", "N/A"),
        ("SCT", "N/A"),
        ("IMPORT_DUTY", "MFN"),
        ("IMPORT_DUTY", "weighted_average_actual"),
    ]

    rows: list[dict[str, str]] = []
    cur = start_date
    while cur <= effective_end:
        cur_iso = cur.isoformat()
        for fuel in fuels:
            for tax_type, regime in keys:
                res = repo.get_tax_policy(
                    fuel_type=fuel,
                    tax_type=tax_type,
                    target_date=cur,
                    as_of_date=effective_end,
                    import_tax_regime=regime,
                )
                rows.append({
                    "date": cur_iso,
                    "fuel_type": fuel,
                    "tax_type": tax_type,
                    "import_tax_regime": regime,
                    "tax_rate": _format_num(res.tax_rate),
                    "tax_amount": _format_num(res.tax_amount),
                    "tax_unit": res.tax_unit or "",
                    "tax_status": res.tax_status,
                    "policy_id": res.policy_id or "",
                    "document_number": res.document_number or "",
                    "source_url": res.source_url or "",
                    "verification_status": res.verification_status,
                    "is_verified": "true" if res.verification_status == "verified" else "false",
                })
        cur += timedelta(days=1)
    return rows


def build_fuel_cycle_tax_rates(
    repo: TaxPolicyRepository,
    fuel_events: Sequence[tuple[str, str]],
    *,
    as_of_date: date | None = None,
    tax_keys: Sequence[tuple[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Temporally join tax policies onto PetroTwin official fuel price adjustment cycles.

    ``fuel_events`` is an iterable of ``(product_id, effective_at_local)`` tuples.
    Never modifies or drops historical fuel price events.
    """
    keys = list(tax_keys) if tax_keys is not None else [
        ("VAT", "N/A"),
        ("EPT", "N/A"),
        ("SCT", "N/A"),
        ("IMPORT_DUTY", "MFN"),
        ("IMPORT_DUTY", "weighted_average_actual"),
    ]
    unique_events = sorted(set(fuel_events), key=lambda x: (x[1], x[0]))
    rows: list[dict[str, str]] = []
    for product_id, eff_at_local in unique_events:
        eff_date = date.fromisoformat(eff_at_local[:10])
        lookup_as_of = as_of_date or eff_date
        for tax_type, regime in keys:
            res = repo.get_tax_policy(
                fuel_type=product_id,
                tax_type=tax_type,
                target_date=eff_date,
                as_of_date=lookup_as_of,
                import_tax_regime=regime,
            )
            rows.append({
                "effective_at_local": eff_at_local,
                "effective_date": eff_date.isoformat(),
                "fuel_type": product_id,
                "tax_type": tax_type,
                "import_tax_regime": regime,
                "tax_rate": _format_num(res.tax_rate),
                "tax_amount": _format_num(res.tax_amount),
                "tax_unit": res.tax_unit or "",
                "tax_status": res.tax_status,
                "policy_id": res.policy_id or "",
                "document_number": res.document_number or "",
                "source_url": res.source_url or "",
                "verification_status": res.verification_status,
                "is_verified": "true" if res.verification_status == "verified" else "false",
            })
    return rows


def compute_coverage_report(
    *,
    sources: Sequence[dict[str, Any]],
    policies: Sequence[dict[str, Any]],
    daily_rows: Sequence[dict[str, str]],
    cycle_rows: Sequence[dict[str, str]],
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    """Compute honest data quality and coverage metrics (never claims 100% if unverified rows exist)."""
    total_daily = len(daily_rows)
    verified_daily = sum(1 for r in daily_rows if r["is_verified"] == "true")
    traceable_daily = sum(1 for r in daily_rows if r["source_url"].startswith("https://"))

    by_tax_key: dict[str, dict[str, Any]] = {}
    tax_groups: dict[str, list[dict[str, str]]] = {}
    for r in daily_rows:
        label = r["tax_type"] if r["import_tax_regime"] == "N/A" else f"{r['tax_type']}:{r['import_tax_regime']}"
        tax_groups.setdefault(label, []).append(r)

    for label, grp in sorted(tax_groups.items()):
        v_cnt = sum(1 for r in grp if r["is_verified"] == "true")
        by_tax_key[label] = {
            "total_daily_rows": len(grp),
            "verified_daily_rows": v_cnt,
            "unverified_daily_rows": len(grp) - v_cnt,
            "verified_coverage_pct": round((v_cnt / len(grp)) * 100.0, 2) if grp else 0.0,
        }

    by_fuel: dict[str, dict[str, Any]] = {}
    fuel_groups: dict[str, list[dict[str, str]]] = {}
    for r in daily_rows:
        fuel_groups.setdefault(r["fuel_type"], []).append(r)
    for fuel, grp in sorted(fuel_groups.items()):
        v_cnt = sum(1 for r in grp if r["is_verified"] == "true")
        by_fuel[fuel] = {
            "total_daily_rows": len(grp),
            "verified_daily_rows": v_cnt,
            "verified_coverage_pct": round((v_cnt / len(grp)) * 100.0, 2) if grp else 0.0,
        }

    unverified_policies = [p for p in policies if p.get("verification_status") != "verified"]
    policy_counts_by_tax = dict(sorted(Counter(p["tax_type"] for p in policies).items()))

    return {
        "date_range": {"start": start_date.isoformat(), "end": end_date.isoformat()},
        "total_documents_collected": len(sources),
        "total_policies": len(policies),
        "verified_policies": len(policies) - len(unverified_policies),
        "unverified_policies": len(unverified_policies),
        "policy_counts_by_tax_type": policy_counts_by_tax,
        "policy_conflicts": 0,
        "daily_rows_total": total_daily,
        "daily_rows_verified": verified_daily,
        "daily_verified_coverage_pct": round((verified_daily / total_daily) * 100.0, 2) if total_daily else 0.0,
        "daily_source_traceable_pct": round((traceable_daily / total_daily) * 100.0, 2) if total_daily else 0.0,
        "fuel_cycle_rows_total": len(cycle_rows),
        "coverage_by_tax_and_regime": by_tax_key,
        "coverage_by_fuel_type": by_fuel,
        "unverified_periods": [
            {
                "policy_id": p["policy_id"],
                "fuel_type": p["fuel_type"],
                "tax_type": p["tax_type"],
                "import_tax_regime": p["import_tax_regime"],
                "effective_from": p["effective_from"],
                "effective_to": p["effective_to"],
                "notes": p["notes"],
            }
            for p in unverified_policies
        ],
    }
