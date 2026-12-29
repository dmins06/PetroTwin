"""Unified Data Quality Gate (PASS / WARNING / FAIL) for PetroTwin V2."""

from __future__ import annotations

import csv
import math
from datetime import date
from pathlib import Path
from typing import Any, Sequence

from petrotwin.crude_oil import CrudeOilValidationError, validate_crude_series
from petrotwin.taxes.normalizer import load_raw_tax_policies, load_sources_catalog, normalize_policies
from petrotwin.taxes.validator import TaxValidationError

REQUIRED_TARGET_PRODUCTS: frozenset[str] = frozenset({
    "gasoline_e10_ron95_iii",
    "gasoline_e5_ron92_ii",
    "diesel_0001s_v",
    "diesel_005s_ii",
})


def evaluate_bronze_quality_gate(
    raw_dir: Path,
    *,
    reference_date: date | None = None,
    max_market_age_days: int = 10,
    max_fuel_age_days: int = 14,
) -> dict[str, Any]:
    """Evaluate PASS / WARNING / FAIL quality checks across all 8 Bronze data sources."""
    today = reference_date or date.today()
    checks: list[dict[str, Any]] = []

    def _add(name: str, status: str, detail: str, **meta: Any) -> None:
        checks.append({"check": name, "status": status, "detail": detail, **meta})

    # 1. Brent Spot (EIA/FRED DCOILBRENTEU)
    brent_path = raw_dir / "brent_crude_prices.csv"
    if not brent_path.is_file():
        _add("brent_source", "FAIL", f"Missing required Brent file: {brent_path}")
    else:
        try:
            with brent_path.open("r", encoding="utf-8-sig", newline="") as fh:
                b_val = validate_crude_series(list(csv.DictReader(fh)), price_col="price_usd_per_barrel", allow_negative_spot=False)
            age = (today - date.fromisoformat(b_val["last_date"])).days if b_val["last_date"] else 9999
            st = "WARNING" if age > max_market_age_days else "PASS"
            _add("brent_source", st, f"observed={b_val['observed_rows']} latest={b_val['last_date']} age_days={age}", **b_val)
        except (CrudeOilValidationError, OSError, ValueError) as exc:
            _add("brent_source", "FAIL", str(exc))

    # 2. WTI Spot (EIA/FRED DCOILWTICO — preserves valid April 2020 negative close!)
    wti_path = raw_dir / "wti_crude_prices.csv"
    if not wti_path.is_file():
        _add("wti_source", "FAIL", f"Missing required WTI file: {wti_path}")
    else:
        try:
            with wti_path.open("r", encoding="utf-8-sig", newline="") as fh:
                w_val = validate_crude_series(list(csv.DictReader(fh)), expected_symbol="USOIL", price_col="close", allow_negative_spot=True)
            age = (today - date.fromisoformat(w_val["last_date"])).days if w_val["last_date"] else 9999
            st = "WARNING" if age > max_market_age_days else "PASS"
            _add("wti_source", st, f"observed={w_val['observed_rows']} latest={w_val['last_date']} age_days={age}", **w_val)
        except (CrudeOilValidationError, OSError, ValueError) as exc:
            _add("wti_source", "FAIL", str(exc))

    # 3. USD/VND SBV Central Reference Rate
    fx_path = raw_dir / "usd_vnd_rates.csv"
    if not fx_path.is_file():
        _add("usd_vnd_source", "FAIL", f"Missing required FX file: {fx_path}")
    else:
        try:
            with fx_path.open("r", encoding="utf-8-sig", newline="") as fh:
                fx_rows = list(csv.DictReader(fh))
            seen: set[str] = set()
            valid_dates: list[str] = []
            for r in fx_rows:
                d = (r.get("date") or "").strip()
                v = (r.get("rate_vnd_per_usd") or "").strip()
                if not d or not v:
                    continue
                if d in seen:
                    raise ValueError(f"Duplicate FX date: {d}")
                seen.add(d)
                rate = float(v)
                if not (1_000 <= rate <= 100_000):
                    raise ValueError(f"Out-of-range USD/VND rate {rate} on {d}")
                valid_dates.append(d)
            if not valid_dates:
                _add("usd_vnd_source", "FAIL", "USD/VND file contains 0 valid observations")
            else:
                latest_fx = max(valid_dates)
                age = (today - date.fromisoformat(latest_fx)).days
                st = "WARNING" if age > max_market_age_days else "PASS"
                _add("usd_vnd_source", st, f"observed={len(valid_dates)} latest={latest_fx} age_days={age}", observed_rows=len(valid_dates), last_date=latest_fx)
        except (OSError, ValueError) as exc:
            _add("usd_vnd_source", "FAIL", str(exc))

    # 4. Vietnam Domestic Fuel Prices (4 required target products)
    fuel_files = [p for p in (raw_dir / "data_price_petro.csv", raw_dir / "comeco_fuel_prices.csv") if p.is_file()]
    if not fuel_files:
        _add("vietnam_fuel_source", "FAIL", "No domestic fuel CSV files found")
    else:
        from petrotwin.data.pipeline import PRODUCT_IDS
        seen_prods: set[str] = set()
        eff_dates: list[str] = []
        for fp in fuel_files:
            with fp.open("r", encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    pid = PRODUCT_IDS.get((r.get("product_name") or "").strip())
                    if pid:
                        seen_prods.add(pid)
                    ed = (r.get("effective_date") or "").strip()
                    if ed:
                        eff_dates.append(ed)
        missing_prods = sorted(REQUIRED_TARGET_PRODUCTS - seen_prods)
        if missing_prods:
            _add("vietnam_fuel_source", "FAIL", f"Missing required target products: {missing_prods}")
        else:
            latest_fuel = max(eff_dates) if eff_dates else ""
            age = (today - date.fromisoformat(latest_fuel)).days if latest_fuel else 9999
            st = "WARNING" if age > max_fuel_age_days else "PASS"
            _add("vietnam_fuel_source", st, f"products={len(seen_prods)} latest={latest_fuel} age_days={age}", latest_date=latest_fuel)

    # 5-8. Tax Policies (VAT, EPT, SCT, Import Duty)
    tax_dir = raw_dir / "taxes"
    try:
        sources = load_sources_catalog(tax_dir)
        known_docs = {s["document_number"] for s in sources if s.get("document_number")}
        policies = normalize_policies(load_raw_tax_policies(tax_dir), known_source_docs=known_docs)
        unverified_cnt = sum(1 for p in policies if p["verification_status"] != "verified")
        st = "WARNING" if unverified_cnt > 0 else "PASS"
        _add(
            "tax_policies",
            st,
            f"sources={len(sources)} total_policies={len(policies)} verified={len(policies) - unverified_cnt} unverified={unverified_cnt}",
            sources=len(sources),
            total_policies=len(policies),
            unverified_policies=unverified_cnt,
        )
    except (TaxValidationError, OSError, ValueError) as exc:
        _add("tax_policies", "FAIL", str(exc))

    return _summarize_gate(checks)


def evaluate_gold_dataset_quality_gate(
    gold_rows: Sequence[dict[str, Any]],
    inference_rows: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Validate Gold dataset for zero leakage, finite numerics, unique keys, and inference target safety."""
    checks: list[dict[str, Any]] = []

    if not gold_rows:
        checks.append({"check": "gold_non_empty", "status": "FAIL", "detail": "Gold dataset has 0 rows"})
        return _summarize_gate(checks)

    seen_keys: set[tuple[str, str]] = set()
    leakage_violations = 0
    non_finite_values = 0
    observed_products: set[str] = set()

    for r in gold_rows:
        key = (str(r["fuel_type"]), str(r["target_date"]))
        if key in seen_keys:
            checks.append({"check": "gold_unique_keys", "status": "FAIL", "detail": f"Duplicate key {key}"})
            return _summarize_gate(checks)
        seen_keys.add(key)
        observed_products.add(str(r["fuel_type"]))

        # Point-in-time anti-leakage verification: available_at <= forecast_cutoff
        cutoff = str(r.get("forecast_cutoff") or "")
        for avail_col in ("brent_available_at", "wti_available_at", "fx_available_at"):
            av = str(r.get(avail_col) or "")
            if av and cutoff and av > cutoff:
                leakage_violations += 1

        # Finite numeric verification (especially safe returns around April 2020 negative WTI)
        for col, val in r.items():
            if col in {"brent_pct_change_safe", "wti_pct_change_safe", "brent_volatility_7d", "wti_volatility_7d", "brent_wti_spread"}:
                if val not in ("", None):
                    fval = float(val)
                    if not math.isfinite(fval):
                        non_finite_values += 1

    missing_prods = sorted(REQUIRED_TARGET_PRODUCTS - observed_products)
    checks.append({
        "check": "gold_target_products",
        "status": "FAIL" if missing_prods else "PASS",
        "detail": f"missing={missing_prods}" if missing_prods else f"all 4 target products present ({len(observed_products)} total)",
    })
    checks.append({
        "check": "gold_point_in_time_leakage",
        "status": "FAIL" if leakage_violations > 0 else "PASS",
        "detail": f"leakage_violations={leakage_violations}",
    })
    checks.append({
        "check": "gold_finite_features",
        "status": "FAIL" if non_finite_values > 0 else "PASS",
        "detail": f"non_finite_values={non_finite_values}",
    })

    # Inference dataset MUST NOT contain target_fuel_price
    has_target_in_inf = any("target_fuel_price" in r and str(r.get("target_fuel_price") or "") != "" for r in inference_rows)
    checks.append({
        "check": "inference_no_target_leakage",
        "status": "FAIL" if has_target_in_inf else "PASS",
        "detail": "target_fuel_price excluded from inference dataset" if not has_target_in_inf else "target_fuel_price found in inference dataset",
    })

    return _summarize_gate(checks)


def _summarize_gate(checks: list[dict[str, Any]]) -> dict[str, Any]:
    statuses = [c["status"] for c in checks]
    if "FAIL" in statuses:
        overall = "FAIL"
    elif "WARNING" in statuses:
        overall = "WARNING"
    else:
        overall = "PASS"
    return {
        "overall_status": overall,
        "can_publish": overall in {"PASS", "WARNING"},
        "fail_count": statuses.count("FAIL"),
        "warning_count": statuses.count("WARNING"),
        "pass_count": statuses.count("PASS"),
        "checks": checks,
    }
