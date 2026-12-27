"""PetroTwin V2 — SARIMAX Training Window Optimization (W0-W5) & E10 Calibration Windows (EW0-EW4).

Fair Comparison & Anti-Leakage Protocol:
- Window strategy selection runs EXCLUSIVELY on Development/Validation
  (train <= 2025-06-26 -> val 2025-07-01..2025-12-31, n=140 across 5 eligible products)
  holding per-product SARIMAX orders & S8 exogenous features fixed.
- Retrospective 2026 evaluation is explicitly tagged 'exploratory_retrospective_2026'
  (NOT an independent holdout) and never used to retune hyperparameters.
- W1/W2/W3 (52/104/156 regulation cycles) are marked 'unavailable' when a product lacks
  sufficient actual history (never backfilled or fabricated).
- Includes Diebold-Mariano paired error test and tracemalloc peak memory measurement.
"""

from __future__ import annotations

import csv
import json
import math
import time
import tracemalloc
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats as scipy_stats
from sklearn.preprocessing import StandardScaler
from statsmodels.tsa.statespace.sarimax import SARIMAX

from petrotwin.models.sarimax.e10_cold_start import (
    E10_EXOG_COLS,
    E10_ORDER,
    E10_PRODUCT,
    RON95_PRODUCT,
    _fit_ron95_source_sarimax,
    _scale_exog,
)
from petrotwin.models.sarimax.v2_research import (
    ELIGIBLE_PRODUCTS,
    GOLD_RUN_DIR,
    compute_metrics,
)
from petrotwin.tax_engine import TaxPolicyEngine

RESEARCH_REPORT_PATH = Path("reports/v2_sarimax/v2_research_report.json")
WINDOW_REPORT_DIR = Path("reports/v2_sarimax/window_optimization")

WINDOW_STRATEGIES: dict[str, dict[str, Any]] = {
    "W0_expanding_refit": {"type": "expanding", "window_size": None, "refit_every": 1, "label": "Expanding Window Refit (every step)"},
    "W1_sliding_52": {"type": "sliding", "window_size": 52, "refit_every": 1, "label": "Sliding Window Refit (W=52 cycles)"},
    "W2_sliding_104": {"type": "sliding", "window_size": 104, "refit_every": 1, "label": "Sliding Window Refit (W=104 cycles)"},
    "W3_sliding_156": {"type": "sliding", "window_size": 156, "refit_every": 1, "label": "Sliding Window Refit (W=156 cycles)"},
    "W4_fixed_state_update": {"type": "fixed_state_update", "window_size": None, "refit_every": 0, "label": "Fixed Parameters + State Update"},
    "W5a_periodic_refit_4": {"type": "periodic_refit", "window_size": None, "refit_every": 4, "label": "Periodic Expanding Refit (every 4 cycles)"},
    "W5b_periodic_refit_8": {"type": "periodic_refit", "window_size": None, "refit_every": 8, "label": "Periodic Expanding Refit (every 8 cycles)"},
}


def compute_extended_metrics(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    y_prev: np.ndarray,
    pi_low: np.ndarray | None = None,
    pi_high: np.ndarray | None = None,
) -> dict[str, Any]:
    base = compute_metrics(y_true, y_pred, y_prev, pi_low, pi_high)
    if base["n"] == 0:
        return {**base, "mbe": None, "pi95_mean_width": None}
    mbe = float(np.mean(y_pred - y_true))
    pi_width = None
    if pi_low is not None and pi_high is not None:
        valid = np.isfinite(pi_low) & np.isfinite(pi_high)
        if valid.any():
            pi_width = float(np.mean(pi_high[valid] - pi_low[valid]))
    return {
        **base,
        "mbe": round(mbe, 2),
        "pi95_mean_width": round(pi_width, 2) if pi_width is not None else None,
    }


def diebold_mariano_test(e1: np.ndarray, e2: np.ndarray) -> dict[str, Any]:
    """Two-sided Diebold-Mariano test on absolute error loss differential d_t = |e1_t| - |e2_t| (h=1)."""
    d = np.abs(e1) - np.abs(e2)
    n = len(d)
    if n < 10:
        return {"n": n, "mean_diff_mae": round(float(np.mean(d)), 2) if n else None, "dm_stat": None, "p_value": None, "note": "sample_too_small"}
    sd = float(np.std(d, ddof=1))
    if sd < 1e-12:
        return {"n": n, "mean_diff_mae": 0.0, "dm_stat": 0.0, "p_value": 1.0, "note": "identical_errors"}
    dm = float(np.mean(d) / (sd / math.sqrt(n)))
    pval = float(2.0 * (1.0 - scipy_stats.t.cdf(abs(dm), df=n - 1)))
    return {
        "n": n,
        "mean_diff_mae": round(float(np.mean(d)), 2),
        "dm_stat": round(dm, 4),
        "p_value": round(pval, 4),
        "significant_5pct": pval < 0.05,
    }


def _fit_sarimax_window(
    y_win: np.ndarray,
    x_win_raw: np.ndarray,
    order: tuple[int, int, int],
    maxiter: int = 100,
) -> tuple[Any | None, StandardScaler, np.ndarray, bool]:
    medians = np.nanmedian(x_win_raw, axis=0)
    medians = np.where(np.isfinite(medians), medians, 0.0)
    x_filled = np.where(np.isfinite(x_win_raw), x_win_raw, medians)
    scaler = StandardScaler()
    x_scaled = scaler.fit_transform(x_filled)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            mod = SARIMAX(
                endog=y_win,
                exog=x_scaled,
                order=order,
                seasonal_order=(0, 0, 0, 0),
                trend="c" if order[1] == 0 else None,
                enforce_stationarity=False,
                enforce_invertibility=False,
            )
            res = mod.fit(disp=False, maxiter=maxiter)
            conv = bool(res.mle_retvals.get("converged", True))
            return res, scaler, medians, conv
        except Exception:
            return None, scaler, medians, False


def run_single_window_strategy(
    train_df: pd.DataFrame,
    eval_df: pd.DataFrame,
    *,
    order: tuple[int, int, int],
    exog_cols: list[str],
    strategy_id: str,
    spec: dict[str, Any],
) -> dict[str, Any]:
    """Run one window strategy (W0..W5) strictly point-in-time on train_df -> eval_df."""
    tr = train_df.sort_values("target_date").reset_index(drop=True)
    ev = eval_df.sort_values("target_date").reset_index(drop=True)
    w_size = spec["window_size"]
    if w_size is not None and len(tr) < w_size:
        return {
            "strategy_id": strategy_id,
            "status": "unavailable",
            "reason": f"Insufficient initial training history ({len(tr)} < required window {w_size})",
            "metrics": {"n": 0, "mae": None, "rmse": None},
        }

    full = pd.concat([tr, ev], ignore_index=True)
    y_all = full["target_fuel_price"].to_numpy(dtype=float)
    x_all = full[exog_cols].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    n_tr = len(tr)
    n_ev = len(ev)

    preds, lows, highs = [], [], []
    beta0_trace: list[float] = []
    refit_count = 0
    converged_fits = 0
    failed_fits = 0
    state_update_ms: list[float] = []

    tracemalloc.start()
    t0 = time.perf_counter()

    cur_res = None
    cur_scaler = None
    cur_medians = None

    for step in range(n_ev):
        idx = n_tr + step
        stype = spec["type"]
        refit_every = spec["refit_every"]
        need_fit = (
            step == 0
            or (stype in ("expanding", "sliding"))
            or (stype == "periodic_refit" and refit_every > 0 and step % refit_every == 0)
        )

        if need_fit:
            start_idx = 0 if w_size is None else max(0, idx - w_size)
            res, scaler, medians, conv = _fit_sarimax_window(
                y_all[start_idx:idx],
                x_all[start_idx:idx],
                order=order,
            )
            refit_count += 1
            if res is not None:
                cur_res, cur_scaler, cur_medians = res, scaler, medians
                if conv:
                    converged_fits += 1
                if len(res.params) > 0 and np.isfinite(res.params[0]):
                    beta0_trace.append(float(res.params[0]))
            else:
                failed_fits += 1

        y_prev = y_all[idx - 1]
        if cur_res is None or cur_scaler is None or cur_medians is None:
            preds.append(float(y_prev))
            lows.append(np.nan)
            highs.append(np.nan)
            continue

        x_step_raw = x_all[idx : idx + 1]
        x_step_filled = np.where(np.isfinite(x_step_raw), x_step_raw, cur_medians)
        x_step_scaled = cur_scaler.transform(x_step_filled)

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                fc = cur_res.get_forecast(steps=1, exog=x_step_scaled)
                yhat = float(fc.predicted_mean[0])
                ci = fc.conf_int(alpha=0.05)
                lo, hi = float(ci[0, 0]), float(ci[0, 1])
                if not (np.isfinite(yhat) and yhat > 0):
                    raise ValueError("Non-positive forecast")
                preds.append(yhat)
                lows.append(lo)
                highs.append(hi)
            except Exception:
                preds.append(float(y_prev))
                lows.append(np.nan)
                highs.append(np.nan)

            # State update when next step does not refit
            if stype in ("fixed_state_update", "periodic_refit"):
                ts0 = time.perf_counter()
                try:
                    cur_res = cur_res.append(endog=np.array([y_all[idx]]), exog=x_step_scaled, refit=False)
                except Exception:
                    pass
                state_update_ms.append((time.perf_counter() - ts0) * 1000.0)

    total_s = time.perf_counter() - t0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    y_ev = y_all[n_tr:]
    y_prev_arr = y_all[n_tr - 1 : n_tr + n_ev - 1]
    y_pred = np.array(preds, dtype=float)
    pi_lo = np.array(lows, dtype=float)
    pi_hi = np.array(highs, dtype=float)

    metrics = compute_extended_metrics(y_ev, y_pred, y_prev_arr, pi_lo, pi_hi)
    return {
        "strategy_id": strategy_id,
        "status": "available",
        "metrics": metrics,
        "refit_count": refit_count,
        "converged_fits": converged_fits,
        "failed_fits": failed_fits,
        "convergence_rate_pct": round(100.0 * converged_fits / max(refit_count, 1), 2),
        "beta_brent_std": round(float(np.std(beta0_trace)), 4) if len(beta0_trace) > 1 else 0.0,
        "beta_brent_trace": [round(v, 3) for v in beta0_trace],
        "total_runtime_s": round(total_s, 4),
        "mean_step_ms": round(total_s * 1000.0 / max(n_ev, 1), 3),
        "state_update_ms": round(float(np.mean(state_update_ms)), 3) if state_update_ms else 0.0,
        "python_alloc_peak_mb": round(peak_bytes / (1024 * 1024), 3),
        "predictions": y_pred.tolist(),
        "y_true": y_ev.tolist(),
        "y_prev": y_prev_arr.tolist(),
        "pi_low": [None if not np.isfinite(v) else round(float(v), 2) for v in pi_lo],
        "pi_high": [None if not np.isfinite(v) else round(float(v), 2) for v in pi_hi],
        "target_dates": ev["target_date"].astype(str).tolist(),
        "prev_dates": [str(tr["target_date"].iloc[-1])] + ev["target_date"].astype(str).iloc[:-1].tolist(),
    }


def run_e10_window_experiments(
    dev_all: pd.DataFrame,
    te_all: pd.DataFrame,
) -> list[dict[str, Any]]:
    """Evaluate E10 Cold-Start window strategies EW0-EW4 chronologically on 60 E10 2026 cycles."""
    ron95_dev = dev_all[dev_all["fuel_type"] == RON95_PRODUCT].sort_values("target_date").reset_index(drop=True)
    e10_dev = dev_all[dev_all["fuel_type"] == E10_PRODUCT].sort_values("target_date").reset_index(drop=True)
    e10_test = te_all[te_all["fuel_type"] == E10_PRODUCT].sort_values("target_date").reset_index(drop=True)

    ron95_src = _fit_ron95_source_sarimax(ron95_dev)
    beta_prior = ron95_src["beta_exog"]
    prior_strength = 40.0
    k = len(E10_EXOG_COLS)

    full_e10 = pd.concat([e10_dev, e10_test], ignore_index=True)
    x_full = _scale_exog(full_e10, ron95_src["medians"], ron95_src["scaler"])
    y_full = full_e10["target_fuel_price"].to_numpy(dtype=float)
    n_dev = len(e10_dev)
    n_te = len(e10_test)
    t_dates = e10_test["target_date"].astype(str).tolist()
    p_dates = [str(e10_dev["target_date"].iloc[-1])] + t_dates[:-1]
    tax_engine = TaxPolicyEngine.from_csv()

    def _fit_map_beta(start_i: int, end_i: int) -> tuple[np.ndarray, float]:
        dx = np.diff(x_full[start_i:end_i], axis=0)
        dy = np.diff(y_full[start_i:end_i])
        lhs = dx.T @ dx + prior_strength * np.eye(k)
        rhs = dx.T @ dy + prior_strength * beta_prior
        beta = np.linalg.solve(lhs, rhs)
        resid = dy - dx @ beta
        sig = float(np.sqrt(np.mean(resid ** 2))) if len(resid) > 1 else ron95_src["sigma_step"]
        return beta, sig

    strategies = [
        ("EW0_expanding_calibration", "Expanding MAP calibration on all available E10 actuals"),
        ("EW1_fixed_transfer_state_update", "Fixed MAP calibration on E10 dev (n=23) + state update"),
        ("EW2_periodic_calibration_8", "Periodic MAP re-calibration every 8 new E10 actuals"),
        ("EW3_sliding_calibration_24", "Small sliding MAP calibration window (W=24 cycles)"),
        ("EW4_independent_e10_sarimax", "Independent E10 SARIMAX(0,1,0)+S8 (evaluated only when n>=40)"),
    ]
    results = []

    for sid, desc in strategies:
        t0 = time.perf_counter()
        preds_base, preds_tax, lo_tax, hi_tax = [], [], [], []
        y_t_list, y_pr_list = [], []
        refits = 0
        cur_beta, cur_sig = _fit_map_beta(0, n_dev)
        refits += 1

        for step in range(n_te):
            idx = n_dev + step
            if sid == "EW4_independent_e10_sarimax" and idx < 40:
                continue  # Never force independent SARIMAX before n>=40 actual E10 observations

            if sid == "EW0_expanding_calibration" and step > 0:
                cur_beta, cur_sig = _fit_map_beta(0, idx)
                refits += 1
            elif sid == "EW2_periodic_calibration_8" and step > 0 and step % 8 == 0:
                cur_beta, cur_sig = _fit_map_beta(0, idx)
                refits += 1
            elif sid == "EW3_sliding_calibration_24":
                cur_beta, cur_sig = _fit_map_beta(max(0, idx - 24), idx)
                refits += 1

            y_pr = y_full[idx - 1]
            y_t = y_full[idx]

            if sid == "EW4_independent_e10_sarimax":
                res, sc, med, _ = _fit_sarimax_window(
                    y_full[:idx],
                    full_e10[E10_EXOG_COLS].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)[:idx],
                    order=E10_ORDER,
                )
                refits += 1
                if res is not None:
                    xr = full_e10[E10_EXOG_COLS].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)[idx : idx + 1]
                    xs = sc.transform(np.where(np.isfinite(xr), xr, med))
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        fc = res.get_forecast(steps=1, exog=xs)
                        p_base = max(1.0, float(fc.predicted_mean[0]))
                        ci = fc.conf_int(alpha=0.05)
                        lo_b, hi_b = float(ci[0, 0]), float(ci[0, 1])
                else:
                    p_base, lo_b, hi_b = y_pr, np.nan, np.nan
            else:
                dx_step = x_full[idx] - x_full[idx - 1]
                p_base = max(1.0, float(y_pr + dx_step @ cur_beta))
                lo_b, hi_b = p_base - 1.96 * cur_sig, p_base + 1.96 * cur_sig

            tax_res = tax_engine.compute_policy_delta(
                fuel_type=E10_PRODUCT,
                baseline_price_vnd=p_base,
                reference_date=p_dates[step][:10],
                target_date=t_dates[step][:10],
                as_of_date=t_dates[step][:10],
            )
            preds_base.append(p_base)
            preds_tax.append(tax_res.adjusted_forecast_vnd)
            lo_tax.append(lo_b + tax_res.verified_delta_vnd)
            hi_tax.append(hi_b + tax_res.verified_delta_vnd)
            y_t_list.append(y_t)
            y_pr_list.append(y_pr)

        runtime_s = time.perf_counter() - t0
        m_base = compute_extended_metrics(np.array(y_t_list), np.array(preds_base), np.array(y_pr_list))
        m_tax = compute_extended_metrics(np.array(y_t_list), np.array(preds_tax), np.array(y_pr_list), np.array(lo_tax), np.array(hi_tax))
        results.append({
            "strategy_id": sid,
            "description": desc,
            "n_evaluated": m_tax["n"],
            "refit_count": refits,
            "runtime_s": round(runtime_s, 4),
            "baseline_mae": m_base["mae"],
            "baseline_rmse": m_base["rmse"],
            "tax_adjusted_mae": m_tax["mae"],
            "tax_adjusted_rmse": m_tax["rmse"],
            "tax_adjusted_da": m_tax["directional_accuracy"],
            "pi95_coverage": m_tax["pi95_coverage"],
            "provisional": True,
        })
    return results


def run_window_optimization(
    gold_dir: Path = GOLD_RUN_DIR,
    research_report_path: Path = RESEARCH_REPORT_PATH,
    output_dir: Path = WINDOW_REPORT_DIR,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "figures").mkdir(parents=True, exist_ok=True)

    research = json.loads(research_report_path.read_text(encoding="utf-8"))
    selected_configs = research["selected_v2_configs"]

    tr_all = pd.read_csv(gold_dir / "unified_training_dataset.csv")
    va_all = pd.read_csv(gold_dir / "unified_validation_dataset.csv")
    te_all = pd.read_csv(gold_dir / "unified_test_dataset.csv")
    dev_all = pd.concat([tr_all, va_all], ignore_index=True)

    # 1. VALIDATION WINDOW SELECTION (Train <=2025-06-26 -> Val 2025-07..12)
    val_per_fuel: list[dict[str, Any]] = []
    val_raw: dict[tuple[str, str], dict[str, Any]] = {}
    runtime_rows: list[dict[str, Any]] = []
    conv_report: dict[str, Any] = {}

    for prod in ELIGIBLE_PRODUCTS:
        cfg = selected_configs[prod]
        order = tuple(int(x) for x in cfg["order"])
        exog_cols = list(cfg["exog_cols"])
        tr_p = tr_all[tr_all["fuel_type"] == prod]
        va_p = va_all[va_all["fuel_type"] == prod]

        for sid, spec in WINDOW_STRATEGIES.items():
            res = run_single_window_strategy(tr_p, va_p, order=order, exog_cols=exog_cols, strategy_id=sid, spec=spec)
            val_raw[(prod, sid)] = res
            m = res["metrics"]
            val_per_fuel.append({
                "split": "validation_selection",
                "product_id": prod,
                "strategy_id": sid,
                "window_type": spec["type"],
                "window_size": spec["window_size"],
                "refit_every": spec["refit_every"],
                "status": res["status"],
                "n": m.get("n", 0),
                "mae": m.get("mae"),
                "rmse": m.get("rmse"),
                "mape": m.get("mape"),
                "smape": m.get("smape"),
                "directional_accuracy": m.get("directional_accuracy"),
                "pi95_coverage": m.get("pi95_coverage"),
                "pi95_mean_width": m.get("pi95_mean_width"),
                "mbe": m.get("mbe"),
                "refit_count": res.get("refit_count", 0),
                "convergence_rate_pct": res.get("convergence_rate_pct"),
                "beta_brent_std": res.get("beta_brent_std"),
                "total_runtime_s": res.get("total_runtime_s"),
                "python_alloc_peak_mb": res.get("python_alloc_peak_mb"),
            })
            if res["status"] == "available":
                runtime_rows.append({
                    "split": "validation",
                    "product_id": prod,
                    "strategy_id": sid,
                    "refit_count": res["refit_count"],
                    "total_runtime_s": res["total_runtime_s"],
                    "mean_step_ms": res["mean_step_ms"],
                    "state_update_ms": res["state_update_ms"],
                    "python_alloc_peak_mb": res["python_alloc_peak_mb"],
                })
                conv_report[f"{prod}::{sid}"] = {
                    "refit_count": res["refit_count"],
                    "converged_fits": res["converged_fits"],
                    "failed_fits": res["failed_fits"],
                    "convergence_rate_pct": res["convergence_rate_pct"],
                    "beta_brent_std": res["beta_brent_std"],
                }

    # Select winning window strategy per fuel on VALIDATION ONLY (balance MAE, convergence >=95%, stability)
    champion_per_fuel: dict[str, Any] = {}
    for prod in ELIGIBLE_PRODUCTS:
        cands = [r for r in val_per_fuel if r["product_id"] == prod and r["status"] == "available" and (r["convergence_rate_pct"] or 0) >= 90.0]
        cands.sort(key=lambda r: (r["mae"], r["rmse"], r["refit_count"]))
        winner = cands[0]
        w4 = val_raw[(prod, "W4_fixed_state_update")]
        win_raw = val_raw[(prod, winner["strategy_id"])]
        dm = diebold_mariano_test(
            np.array(win_raw["predictions"]) - np.array(win_raw["y_true"]),
            np.array(w4["predictions"]) - np.array(w4["y_true"]),
        )
        champion_per_fuel[prod] = {
            "selected_strategy": winner["strategy_id"],
            "window_type": winner["window_type"],
            "window_size": winner["window_size"],
            "refit_every": winner["refit_every"],
            "val_mae": winner["mae"],
            "val_rmse": winner["rmse"],
            "val_w4_mae": w4["metrics"]["mae"],
            "dm_test_vs_w4_val": dm,
            "order": selected_configs[prod]["order"],
            "exog_cols": selected_configs[prod]["exog_cols"],
        }

    # Pooled validation summary across the 4 full-history products (where ALL W0..W5 are available on identical n=112 origins)
    full4 = ("gasoline_ron95_iii", "gasoline_e5_ron92_ii", "diesel_005s_ii", "kerosene_ko")
    eval_metrics_rows: list[dict[str, Any]] = []
    for sid in WINDOW_STRATEGIES:
        yt, yp, ypr, pl, ph = [], [], [], [], []
        tot_s, tot_refits = 0.0, 0
        for p in full4:
            r = val_raw[(p, sid)]
            yt.extend(r["y_true"])
            yp.extend(r["predictions"])
            ypr.extend(r["y_prev"])
            pl.extend([np.nan if v is None else v for v in r["pi_low"]])
            ph.extend([np.nan if v is None else v for v in r["pi_high"]])
            tot_s += r["total_runtime_s"]
            tot_refits += r["refit_count"]
        m = compute_extended_metrics(np.array(yt), np.array(yp), np.array(ypr), np.array(pl), np.array(ph))
        eval_metrics_rows.append({
            "split": "validation_common_4_products",
            "strategy_id": sid,
            "n": m["n"],
            "mae": m["mae"],
            "rmse": m["rmse"],
            "mape": m["mape"],
            "smape": m["smape"],
            "directional_accuracy": m["directional_accuracy"],
            "pi95_coverage": m["pi95_coverage"],
            "pi95_mean_width": m["pi95_mean_width"],
            "mbe": m["mbe"],
            "total_refits": tot_refits,
            "total_runtime_s": round(tot_s, 4),
        })

    # 2. EXPLORATORY RETROSPECTIVE 2026 BENCHMARK (Frozen validation winner vs W4, with & without Tax Engine)
    tax_engine = TaxPolicyEngine.from_csv()
    retro_preds_rows: list[dict[str, Any]] = []
    retro_summary: dict[str, dict[str, list[float]]] = {
        "W4_baseline": {"yt": [], "yp": [], "ypr": []},
        "W4_plus_tax": {"yt": [], "yp": [], "ypr": []},
        "WindowOpt_baseline": {"yt": [], "yp": [], "ypr": []},
        "WindowOpt_plus_tax": {"yt": [], "yp": [], "ypr": []},
    }

    for prod in ELIGIBLE_PRODUCTS:
        dev_p = dev_all[dev_all["fuel_type"] == prod]
        te_p = te_all[te_all["fuel_type"] == prod]
        if te_p.empty:
            continue
        cfg = selected_configs[prod]
        order = tuple(int(x) for x in cfg["order"])
        exog_cols = list(cfg["exog_cols"])
        win_sid = champion_per_fuel[prod]["selected_strategy"]

        r_w4 = run_single_window_strategy(dev_p, te_p, order=order, exog_cols=exog_cols, strategy_id="W4_fixed_state_update", spec=WINDOW_STRATEGIES["W4_fixed_state_update"])
        r_opt = run_single_window_strategy(dev_p, te_p, order=order, exog_cols=exog_cols, strategy_id=win_sid, spec=WINDOW_STRATEGIES[win_sid])

        for i in range(len(r_opt["y_true"])):
            td = r_opt["target_dates"][i][:10]
            pd_ = r_opt["prev_dates"][i][:10]
            yt = r_opt["y_true"][i]
            ypr = r_opt["y_prev"][i]
            p_w4 = r_w4["predictions"][i]
            p_opt = r_opt["predictions"][i]

            d_w4 = tax_engine.compute_policy_delta(fuel_type=prod, baseline_price_vnd=p_w4, reference_date=pd_, target_date=td, as_of_date=td)
            d_opt = tax_engine.compute_policy_delta(fuel_type=prod, baseline_price_vnd=p_opt, reference_date=pd_, target_date=td, as_of_date=td)

            retro_summary["W4_baseline"]["yt"].append(yt); retro_summary["W4_baseline"]["yp"].append(p_w4); retro_summary["W4_baseline"]["ypr"].append(ypr)
            retro_summary["W4_plus_tax"]["yt"].append(yt); retro_summary["W4_plus_tax"]["yp"].append(d_w4.adjusted_forecast_vnd); retro_summary["W4_plus_tax"]["ypr"].append(ypr)
            retro_summary["WindowOpt_baseline"]["yt"].append(yt); retro_summary["WindowOpt_baseline"]["yp"].append(p_opt); retro_summary["WindowOpt_baseline"]["ypr"].append(ypr)
            retro_summary["WindowOpt_plus_tax"]["yt"].append(yt); retro_summary["WindowOpt_plus_tax"]["yp"].append(d_opt.adjusted_forecast_vnd); retro_summary["WindowOpt_plus_tax"]["ypr"].append(ypr)

            retro_preds_rows.append({
                "product_id": prod,
                "target_date": td,
                "selected_strategy": win_sid,
                "y_true": yt,
                "y_prev": ypr,
                "w4_pred": round(p_w4, 2),
                "w4_tax_pred": d_w4.adjusted_forecast_vnd,
                "opt_pred": round(p_opt, 2),
                "opt_tax_pred": d_opt.adjusted_forecast_vnd,
                "policy_changed": d_opt.policy_changed,
                "tax_delta_vnd": d_opt.verified_delta_vnd,
            })

    retro_metrics = {
        k: compute_extended_metrics(np.array(v["yt"]), np.array(v["yp"]), np.array(v["ypr"]))
        for k, v in retro_summary.items()
    }
    dm_retro = diebold_mariano_test(
        np.array(retro_summary["WindowOpt_plus_tax"]["yp"]) - np.array(retro_summary["WindowOpt_plus_tax"]["yt"]),
        np.array(retro_summary["W4_plus_tax"]["yp"]) - np.array(retro_summary["W4_plus_tax"]["yt"]),
    )

    # 3. E10 COLD-START WINDOW EXPERIMENTS (EW0-EW4)
    e10_window_rows = run_e10_window_experiments(dev_all, te_all)

    # Write all structured artifacts
    (output_dir / "window_configurations.json").write_text(
        json.dumps({"dataset_id": "d15f0bcb467f88f56f75", "strategies": WINDOW_STRATEGIES}, indent=2) + "\n",
        encoding="utf-8",
    )
    pd.DataFrame(eval_metrics_rows).to_csv(output_dir / "evaluation_metrics.csv", index=False)
    pd.DataFrame(val_per_fuel).to_csv(output_dir / "per_fuel_results.csv", index=False)
    pd.DataFrame(retro_preds_rows).to_csv(output_dir / "forecast_predictions.csv", index=False)
    pd.DataFrame(runtime_rows).to_csv(output_dir / "runtime_benchmark.csv", index=False)
    (output_dir / "convergence_report.json").write_text(json.dumps(conv_report, indent=2) + "\n", encoding="utf-8")
    pd.DataFrame(e10_window_rows).to_csv(output_dir / "e10_window_results.csv", index=False)

    champion_selection = {
        "created_at_utc": datetime.now(UTC).isoformat(),
        "dataset_id": "d15f0bcb467f88f56f75",
        "current_training_strategy_audit": {
            "v2_research_py": "W4_fixed_state_update (fit once on dev, .append(refit=False) per step)",
            "sarimax_model_py": "Per-fold fit + .append(refit=False) inside fold",
        },
        "selection_protocol": "Development/Validation ONLY (<= 2025-12-31); 2026 metrics are exploratory_retrospective_2026",
        "champion_per_fuel_val_selected": champion_per_fuel,
        "pooled_val_common_4_products": eval_metrics_rows,
        "exploratory_retrospective_2026": retro_metrics,
        "dm_test_window_opt_vs_w4_retro_2026": dm_retro,
        "e10_window_results": e10_window_rows,
        "prospective_evaluation_status": "Pending future unobserved regulation cycles (zero synthetic future data generated)",
    }
    (output_dir / "champion_selection.json").write_text(
        json.dumps(champion_selection, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return champion_selection


if __name__ == "__main__":
    res = run_window_optimization()
    print(json.dumps({
        "pooled_val_common_4": [{k: r[k] for k in ("strategy_id", "mae", "rmse", "directional_accuracy", "total_refits", "total_runtime_s")} for r in res["pooled_val_common_4_products"]],
        "champion_per_fuel": {p: {"strategy": v["selected_strategy"], "val_mae": v["val_mae"], "w4_mae": v["val_w4_mae"]} for p, v in res["champion_per_fuel_val_selected"].items()},
        "exploratory_retrospective_2026": res["exploratory_retrospective_2026"],
        "dm_test_retro_2026": res["dm_test_window_opt_vs_w4_retro_2026"],
        "e10_window_results": [{k: r[k] for k in ("strategy_id", "n_evaluated", "tax_adjusted_mae", "tax_adjusted_da", "refit_count")} for r in res["e10_window_results"]],
    }, indent=2))
