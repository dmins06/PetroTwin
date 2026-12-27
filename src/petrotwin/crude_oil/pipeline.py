"""PetroTwin V2 Crude Oil (Brent UKOIL + WTI USOIL) validation, temporal alignment, and feature prep."""

from __future__ import annotations

import bisect
import csv
import hashlib
import json
import math
import os
import shutil
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from petrotwin.data.pipeline import PRODUCT_IDS, _parse_effective_at

HISTORICAL_START_DATE = date(2018, 8, 21)

CRUDE_DAILY_COLUMNS: list[str] = [
    "date",
    "brent_price",
    "wti_price",
    "usd_vnd",
    "brent_wti_spread",
    "brent_return",
    "wti_return",
    "brent_volatility_7d",
    "wti_volatility_7d",
    "brent_observation_date",
    "brent_age_days",
    "wti_observation_date",
    "wti_age_days",
    "fx_observation_date",
    "fx_age_days",
    "brent_source",
    "wti_source",
]

CRUDE_CYCLE_COLUMNS: list[str] = [
    "effective_at_local",
    "effective_date",
    "product_id",
    "brent_price",
    "wti_price",
    "usd_vnd",
    "brent_wti_spread",
    "brent_return",
    "wti_return",
    "brent_volatility_7d",
    "wti_volatility_7d",
    "brent_observation_date",
    "brent_age_days",
    "wti_observation_date",
    "wti_age_days",
    "fx_observation_date",
    "fx_age_days",
]


class CrudeOilValidationError(ValueError):
    """Raised when crude oil raw data violates schema, duplicate, or OHLC integrity."""


def _atomic_write_csv(path: Path, rows: Sequence[dict[str, Any]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}_", suffix=".csv")
    tmp_path = Path(tmp_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
            w.writeheader()
            for r in rows:
                w.writerow({c: r.get(c, "") for c in columns})
        tmp_path.replace(path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def archive_legacy_brent(raw_brent_path: Path, archive_dir: Path) -> dict[str, Any]:
    """Safely back up legacy Brent raw CSV and version metadata before migration."""
    archive_dir.mkdir(parents=True, exist_ok=True)
    dest = archive_dir / "brent_crude_prices_legacy_eia_fred.csv"
    if not dest.exists():
        shutil.copy2(raw_brent_path, dest)
    with dest.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    dates = sorted(r["date"].strip() for r in rows if r.get("date"))
    meta = {
        "archived_file": dest.name,
        "original_path": str(raw_brent_path),
        "sha256": _sha256(dest),
        "row_count": len(rows),
        "first_date": dates[0] if dates else None,
        "last_date": dates[-1] if dates else None,
        "series_id": "DCOILBRENTEU",
        "provider": "EIA_FRED",
        "archived_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    (archive_dir / "metadata.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return meta


def validate_crude_series(
    rows: Sequence[dict[str, Any]],
    *,
    expected_symbol: str | None = None,
    price_col: str = "close",
    allow_negative_spot: bool = False,
) -> dict[str, Any]:
    """Validate crude oil series for duplicates, OHLC validity, units, and anomalies.

    Preserves valid negative WTI spot prices (April 2020) when ``allow_negative_spot=True``.
    """
    seen_dates: set[str] = set()
    valid_prices: list[tuple[str, float]] = []
    negative_observations: list[dict[str, Any]] = []

    for idx, row in enumerate(rows, start=2):
        d_str = (row.get("date") or "").strip()
        if not d_str:
            raise CrudeOilValidationError(f"row {idx}: blank date")
        try:
            date.fromisoformat(d_str)
        except ValueError as exc:
            raise CrudeOilValidationError(f"row {idx}: invalid ISO date {d_str!r}") from exc
        if d_str in seen_dates:
            raise CrudeOilValidationError(f"row {idx}: duplicate date {d_str}")
        seen_dates.add(d_str)

        if expected_symbol and "symbol" in row and (row.get("symbol") or "").strip() != expected_symbol:
            raise CrudeOilValidationError(
                f"row {idx}: expected symbol {expected_symbol!r}, got {row.get('symbol')!r}"
            )
        if "currency" in row and (row.get("currency") or "").strip() not in {"", "USD"}:
            raise CrudeOilValidationError(f"row {idx}: invalid currency {row.get('currency')!r}")

        status = (row.get("observation_status") or "observed").strip()
        val_str = (row.get(price_col) or "").strip()
        if status == "missing" or not val_str:
            continue
        try:
            price = float(val_str)
        except ValueError as exc:
            raise CrudeOilValidationError(f"row {idx}: non-numeric {price_col} {val_str!r}") from exc
        if not math.isfinite(price):
            raise CrudeOilValidationError(f"row {idx}: non-finite price")
        if price <= 0:
            if not allow_negative_spot:
                raise CrudeOilValidationError(f"row {idx}: non-positive price {price} on {d_str}")
            negative_observations.append({"date": d_str, "price": price})

        # OHLC sanity check when OHLC columns are populated
        o_s, h_s, l_s = (row.get("open") or "").strip(), (row.get("high") or "").strip(), (row.get("low") or "").strip()
        if o_s and h_s and l_s:
            o_v, h_v, l_v = float(o_s), float(h_s), float(l_s)
            if h_v < max(o_v, price, l_v) or l_v > min(o_v, price, h_v):
                raise CrudeOilValidationError(f"row {idx}: invalid OHLC ordering on {d_str}")

        valid_prices.append((d_str, price))

    valid_prices.sort(key=lambda x: x[0])
    return {
        "rows_total": len(rows),
        "observed_rows": len(valid_prices),
        "first_date": valid_prices[0][0] if valid_prices else None,
        "last_date": valid_prices[-1][0] if valid_prices else None,
        "negative_observations": negative_observations,
    }


def _load_price_map(path: Path, price_col: str) -> dict[str, float]:
    out: dict[str, float] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            d = (r.get("date") or "").strip()
            v = (r.get(price_col) or "").strip()
            st = (r.get("observation_status") or "observed").strip()
            if d and v and st != "missing":
                out[d] = float(v)
    return out


def _compute_past_returns_and_vol(series_map: dict[str, float], window: int = 7) -> dict[str, tuple[float | None, float | None]]:
    """Compute strictly past-only 1-session pct return and rolling std volatility."""
    dates = sorted(series_map.keys())
    rets: list[tuple[str, float | None]] = []
    out: dict[str, tuple[float | None, float | None]] = {}
    for i, d in enumerate(dates):
        cur = series_map[d]
        if i == 0:
            ret = None
        else:
            prev = series_map[dates[i - 1]]
            ret = ((cur - prev) / abs(prev)) if prev != 0 else None
        rets.append((d, ret))
        win_vals = [r for _, r in rets[max(0, i - window + 1):i + 1] if r is not None]
        if len(win_vals) >= 2:
            mean_v = sum(win_vals) / len(win_vals)
            var_v = sum((x - mean_v) ** 2 for x in win_vals) / (len(win_vals) - 1)
            vol: float | None = round(math.sqrt(var_v), 6)
        else:
            vol = None
        out[d] = (round(ret, 6) if ret is not None else None, vol)
    return out


def _lookup_prior_or_eq(
    sorted_dates: list[str],
    value_map: dict[str, float],
    target_iso: str,
    *,
    strictly_prior: bool,
) -> tuple[str | None, float | None, int | None]:
    idx = (bisect.bisect_left(sorted_dates, target_iso) - 1) if strictly_prior else (bisect.bisect_right(sorted_dates, target_iso) - 1)
    if idx < 0:
        return None, None, None
    obs_iso = sorted_dates[idx]
    age = (date.fromisoformat(target_iso) - date.fromisoformat(obs_iso)).days
    return obs_iso, value_map[obs_iso], age


def compare_two_series(series_a: dict[str, float], series_b: dict[str, float]) -> dict[str, Any]:
    """Reconcile two price series over common trading dates (correlation, MAE, RMSE, max diff)."""
    common = sorted(set(series_a.keys()) & set(series_b.keys()))
    if not common:
        return {"common_dates": 0, "correlation": None, "mae": None, "rmse": None, "max_abs_diff": None}
    diffs = [abs(series_a[d] - series_b[d]) for d in common]
    sq = [(series_a[d] - series_b[d]) ** 2 for d in common]
    mae = sum(diffs) / len(common)
    rmse = math.sqrt(sum(sq) / len(common))
    max_diff = max(diffs)
    max_diff_date = common[diffs.index(max_diff)]

    xs = [series_a[d] for d in common]
    ys = [series_b[d] for d in common]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den_x = math.sqrt(sum((x - mx) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - my) ** 2 for y in ys))
    corr = round(num / (den_x * den_y), 6) if (den_x > 0 and den_y > 0) else None

    return {
        "common_dates": len(common),
        "first_common_date": common[0],
        "last_common_date": common[-1],
        "correlation": corr,
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "max_abs_diff": round(max_diff, 4),
        "max_abs_diff_date": max_diff_date,
    }


def build_crude_oil_datasets(
    *,
    raw_dir: Path,
    processed_dir: Path,
    archive_dir: Path,
    start_date: date = HISTORICAL_START_DATE,
    end_date: date | None = None,
) -> dict[str, Any]:
    """Validate Brent + WTI, archive legacy Brent, build daily & fuel-cycle aligned datasets, and reconcile."""
    brent_path = raw_dir / "brent_crude_prices.csv"
    wti_path = raw_dir / "wti_crude_prices.csv"
    fx_path = raw_dir / "usd_vnd_rates.csv"

    archive_meta = archive_legacy_brent(brent_path, archive_dir)

    with brent_path.open("r", encoding="utf-8-sig", newline="") as fh:
        brent_validation = validate_crude_series(list(csv.DictReader(fh)), price_col="price_usd_per_barrel", allow_negative_spot=False)
    with wti_path.open("r", encoding="utf-8-sig", newline="") as fh:
        wti_validation = validate_crude_series(list(csv.DictReader(fh)), expected_symbol="USOIL", price_col="close", allow_negative_spot=True)

    brent_map = _load_price_map(brent_path, "price_usd_per_barrel")
    wti_map = _load_price_map(wti_path, "close")
    fx_map = _load_price_map(fx_path, "rate_vnd_per_usd")
    legacy_brent_map = _load_price_map(archive_dir / "brent_crude_prices_legacy_eia_fred.csv", "price_usd_per_barrel")

    brent_dates = sorted(brent_map.keys())
    wti_dates = sorted(wti_map.keys())
    fx_dates = sorted(fx_map.keys())

    brent_feats = _compute_past_returns_and_vol(brent_map, window=7)
    wti_feats = _compute_past_returns_and_vol(wti_map, window=7)

    effective_end = end_date or date.today()

    # 1. Daily aligned dataset (explicit age_days metadata; never writes forward-fill back to raw!)
    daily_rows: list[dict[str, Any]] = []
    cur = start_date
    while cur <= effective_end:
        c_iso = cur.isoformat()
        b_obs, b_val, b_age = _lookup_prior_or_eq(brent_dates, brent_map, c_iso, strictly_prior=False)
        w_obs, w_val, w_age = _lookup_prior_or_eq(wti_dates, wti_map, c_iso, strictly_prior=False)
        f_obs, f_val, f_age = _lookup_prior_or_eq(fx_dates, fx_map, c_iso, strictly_prior=False)
        b_ret, b_vol = brent_feats.get(b_obs, (None, None)) if b_obs else (None, None)
        w_ret, w_vol = wti_feats.get(w_obs, (None, None)) if w_obs else (None, None)
        spread = round(b_val - w_val, 4) if (b_val is not None and w_val is not None) else ""
        daily_rows.append({
            "date": c_iso,
            "brent_price": "" if b_val is None else b_val,
            "wti_price": "" if w_val is None else w_val,
            "usd_vnd": "" if f_val is None else int(f_val),
            "brent_wti_spread": spread,
            "brent_return": "" if b_ret is None else b_ret,
            "wti_return": "" if w_ret is None else w_ret,
            "brent_volatility_7d": "" if b_vol is None else b_vol,
            "wti_volatility_7d": "" if w_vol is None else w_vol,
            "brent_observation_date": b_obs or "",
            "brent_age_days": "" if b_age is None else b_age,
            "wti_observation_date": w_obs or "",
            "wti_age_days": "" if w_age is None else w_age,
            "fx_observation_date": f_obs or "",
            "fx_age_days": "" if f_age is None else f_age,
            "brent_source": "EIA_FRED:DCOILBRENTEU",
            "wti_source": "EIA_FRED:DCOILWTICO",
        })
        cur += timedelta(days=1)

    # 2. Fuel Regulation Cycle dataset (strictly prior point-in-time join — zero future leakage!)
    fuel_events: set[tuple[str, str]] = set()
    for fname in ("data_price_petro.csv", "comeco_fuel_prices.csv"):
        p = raw_dir / fname
        if not p.is_file():
            continue
        with p.open("r", encoding="utf-8-sig", newline="") as fh:
            for r_num, row in enumerate(csv.DictReader(fh), start=2):
                pid = PRODUCT_IDS.get((row.get("product_name") or "").strip())
                ed, et = (row.get("effective_date") or "").strip(), (row.get("effective_time") or "").strip()
                if pid and ed and et:
                    eff_at, _ = _parse_effective_at(ed, et, fname, r_num)
                    fuel_events.add((pid, eff_at))

    cycle_rows: list[dict[str, Any]] = []
    for pid, eff_at in sorted(fuel_events, key=lambda x: (x[1], x[0])):
        e_date = eff_at[:10]
        b_obs, b_val, b_age = _lookup_prior_or_eq(brent_dates, brent_map, e_date, strictly_prior=True)
        w_obs, w_val, w_age = _lookup_prior_or_eq(wti_dates, wti_map, e_date, strictly_prior=True)
        f_obs, f_val, f_age = _lookup_prior_or_eq(fx_dates, fx_map, e_date, strictly_prior=True)
        b_ret, b_vol = brent_feats.get(b_obs, (None, None)) if b_obs else (None, None)
        w_ret, w_vol = wti_feats.get(w_obs, (None, None)) if w_obs else (None, None)
        spread = round(b_val - w_val, 4) if (b_val is not None and w_val is not None) else ""
        cycle_rows.append({
            "effective_at_local": eff_at,
            "effective_date": e_date,
            "product_id": pid,
            "brent_price": "" if b_val is None else b_val,
            "wti_price": "" if w_val is None else w_val,
            "usd_vnd": "" if f_val is None else int(f_val),
            "brent_wti_spread": spread,
            "brent_return": "" if b_ret is None else b_ret,
            "wti_return": "" if w_ret is None else w_ret,
            "brent_volatility_7d": "" if b_vol is None else b_vol,
            "wti_volatility_7d": "" if w_vol is None else w_vol,
            "brent_observation_date": b_obs or "",
            "brent_age_days": "" if b_age is None else b_age,
            "wti_observation_date": w_obs or "",
            "wti_age_days": "" if w_age is None else w_age,
            "fx_observation_date": f_obs or "",
            "fx_age_days": "" if f_age is None else f_age,
        })

    _atomic_write_csv(processed_dir / "crude_oil_daily.csv", daily_rows, CRUDE_DAILY_COLUMNS)
    _atomic_write_csv(processed_dir / "crude_oil_fuel_cycle.csv", cycle_rows, CRUDE_CYCLE_COLUMNS)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "selected_option": "Option A — EIA/FRED Official Spot (DCOILBRENTEU + DCOILWTICO)",
        "webgia_tradingview_blocker": (
            "Web Gia only embeds TradingView JS widgets (TVC:UKOIL, TVC:USOIL) with no sanctioned "
            "public historical export API; user approved Option A (EIA/FRED Spot)."
        ),
        "legacy_brent_archive": archive_meta,
        "brent_validation": brent_validation,
        "wti_validation": wti_validation,
        "legacy_vs_current_brent_reconciliation": compare_two_series(legacy_brent_map, brent_map),
        "brent_vs_wti_reconciliation": compare_two_series(brent_map, wti_map),
        "daily_rows": len(daily_rows),
        "fuel_cycle_rows": len(cycle_rows),
    }
    (processed_dir / "crude_oil_validation_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return report
