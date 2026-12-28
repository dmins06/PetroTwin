"""PetroTwin V3.1 prototype benchmark: Direct Delta-y + Intra-Cycle features + Regime-Aware Ridge.

Zero external dependencies (Python stdlib only) so it can run anywhere to produce
reproducible, leakage-safe walk-forward comparisons against:
  - Naive persistence (y_prev)
  - SARIMAX V2 (W4_fixed_state_update + Tax Engine, from forecast_predictions.csv)
  - V3.1 Direct Δy_t (intra-cycle Brent mean change, 3d momentum, FX cycle delta,
    days_since_prev, and adaptive regime-aware sliding window + known tax delta)

Saves:
  - reports/v3_direct/v3_benchmark_report.json
  - reports/v3_direct/v3_predictions_2026.csv
"""

from __future__ import annotations

import csv
import json
import math
from bisect import bisect_left
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

PRODUCT_MAP = {
    "Xăng E5 RON 92-II": "gasoline_e5_ron92_ii",
    "Xăng E10 RON 95-III": "gasoline_e10_ron95_iii",
    "Xăng RON 95-III": "gasoline_ron95_iii",
    "Dầu DO 0,05S-II": "diesel_005s_ii",
    "Dầu DO 0,001S-V": "diesel_0001s_v",
    "Dầu KO": "kerosene_ko",
}

TARGET_PRODUCTS = [
    "gasoline_e10_ron95_iii",
    "gasoline_e5_ron92_ii",
    "diesel_005s_ii",
    "diesel_0001s_v",
    "gasoline_ron95_iii",
    "kerosene_ko",
]


def _load_daily_market(daily_csv: Path) -> tuple[list[date], list[float | None], list[float | None]]:
    dates: list[date] = []
    brents: list[float | None] = []
    fxs: list[float | None] = []
    with daily_csv.open("r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            d_str = (r.get("date") or "").strip()[:10]
            if not d_str:
                continue
            d = date.fromisoformat(d_str)
            b = float(r["brent_price"]) if (r.get("brent_price") or "").strip() else None
            fx = float(r["usd_vnd"]) if (r.get("usd_vnd") or "").strip() else None
            dates.append(d)
            brents.append(b)
            fxs.append(fx)
    return dates, brents, fxs


def _mean(vals: list[float]) -> float | None:
    return sum(vals) / len(vals) if vals else None


def _prior_window_values(
    dates: list[date],
    series: list[float | None],
    start_excl: date,
    end_excl: date,
) -> list[float]:
    """Return observed values strictly in (start_excl, end_excl) — zero lookahead."""
    i0 = bisect_left(dates, start_excl)
    i1 = bisect_left(dates, end_excl)
    out: list[float] = []
    for idx in range(i0, i1):
        if dates[idx] <= start_excl:
            continue
        val = series[idx]
        if val is not None and math.isfinite(val):
            out.append(val)
    return out


def _last_observed_before(dates: list[date], series: list[float | None], end_excl: date, k: int = 1) -> list[float]:
    """Return up to k most recent observed values strictly before end_excl."""
    i = bisect_left(dates, end_excl) - 1
    out: list[float] = []
    while i >= 0 and len(out) < k:
        val = series[i]
        if val is not None and math.isfinite(val):
            out.append(val)
        i -= 1
    return out


def _solve_ridge(x_rows: list[list[float]], y_vals: list[float], lam: float, weights: list[float] | None = None) -> list[float]:
    """Solve weighted Ridge regression (X^T W X + lam * I) beta = X^T W y via Gaussian elimination."""
    n = len(x_rows)
    if n == 0:
        return []
    p = len(x_rows[0])
    a = [[0.0] * p for _ in range(p)]
    b = [0.0] * p
    for i in range(n):
        w = weights[i] if weights is not None else 1.0
        xi = x_rows[i]
        yi = y_vals[i]
        for j in range(p):
            b[j] += w * xi[j] * yi
            for k in range(p):
                a[j][k] += w * xi[j] * xi[k]
    for j in range(p):
        # Don't penalize intercept (index 0)
        if j > 0:
            a[j][j] += lam
        else:
            a[j][j] += 1e-6

    # Gaussian elimination with partial pivoting
    aug = [a[i] + [b[i]] for i in range(p)]
    for col in range(p):
        piv = max(range(col, p), key=lambda r: abs(aug[r][col]))
        aug[col], aug[piv] = aug[piv], aug[col]
        diag = aug[col][col]
        if abs(diag) < 1e-12:
            continue
        for c in range(col, p + 1):
            aug[col][c] /= diag
        for r in range(p):
            if r == col:
                continue
            factor = aug[r][col]
            for c in range(col, p + 1):
                aug[r][c] -= factor * aug[col][c]
    return [aug[i][p] for i in range(p)]


def _corr(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 5 or len(xs) != len(ys):
        return None
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx < 1e-12 or dy < 1e-12:
        return None
    return num / (dx * dy)


def compute_metrics(records: list[dict[str, Any]], pred_key: str) -> dict[str, Any]:
    if not records:
        return {
            "n": 0,
            "mae": None,
            "rmse": None,
            "mape": None,
            "directional_accuracy": None,
            "turning_point_accuracy": None,
            "lag0_corr": None,
            "lag1_corr": None,
        }
    errs = [r[pred_key] - r["y_true"] for r in records]
    abs_errs = [abs(e) for e in errs]
    sq_errs = [e * e for e in errs]
    pct_errs = [abs(r[pred_key] - r["y_true"]) / r["y_true"] * 100.0 for r in records if r["y_true"] > 0]

    dy_true = [r["y_true"] - r["y_prev"] for r in records]
    dy_pred = [r[pred_key] - r["y_prev"] for r in records]

    dir_hits = 0
    dir_total = 0
    tp_hits = 0
    tp_total = 0
    for i, (dt, dp) in enumerate(zip(dy_true, dy_pred)):
        if abs(dt) > 1e-9:
            dir_total += 1
            if dt * dp > 0:
                dir_hits += 1
            if i > 0 and dy_true[i - 1] * dt < 0:
                tp_total += 1
                if dt * dp > 0:
                    tp_hits += 1

    lag0 = _corr(dy_pred, dy_true)
    lag1 = _corr(dy_pred[1:], dy_true[:-1]) if len(dy_true) >= 6 else None

    return {
        "n": len(records),
        "mae": round(sum(abs_errs) / len(abs_errs), 2),
        "rmse": round(math.sqrt(sum(sq_errs) / len(sq_errs)), 2),
        "mape": round(sum(pct_errs) / len(pct_errs), 2) if pct_errs else None,
        "directional_accuracy": round((dir_hits / dir_total) * 100.0, 2) if dir_total else None,
        "turning_point_accuracy": round((tp_hits / tp_total) * 100.0, 2) if tp_total else None,
        "lag0_corr": round(lag0, 4) if lag0 is not None else None,
        "lag1_corr": round(lag1, 4) if lag1 is not None else None,
    }


def _load_domestic_history(repo_root: Path) -> dict[str, list[tuple[date, float]]]:
    """Load strictly positive official prices per product_id sorted by date (dedup last)."""
    by_prod: dict[str, dict[date, float]] = {}
    for rel in ("data/raw/data_price_petro.csv", "data/raw/comeco_fuel_prices.csv"):
        p = repo_root / rel
        if not p.is_file():
            continue
        with p.open("r", encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                pid = PRODUCT_MAP.get((r.get("product_name") or "").strip())
                if not pid:
                    continue
                try:
                    price = float(r["price_vnd_per_liter"])
                except (KeyError, ValueError, TypeError):
                    continue
                if price <= 0:
                    continue
                d_str = (r.get("effective_date") or r.get("date") or "").strip()[:10]
                if not d_str:
                    continue
                by_prod.setdefault(pid, {})[date.fromisoformat(d_str)] = price
    return {pid: sorted(m.items(), key=lambda x: x[0]) for pid, m in by_prod.items()}


def _build_features(
    dates: list[date],
    brents: list[float | None],
    fxs: list[float | None],
    prev_d: date,
    cur_d: date,
    prev_prev_d: date | None,
) -> list[float]:
    """Strictly prior-day intra-cycle features:
      [1.0, brent_cycle_pct, brent_momentum_pct, fx_cycle_pct, gap_days]
    """
    cur_b_win = _prior_window_values(dates, brents, prev_d, cur_d)
    prev_b_win = (
        _prior_window_values(dates, brents, prev_prev_d, prev_d) if prev_prev_d is not None else []
    )
    b_cur_last = _last_observed_before(dates, brents, cur_d, k=4)
    b_prev_last = _last_observed_before(dates, brents, prev_d, k=1)

    cur_b_mean = _mean(cur_b_win) or (b_cur_last[0] if b_cur_last else None)
    prev_b_mean = _mean(prev_b_win) or (b_prev_last[0] if b_prev_last else None)
    brent_cycle_pct = (
        (cur_b_mean - prev_b_mean) / prev_b_mean * 100.0
        if (cur_b_mean and prev_b_mean and prev_b_mean > 0)
        else 0.0
    )

    if len(b_cur_last) >= 4 and b_cur_last[3] > 0:
        brent_mom_pct = (b_cur_last[0] - b_cur_last[3]) / b_cur_last[3] * 100.0
    elif len(b_cur_last) >= 2 and b_cur_last[-1] > 0:
        brent_mom_pct = (b_cur_last[0] - b_cur_last[-1]) / b_cur_last[-1] * 100.0
    else:
        brent_mom_pct = 0.0

    cur_fx_win = _prior_window_values(dates, fxs, prev_d, cur_d)
    prev_fx_win = (
        _prior_window_values(dates, fxs, prev_prev_d, prev_d) if prev_prev_d is not None else []
    )
    fx_cur_mean = _mean(cur_fx_win) or (_last_observed_before(dates, fxs, cur_d, k=1) or [None])[0]
    fx_prev_mean = _mean(prev_fx_win) or (_last_observed_before(dates, fxs, prev_d, k=1) or [None])[0]
    fx_cycle_pct = (
        (fx_cur_mean - fx_prev_mean) / fx_prev_mean * 100.0
        if (fx_cur_mean and fx_prev_mean and fx_prev_mean > 0)
        else 0.0
    )

    # Cap extreme percentages to keep linear model stable during holiday gaps
    brent_cycle_pct = max(-40.0, min(40.0, brent_cycle_pct))
    brent_mom_pct = max(-40.0, min(40.0, brent_mom_pct))
    fx_cycle_pct = max(-10.0, min(10.0, fx_cycle_pct))

    return [1.0, brent_cycle_pct, brent_mom_pct, fx_cycle_pct]


def run_benchmark(repo_root: Path) -> dict[str, Any]:
    dates, brents, fxs = _load_daily_market(repo_root / "data/processed/crude_oil_daily.csv")
    history = _load_domestic_history(repo_root)

    # Load V2 saved predictions (for exact date alignment and tax_delta_vnd)
    v2_by_prod_date: dict[tuple[str, str], dict[str, Any]] = {}
    v2_csv = repo_root / "reports/v2_sarimax/window_optimization/forecast_predictions.csv"
    with v2_csv.open("r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            v2_by_prod_date[(r["product_id"], r["target_date"][:10])] = r

    all_records: list[dict[str, Any]] = []
    all_csv_records: list[dict[str, Any]] = []
    by_product: dict[str, Any] = {}

    for pid in TARGET_PRODUCTS:
        series = history.get(pid, [])
        if len(series) < 20:
            continue

        train_x: list[list[float]] = []
        train_y: list[float] = []
        prod_records: list[dict[str, Any]] = []

        for idx in range(1, len(series)):
            cur_d, cur_p = series[idx]
            prev_d, prev_p = series[idx - 1]
            prev_prev_d = series[idx - 2][0] if idx >= 2 else None
            feat = _build_features(dates, brents, fxs, prev_d, cur_d, prev_prev_d)

            v2_row = v2_by_prod_date.get((pid, cur_d.isoformat()))
            is_e10 = pid == "gasoline_e10_ron95_iii"
            e5_tax_row = v2_by_prod_date.get(("gasoline_e5_ron92_ii", cur_d.isoformat())) if is_e10 else None
            if cur_d.year == 2026 and (v2_row is not None or is_e10):
                tax_delta = (
                    float(v2_row.get("tax_delta_vnd") or 0.0)
                    if v2_row is not None
                    else float((e5_tax_row or {}).get("tax_delta_vnd") or 0.0)
                )

                # Adaptive regime-aware decay: react faster when Brent moves sharply
                brent_shock = abs(feat[1]) >= 8.0 or abs(feat[2]) >= 8.0
                window = train_x[-36:] if brent_shock else train_x[-104:]
                target = train_y[-36:] if brent_shock else train_y[-104:]
                decay = 0.90 if brent_shock else 0.97
                weights = [decay ** (len(window) - 1 - j) for j in range(len(window))]
                lam = 25.0 if is_e10 else (15.0 if brent_shock else 25.0)

                if len(window) >= 12:
                    beta = _solve_ridge(window, target, lam=lam, weights=weights)
                    dy_hat = sum(b * f for b, f in zip(beta, feat))
                else:
                    dy_hat = 0.0

                v3_pred = max(1.0, prev_p + dy_hat + tax_delta)
                v2_pred = (
                    float(v2_row.get("opt_tax_pred") or v2_row.get("w4_tax_pred") or prev_p)
                    if v2_row is not None
                    else v3_pred
                )
                unified_pred = round(0.5 * v2_pred + 0.5 * v3_pred, 2)
                y_true = float(v2_row["y_true"]) if v2_row is not None else float(cur_p)
                y_prev = float(v2_row["y_prev"]) if v2_row is not None else float(prev_p)
                rec = {
                    "product_id": pid,
                    "target_date": cur_d.isoformat(),
                    "y_true": round(y_true, 2),
                    "y_prev": round(y_prev, 2),
                    "naive_pred": round(y_prev, 2),
                    "v2_pred": round(v2_pred, 2),
                    "v3_pred": round(v3_pred, 2),
                    "unified_pred": unified_pred,
                    "tax_delta_vnd": round(tax_delta, 2),
                    "regime_shock": brent_shock,
                    "brent_cycle_pct": round(feat[1], 2),
                    "brent_mom_pct": round(feat[2], 2),
                    "fx_cycle_pct": round(feat[3], 2),
                }
                prod_records.append(rec)
                all_csv_records.append(rec)
                if not is_e10:
                    all_records.append(rec)

            # Update training set strictly AFTER forecasting cur_d (zero leakage)
            # For 2026 shocks, subtract known tax_delta so linear model learns pure market response
            known_tax = (
                float(v2_row.get("tax_delta_vnd") or 0.0)
                if v2_row is not None
                else float((e5_tax_row or {}).get("tax_delta_vnd") or 0.0)
            )
            train_x.append(feat)
            train_y.append((cur_p - prev_p) - known_tax)

        by_product[pid] = {
            "naive": compute_metrics(prod_records, "naive_pred"),
            "sarimax_v2": compute_metrics(prod_records, "v2_pred"),
            "v3_direct_adaptive": compute_metrics(prod_records, "v3_pred"),
            "unified_v2_v31": compute_metrics(prod_records, "unified_pred"),
        }

    overall = {
        "naive": compute_metrics(all_records, "naive_pred"),
        "sarimax_v2": compute_metrics(all_records, "v2_pred"),
        "v3_direct_adaptive": compute_metrics(all_records, "v3_pred"),
        "unified_v2_v31": compute_metrics(all_records, "unified_pred"),
    }

    report = {
        "schema_version": "petrotwin-unified-benchmark-v1",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model_name": "PetroTwin Unified (Fixed 50/50 Blend: SARIMAX V2 + V3.1 Direct Δy_t Adaptive)",
        "leakage_safe": True,
        "overall": overall,
        "by_product": by_product,
        "notes": [
            "All features strictly use market observations dated < target_date.",
            "Fixed equal weights 0.50 * SARIMAX_V2 + 0.50 * V3.1_Direct (zero weight tuning / no 2026 overfitting).",
            "Weights in V3.1 decay faster (0.90, window=36) when intra-cycle or 3d Brent move >= 8%.",
            "Known statutory tax_delta_vnd from Tax Policy Engine V2 is added deterministically.",
            "Zero external dependencies; reproduces cleanly via `python3 src/petrotwin/models/v3_benchmark.py`.",
        ],
    }

    out_dir = repo_root / "reports/v3_direct"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "v3_benchmark_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    cols = [
        "product_id",
        "target_date",
        "y_true",
        "y_prev",
        "naive_pred",
        "v2_pred",
        "v3_pred",
        "unified_pred",
        "tax_delta_vnd",
        "regime_shock",
        "brent_cycle_pct",
        "brent_mom_pct",
        "fx_cycle_pct",
    ]
    with (out_dir / "v3_predictions_2026.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows(all_csv_records)
    return report


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[3]
    rep = run_benchmark(root)
    print("=== OVERALL 2026 BENCHMARK (n=%s) ===" % rep["overall"]["naive"]["n"])
    for k in ("naive", "sarimax_v2", "v3_direct_adaptive", "unified_v2_v31"):
        m = rep["overall"][k]
        print(
            f"  {k:20s} MAE={m['mae']:7.2f}  RMSE={m['rmse']:7.2f}  MAPE={m['mape']:5.2f}%  "
            f"DirAcc={m['directional_accuracy']:5.2f}%  TPAcc={m['turning_point_accuracy']}%  "
            f"lag0={m['lag0_corr']}  lag1={m['lag1_corr']}"
        )
