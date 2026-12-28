"""PetroTwin V2 SARIMAX-Only Diagnostics, S0-S8 Ablation, Bounded Tuning & Locked 2026 Evaluation.

Scientific integrity invariants:
- Diagnostics (ADF, KPSS), S0-S8 feature ablation, and (p,d,q) hyperparameter search use
  EXCLUSIVELY Gold train (<= 2025-06-26) and validation (2025-07-01..2025-12-31) splits.
- Locked 2026 test split (2026-01-08..2026-12-24) is evaluated ONCE after freezing winning
  per-product SARIMAX configurations.
- Naive persistence is used strictly as a statistical benchmark (never deployed).
- Short-history products (e.g. gasoline_e10_ron95_iii with 0 train rows) are NEVER backfilled
  by renaming RON95 history.
"""

from __future__ import annotations

import json
import math
import time
import warnings
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from statsmodels.tsa.stattools import adfuller, kpss
from statsmodels.tsa.statespace.sarimax import SARIMAX

from petrotwin.tax_engine import TaxPolicyEngine

GOLD_RUN_DIR = Path("data/processed/unified/runs/d15f0bcb467f88f56f75")
REPORTS_DIR = Path("reports/v2_sarimax")

ELIGIBLE_PRODUCTS = (
    "gasoline_ron95_iii",
    "gasoline_e5_ron92_ii",
    "diesel_005s_ii",
    "kerosene_ko",
    "diesel_0001s_v",
)

ABLATION_SETS: dict[str, list[str]] = {
    "S0": [],
    "S1": ["brent_price"],
    "S2": ["wti_price"],
    "S3": ["usd_vnd"],
    "S4": ["brent_price", "usd_vnd"],
    "S5": ["wti_price", "usd_vnd"],
    "S6": ["brent_price", "wti_price"],
    "S7": ["brent_price", "wti_price", "usd_vnd"],
    "S8": ["brent_price", "usd_vnd", "brent_wti_spread", "brent_pct_change_safe", "brent_volatility_7d"],
}

BOUNDED_ORDERS: tuple[tuple[int, int, int], ...] = (
    (0, 1, 0),
    (1, 1, 0),
    (0, 1, 1),
    (1, 1, 1),
    (2, 1, 0),
    (0, 1, 2),
    (1, 0, 0),
    (1, 0, 1),
)

CHAMPION_V1_ORDER = (1, 1, 0)
CHAMPION_V1_EXOG = ["brent_price", "usd_vnd"]


def compute_metrics(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    y_prev: np.ndarray,
    pi_low: np.ndarray | None = None,
    pi_high: np.ndarray | None = None,
) -> dict[str, Any]:
    n = int(len(y_true))
    if n == 0:
        return {"n": 0, "mae": None, "rmse": None, "mape": None, "smape": None, "directional_accuracy": None, "pi95_coverage": None}
    err = y_pred - y_true
    abs_err = np.abs(err)
    mae = float(np.mean(abs_err))
    rmse = float(np.sqrt(np.mean(err ** 2)))
    mape = float(np.mean(abs_err / np.maximum(np.abs(y_true), 1e-9)) * 100.0)
    smape = float(np.mean(2.0 * abs_err / np.maximum(np.abs(y_true) + np.abs(y_pred), 1e-9)) * 100.0)
    actual_dir = np.sign(y_true - y_prev)
    pred_dir = np.sign(y_pred - y_prev)
    da = float(np.mean(actual_dir == pred_dir) * 100.0)
    pi_cov = None
    if pi_low is not None and pi_high is not None:
        valid = np.isfinite(pi_low) & np.isfinite(pi_high)
        if valid.any():
            pi_cov = float(np.mean((y_true[valid] >= pi_low[valid]) & (y_true[valid] <= pi_high[valid])) * 100.0)
    return {
        "n": n,
        "mae": round(mae, 2),
        "rmse": round(rmse, 2),
        "mape": round(mape, 4),
        "smape": round(smape, 4),
        "directional_accuracy": round(da, 2),
        "pi95_coverage": round(pi_cov, 2) if pi_cov is not None else None,
    }


def _prep_exog(
    train_df: pd.DataFrame,
    eval_df: pd.DataFrame,
    exog_cols: list[str],
) -> tuple[np.ndarray | None, np.ndarray | None]:
    if not exog_cols:
        return None, None
    tr_x = train_df[exog_cols].apply(pd.to_numeric, errors="coerce").copy()
    ev_x = eval_df[exog_cols].apply(pd.to_numeric, errors="coerce").copy()
    medians = tr_x.median().fillna(0.0)
    tr_x = tr_x.fillna(medians)
    ev_x = ev_x.fillna(medians)
    scaler = StandardScaler()
    tr_scaled = scaler.fit_transform(tr_x.to_numpy(dtype=float))
    ev_scaled = scaler.transform(ev_x.to_numpy(dtype=float))
    return tr_scaled, ev_scaled


def walk_forward_sarimax(
    train_df: pd.DataFrame,
    eval_df: pd.DataFrame,
    *,
    order: tuple[int, int, int],
    exog_cols: list[str],
    maxiter: int = 120,
) -> dict[str, Any]:
    """Fit SARIMAX on train_df, then perform one-step-ahead walk-forward forecast over eval_df
    using state-space filtering (.append() with refit=False) so zero future leakage occurs."""
    t0 = time.perf_counter()
    tr = train_df.sort_values("target_date").reset_index(drop=True)
    ev = eval_df.sort_values("target_date").reset_index(drop=True)

    y_tr = tr["target_fuel_price"].to_numpy(dtype=float)
    y_ev = ev["target_fuel_price"].to_numpy(dtype=float)
    y_prev = np.concatenate([[y_tr[-1]], y_ev[:-1]])

    tr_exog, ev_exog = _prep_exog(tr, ev, exog_cols)

    converged = True
    aic = None
    bic = None
    preds = []
    lows = []
    highs = []
    fallback_count = 0

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            model = SARIMAX(
                endog=y_tr,
                exog=tr_exog,
                order=order,
                seasonal_order=(0, 0, 0, 0),
                trend="c" if order[1] == 0 else None,
                enforce_stationarity=False,
                enforce_invertibility=False,
            )
            res = model.fit(disp=False, maxiter=maxiter)
            converged = bool(res.mle_retvals.get("converged", True))
            aic = float(res.aic) if np.isfinite(res.aic) else None
            bic = float(res.bic) if np.isfinite(res.bic) else None
        except Exception:
            converged = False
            res = None

        fit_time_s = time.perf_counter() - t0
        t_inf0 = time.perf_counter()

        cur_res = res
        for i in range(len(ev)):
            if cur_res is None:
                preds.append(float(y_prev[i]))
                lows.append(np.nan)
                highs.append(np.nan)
                fallback_count += 1
                continue
            step_exog = ev_exog[i : i + 1] if ev_exog is not None else None
            try:
                fc = cur_res.get_forecast(steps=1, exog=step_exog)
                yhat = float(fc.predicted_mean[0])
                ci = fc.conf_int(alpha=0.05)
                lo, hi = float(ci[0, 0]), float(ci[0, 1])
                if not (np.isfinite(yhat) and yhat > 0):
                    raise ValueError("Non-positive forecast")
                preds.append(yhat)
                lows.append(lo)
                highs.append(hi)
                # Update state-space filter with observed actual AFTER forecasting step i (no refit)
                cur_res = cur_res.append(endog=np.array([y_ev[i]]), exog=step_exog, refit=False)
            except Exception:
                preds.append(float(y_prev[i]))
                lows.append(np.nan)
                highs.append(np.nan)
                fallback_count += 1

        inf_ms = (time.perf_counter() - t_inf0) * 1000.0 / max(len(ev), 1)

    y_pred = np.array(preds, dtype=float)
    pi_low = np.array(lows, dtype=float)
    pi_high = np.array(highs, dtype=float)
    metrics = compute_metrics(y_ev, y_pred, y_prev, pi_low, pi_high)

    return {
        "order": list(order),
        "exog_cols": exog_cols,
        "converged": converged,
        "aic": round(aic, 2) if aic is not None else None,
        "bic": round(bic, 2) if bic is not None else None,
        "fallback_count": fallback_count,
        "fit_time_s": round(fit_time_s, 4),
        "inference_ms_per_step": round(inf_ms, 3),
        "metrics": metrics,
        "predictions": y_pred.tolist(),
        "y_true": y_ev.tolist(),
        "y_prev": y_prev.tolist(),
        "pi_low": [None if not np.isfinite(v) else round(float(v), 2) for v in pi_low],
        "pi_high": [None if not np.isfinite(v) else round(float(v), 2) for v in pi_high],
        "target_dates": ev["target_date"].astype(str).tolist(),
        "prev_dates": [str(tr["target_date"].iloc[-1])] + ev["target_date"].astype(str).iloc[:-1].tolist(),
    }


def run_train_only_diagnostics(train_df: pd.DataFrame) -> dict[str, Any]:
    """Run ADF and KPSS stationarity diagnostics strictly on the training split."""
    diagnostics: dict[str, Any] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for prod in ELIGIBLE_PRODUCTS:
            sub = train_df[train_df["fuel_type"] == prod].sort_values("target_date")
            y = sub["target_fuel_price"].to_numpy(dtype=float)
            dates = pd.to_datetime(sub["target_date"])
            gaps = dates.diff().dropna().dt.days
            adf0 = adfuller(y)
            adf1 = adfuller(np.diff(y))
            kpss0 = kpss(y, regression="c", nlags="auto")
            kpss1 = kpss(np.diff(y), regression="c", nlags="auto")
            corr_bw = float(sub[["brent_price", "wti_price"]].dropna().corr().iloc[0, 1])
            diagnostics[prod] = {
                "train_n": len(sub),
                "train_range": [str(sub["target_date"].iloc[0]), str(sub["target_date"].iloc[-1])],
                "gap_days_min_med_max": [int(gaps.min()), float(gaps.median()), int(gaps.max())],
                "adf_d0": {"stat": round(float(adf0[0]), 4), "pvalue": round(float(adf0[1]), 6)},
                "adf_d1": {"stat": round(float(adf1[0]), 4), "pvalue": round(float(adf1[1]), 8)},
                "kpss_d0": {"stat": round(float(kpss0[0]), 4), "pvalue": round(float(kpss0[1]), 4)},
                "kpss_d1": {"stat": round(float(kpss1[0]), 4), "pvalue": round(float(kpss1[1]), 4)},
                "brent_wti_corr_train": round(corr_bw, 6),
            }
    return diagnostics


def run_v2_research(
    gold_dir: Path = GOLD_RUN_DIR,
    output_dir: Path = REPORTS_DIR,
) -> dict[str, Any]:
    """Execute full PetroTwin V2 SARIMAX research pipeline and write reports."""
    output_dir.mkdir(parents=True, exist_ok=True)
    tr_all = pd.read_csv(gold_dir / "unified_training_dataset.csv")
    va_all = pd.read_csv(gold_dir / "unified_validation_dataset.csv")
    te_all = pd.read_csv(gold_dir / "unified_test_dataset.csv")
    dev_all = pd.concat([tr_all, va_all], ignore_index=True)

    # 1. Train-only diagnostics
    diagnostics = run_train_only_diagnostics(tr_all)

    # 2. S0-S8 Market Feature Ablation on Train -> Val (order fixed to (1,1,0) for fair feature comparison)
    ablation_per_product: dict[str, dict[str, Any]] = {}
    ablation_pooled: dict[str, Any] = {}
    for sid, cols in ABLATION_SETS.items():
        y_t_all, y_p_all, y_pr_all = [], [], []
        ablation_per_product[sid] = {}
        for prod in ELIGIBLE_PRODUCTS:
            r = walk_forward_sarimax(
                tr_all[tr_all["fuel_type"] == prod],
                va_all[va_all["fuel_type"] == prod],
                order=(1, 1, 0),
                exog_cols=cols,
            )
            ablation_per_product[sid][prod] = {
                "metrics": r["metrics"],
                "aic": r["aic"],
                "converged": r["converged"],
            }
            y_t_all.extend(r["y_true"])
            y_p_all.extend(r["predictions"])
            y_pr_all.extend(r["y_prev"])
        ablation_pooled[sid] = {
            "exog_cols": cols,
            "pooled_val_metrics": compute_metrics(np.array(y_t_all), np.array(y_p_all), np.array(y_pr_all)),
        }

    # 3. Per-product Bounded Hyperparameter Search across top 3 ablation sets for each product (Train -> Val ONLY)
    selected_configs: dict[str, dict[str, Any]] = {}
    tuning_leaderboard: dict[str, list[dict[str, Any]]] = {}

    for prod in ELIGIBLE_PRODUCTS:
        tr_p = tr_all[tr_all["fuel_type"] == prod]
        va_p = va_all[va_all["fuel_type"] == prod]
        # Rank S0..S8 by validation MAE for this product, search top 3 feature sets + S0 + S4
        ranked_s = sorted(
            ABLATION_SETS.keys(),
            key=lambda s: ablation_per_product[s][prod]["metrics"]["mae"] or 1e9,
        )
        candidate_sets = list(dict.fromkeys([*ranked_s[:3], "S0", "S4"]))
        trials = []
        for sid in candidate_sets:
            cols = ABLATION_SETS[sid]
            for order in BOUNDED_ORDERS:
                r = walk_forward_sarimax(tr_p, va_p, order=order, exog_cols=cols)
                trials.append({
                    "ablation_id": sid,
                    "exog_cols": cols,
                    "order": list(order),
                    "val_mae": r["metrics"]["mae"],
                    "val_rmse": r["metrics"]["rmse"],
                    "val_da": r["metrics"]["directional_accuracy"],
                    "aic": r["aic"],
                    "bic": r["bic"],
                    "converged": r["converged"],
                    "fallback_count": r["fallback_count"],
                })
        # Filter convergent, zero-fallback candidates; rank by val_mae, then val_rmse
        valid_trials = [t for t in trials if t["converged"] and t["fallback_count"] == 0] or trials
        valid_trials.sort(key=lambda t: (t["val_mae"], t["val_rmse"]))
        tuning_leaderboard[prod] = valid_trials[:10]
        selected_configs[prod] = valid_trials[0]

    # 4. ONE-SHOT LOCKED 2026 TEST EVALUATION (Dev = Train+Val -> Test 2026)
    tax_engine = TaxPolicyEngine.from_csv()

    models_test_rows: dict[str, list[dict[str, Any]]] = {
        "naive_persistence": [],
        "sarimax_champion_v1": [],
        "sarimax_v2_optimized": [],
        "sarimax_v2_plus_tax_engine": [],
    }
    timing_summary: dict[str, list[float]] = {
        "sarimax_champion_v1_fit_s": [],
        "sarimax_v2_fit_s": [],
        "sarimax_v2_inf_ms": [],
    }

    for prod in ELIGIBLE_PRODUCTS:
        dev_p = dev_all[dev_all["fuel_type"] == prod]
        te_p = te_all[te_all["fuel_type"] == prod]
        if te_p.empty:
            continue

        # Champion V1 baseline config: (1,1,0) + [brent_price, usd_vnd]
        r_v1 = walk_forward_sarimax(dev_p, te_p, order=CHAMPION_V1_ORDER, exog_cols=CHAMPION_V1_EXOG)
        timing_summary["sarimax_champion_v1_fit_s"].append(r_v1["fit_time_s"])

        # V2 Optimized per-product config frozen from validation
        cfg = selected_configs[prod]
        r_v2 = walk_forward_sarimax(
            dev_p,
            te_p,
            order=tuple(cfg["order"]),
            exog_cols=list(cfg["exog_cols"]),
        )
        timing_summary["sarimax_v2_fit_s"].append(r_v2["fit_time_s"])
        timing_summary["sarimax_v2_inf_ms"].append(r_v2["inference_ms_per_step"])

        for idx in range(len(r_v2["y_true"])):
            t_date = r_v2["target_dates"][idx][:10]
            p_date = r_v2["prev_dates"][idx][:10]
            y_t = r_v2["y_true"][idx]
            y_pr = r_v2["y_prev"][idx]
            v1_pred = r_v1["predictions"][idx]
            v2_pred = r_v2["predictions"][idx]
            pi_lo = r_v2["pi_low"][idx]
            pi_hi = r_v2["pi_high"][idx]

            # Apply Method B Tax Policy Engine (strict point-in-time as_of_date = target_date)
            delta_res = tax_engine.compute_policy_delta(
                fuel_type=prod,
                baseline_price_vnd=v2_pred,
                reference_date=p_date,
                target_date=t_date,
                as_of_date=t_date,
            )
            high_vol = abs(y_t - y_pr) >= 1000.0
            common = {
                "product_id": prod,
                "target_date": t_date,
                "prev_date": p_date,
                "y_true": y_t,
                "y_prev": y_pr,
                "policy_changed": delta_res.policy_changed,
                "tax_delta_vnd": delta_res.verified_delta_vnd,
                "tax_status": delta_res.adjustment_status,
                "high_volatility": high_vol,
            }
            models_test_rows["naive_persistence"].append({**common, "y_pred": y_pr, "pi_low": np.nan, "pi_high": np.nan})
            models_test_rows["sarimax_champion_v1"].append({**common, "y_pred": v1_pred, "pi_low": r_v1["pi_low"][idx] or np.nan, "pi_high": r_v1["pi_high"][idx] or np.nan})
            models_test_rows["sarimax_v2_optimized"].append({**common, "y_pred": v2_pred, "pi_low": pi_lo or np.nan, "pi_high": pi_hi or np.nan})
            models_test_rows["sarimax_v2_plus_tax_engine"].append({**common, "y_pred": delta_res.adjusted_forecast_vnd, "pi_low": (pi_lo + delta_res.verified_delta_vnd) if pi_lo is not None else np.nan, "pi_high": (pi_hi + delta_res.verified_delta_vnd) if pi_hi is not None else np.nan})

    def _summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
        df = pd.DataFrame(rows)
        def _m(sub: pd.DataFrame) -> dict[str, Any]:
            if sub.empty:
                return {"n": 0, "mae": None, "rmse": None}
            return compute_metrics(
                sub["y_true"].to_numpy(dtype=float),
                sub["y_pred"].to_numpy(dtype=float),
                sub["y_prev"].to_numpy(dtype=float),
                sub["pi_low"].to_numpy(dtype=float),
                sub["pi_high"].to_numpy(dtype=float),
            )
        return {
            "overall": _m(df),
            "tax_changed": _m(df[df["policy_changed"]]),
            "tax_unchanged": _m(df[~df["policy_changed"]]),
            "high_volatility": _m(df[df["high_volatility"]]),
            "normal_volatility": _m(df[~df["high_volatility"]]),
            "per_product": {p: _m(df[df["product_id"] == p]) for p in ELIGIBLE_PRODUCTS if (df["product_id"] == p).any()},
        }

    benchmark_2026 = {name: _summarize_rows(rows) for name, rows in models_test_rows.items()}

    # Extract detailed 2026 tax-transition events for audit table
    tax_transitions_2026 = [
        {
            "product_id": r["product_id"],
            "prev_date": r["prev_date"],
            "target_date": r["target_date"],
            "y_prev": r["y_prev"],
            "y_true": r["y_true"],
            "sarimax_v2_pred": round(r["y_pred"] - r["tax_delta_vnd"], 2),
            "tax_delta_vnd": r["tax_delta_vnd"],
            "hybrid_pred": r["y_pred"],
            "tax_status": r["tax_status"],
        }
        for r in models_test_rows["sarimax_v2_plus_tax_engine"]
        if r["policy_changed"]
    ]

    report = {
        "dataset_id": "d15f0bcb467f88f56f75",
        "eligible_products": list(ELIGIBLE_PRODUCTS),
        "excluded_short_history_products": {
            "gasoline_e10_ron95_iii": "0 train rows before 2025-07-01, 23 val rows (< min_train_samples=30); RON95 history NOT renamed.",
            "diesel_0005s_iv": "10 total rows (discontinued).",
            "gasoline_ron95_iv": "10 total rows (discontinued).",
            "fuel_oil_35s": "1 positive row (discontinued).",
        },
        "train_only_diagnostics": diagnostics,
        "ablation_pooled_val": ablation_pooled,
        "ablation_per_product_val": ablation_per_product,
        "selected_v2_configs": selected_configs,
        "tuning_leaderboard_top5": {p: rows[:5] for p, rows in tuning_leaderboard.items()},
        "locked_2026_test_benchmark": benchmark_2026,
        "tax_transitions_2026": tax_transitions_2026,
        "timing": {
            "champion_v1_total_fit_s": round(sum(timing_summary["sarimax_champion_v1_fit_s"]), 4),
            "v2_total_fit_s": round(sum(timing_summary["sarimax_v2_fit_s"]), 4),
            "v2_mean_inference_ms": round(float(np.mean(timing_summary["sarimax_v2_inf_ms"])), 3),
        },
    }

    (output_dir / "v2_research_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return report


if __name__ == "__main__":
    res = run_v2_research()
    print(json.dumps({
        "ablation_pooled_val": {k: v["pooled_val_metrics"] for k, v in res["ablation_pooled_val"].items()},
        "selected_v2_configs": res["selected_v2_configs"],
        "locked_2026_overall": {k: v["overall"] for k, v in res["locked_2026_test_benchmark"].items()},
        "locked_2026_tax_changed": {k: v["tax_changed"] for k, v in res["locked_2026_test_benchmark"].items()},
        "locked_2026_tax_unchanged": {k: v["tax_unchanged"] for k, v in res["locked_2026_test_benchmark"].items()},
        "tax_transitions_count": len(res["tax_transitions_2026"]),
        "timing": res["timing"],
    }, indent=2))
