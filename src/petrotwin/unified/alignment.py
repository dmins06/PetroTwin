"""Point-in-Time Temporal Alignment (available_at <= forecast_cutoff) and Market + Tax Feature Pipeline."""

from __future__ import annotations

import bisect
import csv
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from petrotwin.data.pipeline import PRODUCT_IDS, _parse_effective_at
from petrotwin.taxes import TaxPolicyRepository

UTC = timezone.utc

# Conservative documented availability rules when intraday historical publication timestamps are unavailable:
# - EIA/FRED Brent & WTI spot closes are published on T+1 at 21:00 UTC.
# - SBV USD/VND central reference rate is published on T at 02:30 UTC (09:30 ICT).
AVAILABILITY_ASSUMPTIONS: dict[str, str] = {
    "brent_eia_fred": "available_at = (observation_date + 1 day) 21:00:00Z (conservative T+1 EIA/FRED publication lag)",
    "wti_eia_fred": "available_at = (observation_date + 1 day) 21:00:00Z (conservative T+1 EIA/FRED publication lag)",
    "usd_vnd_sbv": "available_at = observation_date 02:30:00Z (09:30 ICT SBV morning announcement)",
    "tax_policies": "available_at = published_date (or issued_date when published_date is blank) via get_tax_policy(..., as_of_date=forecast_cutoff_date)",
    "leakage_disclaimer": (
        "Conservative publication-lag rules are applied where exact historical publication timestamps "
        "are not provided by upstream sources; strict available_at <= forecast_cutoff is enforced."
    ),
}


def _to_utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_pct_change(cur: float, prev: float) -> float | None:
    """Compute percentage return safely; returns None when prev <= 0 or cur <= 0 (e.g. April 2020 WTI)."""
    if prev <= 0 or cur <= 0:
        return None
    val = (cur - prev) / prev
    return round(val, 6) if math.isfinite(val) else None


def _rolling_mean(values: list[float], window: int) -> float | None:
    if not values:
        return None
    slice_v = values[-window:]
    return round(sum(slice_v) / len(slice_v), 4)


def _rolling_std(values: list[float], window: int) -> float | None:
    slice_v = values[-window:]
    if len(slice_v) < 2:
        return None
    m = sum(slice_v) / len(slice_v)
    var = sum((x - m) ** 2 for x in slice_v) / (len(slice_v) - 1)
    return round(math.sqrt(var), 6)


def _load_timed_series(
    path: Path,
    *,
    price_col: str,
    availability_mode: str,
) -> list[dict[str, Any]]:
    """Load a raw market CSV and attach deterministic UTC ``available_at`` timestamps."""
    items: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            d_str = (row.get("date") or "").strip()
            v_str = (row.get(price_col) or "").strip()
            st = (row.get("observation_status") or "observed").strip()
            if not d_str or not v_str or st == "missing":
                continue
            obs_date = date.fromisoformat(d_str)
            val = float(v_str)
            if availability_mode == "eia_t_plus_1":
                avail_str = (row.get("available_at") or "").strip()
                if not avail_str:
                    avail_str = (obs_date + timedelta(days=1)).isoformat() + "T21:00:00Z"
            else:
                avail_str = obs_date.isoformat() + "T02:30:00Z"
            items.append({
                "observation_date": d_str,
                "available_at": avail_str,
                "value": val,
            })
    items.sort(key=lambda x: (x["available_at"], x["observation_date"]))
    return items


def _as_of_lookup(
    timed_series: list[dict[str, Any]],
    avail_keys: list[str],
    cutoff_utc_iso: str,
) -> tuple[int, dict[str, Any] | None]:
    """Return index and latest record strictly satisfying ``available_at <= cutoff_utc_iso``."""
    idx = bisect.bisect_right(avail_keys, cutoff_utc_iso) - 1
    if idx < 0:
        return -1, None
    return idx, timed_series[idx]


def _load_fuel_events(raw_dir: Path) -> list[dict[str, Any]]:
    """Load deduplicated official Vietnam domestic fuel adjustment events in chronological order."""
    by_event: dict[tuple[str, str], dict[str, Any]] = {}
    for fname, priority in (("data_price_petro.csv", 0), ("comeco_fuel_prices.csv", 1)):
        p = raw_dir / fname
        if not p.is_file():
            continue
        with p.open("r", encoding="utf-8-sig", newline="") as fh:
            for r_num, row in enumerate(csv.DictReader(fh), start=2):
                pid = PRODUCT_IDS.get((row.get("product_name") or "").strip())
                ed = (row.get("effective_date") or "").strip()
                et = (row.get("effective_time") or "").strip()
                pv = (row.get("price_vnd_per_liter") or "").strip()
                if not (pid and ed and et and pv):
                    continue
                price = float(pv)
                if price <= 0:
                    continue
                eff_at_local, _ = _parse_effective_at(ed, et, fname, r_num)
                key = (pid, eff_at_local)
                if key not in by_event or priority >= by_event[key]["_priority"]:
                    eff_dt = datetime.fromisoformat(eff_at_local)
                    by_event[key] = {
                        "fuel_type": pid,
                        "effective_at_local": eff_at_local,
                        "effective_date": eff_dt.date().isoformat(),
                        "forecast_cutoff": _to_utc_iso(eff_dt),
                        "target_fuel_price": price,
                        "_priority": priority,
                    }
    events = list(by_event.values())
    events.sort(key=lambda e: (e["fuel_type"], e["effective_at_local"]))
    return events


def build_aligned_feature_rows(
    *,
    raw_dir: Path,
    tax_repo: TaxPolicyRepository,
    dataset_version: str,
) -> list[dict[str, Any]]:
    """Build point-in-time aligned market + tax feature rows for every official fuel regulation cycle.

    Strictly enforces ``available_at <= forecast_cutoff`` for all Brent, WTI, FX, domestic lags,
    rolling statistics, and tax policies (zero future leakage, zero centered windows).
    """
    brent_series = _load_timed_series(raw_dir / "brent_crude_prices.csv", price_col="price_usd_per_barrel", availability_mode="eia_t_plus_1")
    wti_series = _load_timed_series(raw_dir / "wti_crude_prices.csv", price_col="close", availability_mode="eia_t_plus_1")
    fx_series = _load_timed_series(raw_dir / "usd_vnd_rates.csv", price_col="rate_vnd_per_usd", availability_mode="sbv_same_day")

    brent_keys = [x["available_at"] for x in brent_series]
    wti_keys = [x["available_at"] for x in wti_series]
    fx_keys = [x["available_at"] for x in fx_series]

    # Pre-compute past-only returns & rolling stats per series
    def _precompute_stats(series: list[dict[str, Any]]) -> list[dict[str, Any]]:
        vals: list[float] = []
        safe_rets: list[float] = []
        stats: list[dict[str, Any]] = []
        for i, item in enumerate(series):
            v = item["value"]
            prev = vals[-1] if vals else None
            chg = round(v - prev, 4) if prev is not None else None
            pct = _safe_pct_change(v, prev) if prev is not None else None
            vals.append(v)
            if pct is not None:
                safe_rets.append(pct)
            stats.append({
                "lag_1": prev,
                "change_1": chg,
                "pct_change_safe": pct,
                "rolling_mean_7": _rolling_mean(vals, 7),
                "volatility_7d": _rolling_std(safe_rets, 7),
            })
        return stats

    brent_stats = _precompute_stats(brent_series)
    wti_stats = _precompute_stats(wti_series)
    fx_stats = _precompute_stats(fx_series)

    fuel_events = _load_fuel_events(raw_dir)
    # Track strictly past domestic prices per fuel_type
    dom_history: dict[str, list[tuple[date, float]]] = {}
    output: list[dict[str, Any]] = []

    for ev in fuel_events:
        fuel = ev["fuel_type"]
        t_date_iso = ev["effective_date"]
        t_date = date.fromisoformat(t_date_iso)
        cutoff = ev["forecast_cutoff"]
        cutoff_date = date.fromisoformat(cutoff[:10])

        # Domestic past-only lag features (strictly prior events)
        hist = dom_history.get(fuel, [])
        hist_prices = [p for _, p in hist]
        hist_fuel_price = hist_prices[-1] if hist_prices else None
        fuel_lag_2 = hist_prices[-2] if len(hist_prices) >= 2 else None
        fuel_chg_1 = round(hist_fuel_price - fuel_lag_2, 2) if (hist_fuel_price is not None and fuel_lag_2 is not None) else None
        fuel_roll_4 = _rolling_mean(hist_prices, 4)
        days_since = (t_date - hist[-1][0]).days if hist else None

        # Point-in-time market lookups (available_at <= forecast_cutoff)
        b_idx, b_rec = _as_of_lookup(brent_series, brent_keys, cutoff)
        w_idx, w_rec = _as_of_lookup(wti_series, wti_keys, cutoff)
        f_idx, f_rec = _as_of_lookup(fx_series, fx_keys, cutoff)

        b_val = b_rec["value"] if b_rec else None
        w_val = w_rec["value"] if w_rec else None
        f_val = f_rec["value"] if f_rec else None
        spread = round(b_val - w_val, 4) if (b_val is not None and w_val is not None) else None

        b_st = brent_stats[b_idx] if b_idx >= 0 else {}
        w_st = wti_stats[w_idx] if w_idx >= 0 else {}
        f_st = fx_stats[f_idx] if f_idx >= 0 else {}

        b_age = (t_date - date.fromisoformat(b_rec["observation_date"])).days if b_rec else None
        w_age = (t_date - date.fromisoformat(w_rec["observation_date"])).days if w_rec else None
        f_age = (t_date - date.fromisoformat(f_rec["observation_date"])).days if f_rec else None

        # Point-in-time tax policy lookup (as_of_date = cutoff_date, anti-leakage!)
        vat = tax_repo.get_tax_policy(fuel, "VAT", t_date, as_of_date=cutoff_date)
        ept = tax_repo.get_tax_policy(fuel, "EPT", t_date, as_of_date=cutoff_date)
        sct = tax_repo.get_tax_policy(fuel, "SCT", t_date, as_of_date=cutoff_date)
        mfn = tax_repo.get_tax_policy(fuel, "IMPORT_DUTY", t_date, as_of_date=cutoff_date, import_tax_regime="MFN")
        wavg = tax_repo.get_tax_policy(fuel, "IMPORT_DUTY", t_date, as_of_date=cutoff_date, import_tax_regime="weighted_average_actual")

        tax_ver_status = (
            "verified_statutory_only"
            if all(x.verification_status == "verified" for x in (vat, ept, sct, mfn)) and wavg.verification_status != "verified"
            else ("fully_verified" if all(x.verification_status == "verified" for x in (vat, ept, sct, mfn, wavg)) else "partial_or_unverified")
        )
        feat_avail = "complete" if (b_val is not None and w_val is not None and f_val is not None and hist_fuel_price is not None) else "partial"

        output.append({
            "fuel_type": fuel,
            "target_date": ev["effective_at_local"],
            "effective_date": t_date_iso,
            "forecast_cutoff": cutoff,
            "target_fuel_price": ev["target_fuel_price"],
            "historical_fuel_price": "" if hist_fuel_price is None else hist_fuel_price,
            "fuel_price_change_1": "" if fuel_chg_1 is None else fuel_chg_1,
            "fuel_price_lag_2": "" if fuel_lag_2 is None else fuel_lag_2,
            "fuel_price_rolling_mean_4": "" if fuel_roll_4 is None else fuel_roll_4,
            "days_since_last_cycle": "" if days_since is None else days_since,
            "brent_price": "" if b_val is None else b_val,
            "wti_price": "" if w_val is None else w_val,
            "brent_wti_spread": "" if spread is None else spread,
            "usd_vnd": "" if f_val is None else int(f_val),
            "brent_lag_1": "" if b_st.get("lag_1") is None else b_st["lag_1"],
            "brent_change_1": "" if b_st.get("change_1") is None else b_st["change_1"],
            "brent_pct_change_safe": "" if b_st.get("pct_change_safe") is None else b_st["pct_change_safe"],
            "brent_rolling_mean_7": "" if b_st.get("rolling_mean_7") is None else b_st["rolling_mean_7"],
            "brent_volatility_7d": "" if b_st.get("volatility_7d") is None else b_st["volatility_7d"],
            "wti_lag_1": "" if w_st.get("lag_1") is None else w_st["lag_1"],
            "wti_change_1": "" if w_st.get("change_1") is None else w_st["change_1"],
            "wti_pct_change_safe": "" if w_st.get("pct_change_safe") is None else w_st["pct_change_safe"],
            "wti_rolling_mean_7": "" if w_st.get("rolling_mean_7") is None else w_st["rolling_mean_7"],
            "wti_volatility_7d": "" if w_st.get("volatility_7d") is None else w_st["volatility_7d"],
            "usd_vnd_lag_1": "" if f_st.get("lag_1") is None else int(f_st["lag_1"]),
            "usd_vnd_change_1": "" if f_st.get("change_1") is None else round(f_st["change_1"], 2),
            "usd_vnd_rolling_mean_7": "" if f_st.get("rolling_mean_7") is None else f_st["rolling_mean_7"],
            "vat_rate": "" if vat.tax_rate is None else vat.tax_rate,
            "vat_status": vat.tax_status,
            "environmental_tax_amount": "" if ept.tax_amount is None else ept.tax_amount,
            "ept_status": ept.tax_status,
            "special_consumption_tax_rate": "" if sct.tax_rate is None else sct.tax_rate,
            "sct_status": sct.tax_status,
            "import_duty_mfn_rate": "" if mfn.tax_rate is None else mfn.tax_rate,
            "import_duty_weighted_rate": "" if wavg.tax_rate is None else wavg.tax_rate,
            "tax_verification_status": tax_ver_status,
            "feature_availability_status": feat_avail,
            "brent_observation_date": b_rec["observation_date"] if b_rec else "",
            "brent_available_at": b_rec["available_at"] if b_rec else "",
            "brent_age_days": "" if b_age is None else b_age,
            "wti_observation_date": w_rec["observation_date"] if w_rec else "",
            "wti_available_at": w_rec["available_at"] if w_rec else "",
            "wti_age_days": "" if w_age is None else w_age,
            "fx_observation_date": f_rec["observation_date"] if f_rec else "",
            "fx_available_at": f_rec["available_at"] if f_rec else "",
            "fx_age_days": "" if f_age is None else f_age,
            "dataset_version": dataset_version,
        })

        # Update domestic history AFTER emitting this row (strictly preventing target leakage!)
        dom_history.setdefault(fuel, []).append((t_date, ev["target_fuel_price"]))

    return output
