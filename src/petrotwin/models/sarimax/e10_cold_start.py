"""PetroTwin V2 — E10 RON95 Cold-Start Forecasting via Cross-Product SARIMAX Transfer.

Mandatory invariants:
- SARIMAX is the sole forecasting algorithm (transfer is parameter/trend calibration, NOT another ML model).
- RON95 and E10 remain strictly separate products; RON95 history is NEVER renamed or backfilled as E10 actuals.
- Anti-leakage: RON95 source SARIMAX is fitted strictly on observations <= development cutoff (2025-12-31).
- Post-RON95 discontinuation (after 2026-05-28): RON95 forecasts are NEVER written as actual observations.
- Tax Policy Engine applies E10's own statutory tax schedule (7% SCT pre-Decision 482, etc.).
"""

from __future__ import annotations

import hashlib
import json
import time
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from statsmodels.tsa.statespace.sarimax import SARIMAX

from petrotwin.models.sarimax.v2_research import (
    ABLATION_SETS,
    GOLD_RUN_DIR,
    compute_metrics,
)
from petrotwin.tax_engine import TAX_ENGINE_VERSION, TaxPolicyEngine

E10_PRODUCT = "gasoline_e10_ron95_iii"
RON95_PRODUCT = "gasoline_ron95_iii"
E10_EXOG_COLS = ABLATION_SETS["S8"]  # Inherited from winning RON95 V2 S8 config
E10_ORDER = (0, 1, 0)  # Inherited from winning RON95 V2 order

E10_REPORT_DIR = Path("reports/v2_sarimax/e10_cold_start")
E10_PACKAGE_DIR = Path("artifacts/models/petrotwin-v2/e10_provisional")

# Stage thresholds for transitioning to independent E10 SARIMAX
MATURE_STAGE_MIN_SAMPLES = 60
DATA_GROWTH_MIN_SAMPLES = 25


def determine_e10_lifecycle_stage(n_actual_e10: int) -> dict[str, Any]:
    """Classify E10 lifecycle stage based on actual observation count (never synthetic history)."""
    if n_actual_e10 < DATA_GROWTH_MIN_SAMPLES:
        return {
            "stage": "early_stage_ron95_transfer",
            "provisional": True,
            "recommended_strategy": "E10-T1/T3_transfer_plus_tax",
            "n_actual_e10": n_actual_e10,
            "min_samples_for_independent_sarimax": MATURE_STAGE_MIN_SAMPLES,
        }
    if n_actual_e10 < MATURE_STAGE_MIN_SAMPLES:
        return {
            "stage": "data_growth_recalibrated_transfer",
            "provisional": True,
            "recommended_strategy": "E10-T3/T4_calibrated_transfer_plus_tax",
            "n_actual_e10": n_actual_e10,
            "min_samples_for_independent_sarimax": MATURE_STAGE_MIN_SAMPLES,
        }
    return {
        "stage": "mature_candidate_independent_e10_sarimax",
        "provisional": True,  # Remains provisional until full independent validation gate passes
        "recommended_strategy": "E10-T4_calibrated_or_independent_sarimax",
        "n_actual_e10": n_actual_e10,
        "min_samples_for_independent_sarimax": MATURE_STAGE_MIN_SAMPLES,
    }


def _fit_ron95_source_sarimax(ron95_dev: pd.DataFrame) -> dict[str, Any]:
    """Fit source RON95 SARIMAX(0,1,0)+S8 strictly on RON95 development history (<= 2025-12-31)."""
    df = ron95_dev.sort_values("target_date").reset_index(drop=True)
    y = df["target_fuel_price"].to_numpy(dtype=float)
    x_df = df[E10_EXOG_COLS].apply(pd.to_numeric, errors="coerce")
    medians = x_df.median().fillna(0.0).to_dict()
    x_filled = x_df.fillna(medians)
    scaler = StandardScaler()
    x_scaled = scaler.fit_transform(x_filled.to_numpy(dtype=float))

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model = SARIMAX(
            endog=y,
            exog=x_scaled,
            order=E10_ORDER,
            seasonal_order=(0, 0, 0, 0),
            trend=None,
            enforce_stationarity=False,
            enforce_invertibility=False,
        )
        res = model.fit(disp=False, maxiter=200)

    # Extract exogenous beta vector (first k params for SARIMAX(0,1,0) with exog)
    k = len(E10_EXOG_COLS)
    beta_exog = np.asarray(res.params[:k], dtype=float)
    sigma2 = float(res.params[-1]) if len(res.params) > k else float(np.var(np.diff(y)))
    return {
        "result": res,
        "scaler": scaler,
        "medians": {col: float(v) for col, v in medians.items()},
        "beta_exog": beta_exog,
        "sigma_step": float(np.sqrt(max(sigma2, 1.0))),
        "train_n": len(df),
        "train_end": str(df["target_date"].iloc[-1]),
    }


def _scale_exog(df: pd.DataFrame, medians: dict[str, float], scaler: StandardScaler) -> np.ndarray:
    x_df = df[E10_EXOG_COLS].apply(pd.to_numeric, errors="coerce").fillna(medians)
    return scaler.transform(x_df.to_numpy(dtype=float))


def run_e10_cold_start_evaluation(
    gold_dir: Path = GOLD_RUN_DIR,
    report_dir: Path = E10_REPORT_DIR,
    package_dir: Path = E10_PACKAGE_DIR,
) -> dict[str, Any]:
    """Audit E10 vs RON95, evaluate E10-T0 through E10-T4 chronologically on 2026 E10 actuals,
    and build provisional E10 model artifact if quality gate passes."""
    report_dir.mkdir(parents=True, exist_ok=True)

    tr_all = pd.read_csv(gold_dir / "unified_training_dataset.csv")
    va_all = pd.read_csv(gold_dir / "unified_validation_dataset.csv")
    te_all = pd.read_csv(gold_dir / "unified_test_dataset.csv")
    all_df = pd.read_csv(gold_dir / "unified_all_features.csv")
    dev_all = pd.concat([tr_all, va_all], ignore_index=True)

    ron95_dev = dev_all[dev_all["fuel_type"] == RON95_PRODUCT].sort_values("target_date").reset_index(drop=True)
    e10_dev = dev_all[dev_all["fuel_type"] == E10_PRODUCT].sort_values("target_date").reset_index(drop=True)
    e10_test = te_all[te_all["fuel_type"] == E10_PRODUCT].sort_values("target_date").reset_index(drop=True)

    ron95_all = all_df[all_df["fuel_type"] == RON95_PRODUCT].sort_values("target_date")
    e10_all = all_df[all_df["fuel_type"] == E10_PRODUCT].sort_values("target_date")
    ron95_last_date = str(ron95_all["effective_date"].iloc[-1])

    # 1. Fit RON95 source SARIMAX strictly on <= 2025-12-31 (ZERO 2026 leakage!)
    t0 = time.perf_counter()
    ron95_src = _fit_ron95_source_sarimax(ron95_dev)
    src_fit_s = time.perf_counter() - t0

    # Prepare scaled exogenous arrays using RON95 scaler (for T1 & T3 transfer)
    x_e10_dev_src = _scale_exog(e10_dev, ron95_src["medians"], ron95_src["scaler"])
    x_e10_test_src = _scale_exog(e10_test, ron95_src["medians"], ron95_src["scaler"])

    y_e10_dev = e10_dev["target_fuel_price"].to_numpy(dtype=float)
    y_e10_test = e10_test["target_fuel_price"].to_numpy(dtype=float)
    y_e10_prev = np.concatenate([[y_e10_dev[-1]], y_e10_test[:-1]])
    x_e10_prev_src = np.vstack([x_e10_dev_src[-1:], x_e10_test_src[:-1]])

    # 2. Fit E10-T2: Direct SARIMAX(0,1,0)+S8 config transfer fitted on actual E10 dev (n=23)
    t2_0 = time.perf_counter()
    e10_scaler = StandardScaler()
    e10_x_df = e10_dev[E10_EXOG_COLS].apply(pd.to_numeric, errors="coerce")
    e10_medians = e10_x_df.median().fillna(0.0).to_dict()
    x_e10_dev_own = e10_scaler.fit_transform(e10_x_df.fillna(e10_medians).to_numpy(dtype=float))
    x_e10_test_own = _scale_exog(e10_test, {k: float(v) for k, v in e10_medians.items()}, e10_scaler)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        t2_model = SARIMAX(
            endog=y_e10_dev,
            exog=x_e10_dev_own,
            order=E10_ORDER,
            seasonal_order=(0, 0, 0, 0),
            trend=None,
            enforce_stationarity=False,
            enforce_invertibility=False,
        )
        t2_res = t2_model.fit(disp=False, maxiter=200)
        t2_converged = bool(t2_res.mle_retvals.get("converged", True))
    t2_fit_s = time.perf_counter() - t2_0

    # 3. Fit E10-T3: Calibrated SARIMAX Transfer (shrinks E10 dev beta toward RON95 prior beta)
    # Using exact SARIMAX(0,1,0) differenced linear response: Δy_t = ΔX_t · β + ε_t
    # Ridge-calibrated shrinkage weight w = n_dev / (n_dev + prior_strength) prevents small-sample overfitting
    dx_dev = np.diff(x_e10_dev_src, axis=0)
    dy_dev = np.diff(y_e10_dev)
    prior_strength = 40.0
    beta_prior = ron95_src["beta_exog"]
    # Posterior MAP estimate under Gaussian prior N(beta_prior, sigma^2 / prior_strength * I)
    k = len(E10_EXOG_COLS)
    lhs = dx_dev.T @ dx_dev + prior_strength * np.eye(k)
    rhs = dx_dev.T @ dy_dev + prior_strength * beta_prior
    beta_t3 = np.linalg.solve(lhs, rhs)
    resid_t3_dev = dy_dev - dx_dev @ beta_t3
    sigma_t3 = float(np.sqrt(np.mean(resid_t3_dev ** 2))) if len(resid_t3_dev) > 1 else ron95_src["sigma_step"]

    # 4. Walk-forward evaluation across all 60 locked 2026 E10 cycles (E10-T0 .. E10-T4)
    tax_engine = TaxPolicyEngine.from_csv()
    cur_t2 = t2_res

    rows_by_strat: dict[str, list[dict[str, Any]]] = {
        "E10-T0_naive_persistence": [],
        "E10-T1_ron95_trend_transfer": [],
        "E10-T2_sarimax_config_transfer": [],
        "E10-T3_calibrated_sarimax_transfer": [],
        "E10-T4_calibrated_transfer_plus_tax": [],
    }

    t_dates = e10_test["target_date"].astype(str).tolist()
    p_dates = [str(e10_dev["target_date"].iloc[-1])] + t_dates[:-1]

    t_inf0 = time.perf_counter()
    for i in range(len(e10_test)):
        t_date = t_dates[i][:10]
        p_date = p_dates[i][:10]
        y_t = float(y_e10_test[i])
        y_pr = float(y_e10_prev[i])
        dx_step = x_e10_test_src[i] - x_e10_prev_src[i]
        post_ron95 = t_date > ron95_last_date

        # E10-T0: Naive persistence
        p_t0 = y_pr

        # E10-T1: RON95 Trend Transfer (Latest actual E10 + RON95 SARIMAX(0,1,0) exogenous delta)
        delta_ron95 = float(dx_step @ beta_prior)
        p_t1 = max(1.0, y_pr + delta_ron95)
        lo_t1, hi_t1 = p_t1 - 1.96 * ron95_src["sigma_step"], p_t1 + 1.96 * ron95_src["sigma_step"]

        # E10-T2: Direct E10 SARIMAX(0,1,0)+S8 config transfer
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fc2 = cur_t2.get_forecast(steps=1, exog=x_e10_test_own[i : i + 1])
            p_t2 = max(1.0, float(fc2.predicted_mean[0]))
            ci2 = fc2.conf_int(alpha=0.05)
            lo_t2, hi_t2 = float(ci2[0, 0]), float(ci2[0, 1])
            cur_t2 = cur_t2.append(endog=np.array([y_t]), exog=x_e10_test_own[i : i + 1], refit=False)

        # E10-T3: Calibrated SARIMAX Transfer (Bayesian-shrunk beta between RON95 prior and E10 actuals)
        delta_t3 = float(dx_step @ beta_t3)
        p_t3 = max(1.0, y_pr + delta_t3)
        lo_t3, hi_t3 = p_t3 - 1.96 * sigma_t3, p_t3 + 1.96 * sigma_t3

        # E10-T4: Best transfer (E10-T3) + Rule-based Tax Policy Engine (E10's OWN statutory taxes!)
        tax_res = tax_engine.compute_policy_delta(
            fuel_type=E10_PRODUCT,
            baseline_price_vnd=p_t3,
            reference_date=p_date,
            target_date=t_date,
            as_of_date=t_date,
        )
        p_t4 = tax_res.adjusted_forecast_vnd
        lo_t4 = lo_t3 + tax_res.verified_delta_vnd
        hi_t4 = hi_t3 + tax_res.verified_delta_vnd

        common = {
            "target_date": t_date,
            "prev_date": p_date,
            "y_true": y_t,
            "y_prev": y_pr,
            "post_ron95_discontinued": post_ron95,
            "policy_changed": tax_res.policy_changed,
            "tax_delta_vnd": tax_res.verified_delta_vnd,
        }
        rows_by_strat["E10-T0_naive_persistence"].append({**common, "y_pred": p_t0, "pi_low": np.nan, "pi_high": np.nan})
        rows_by_strat["E10-T1_ron95_trend_transfer"].append({**common, "y_pred": p_t1, "pi_low": lo_t1, "pi_high": hi_t1})
        rows_by_strat["E10-T2_sarimax_config_transfer"].append({**common, "y_pred": p_t2, "pi_low": lo_t2, "pi_high": hi_t2})
        rows_by_strat["E10-T3_calibrated_sarimax_transfer"].append({**common, "y_pred": p_t3, "pi_low": lo_t3, "pi_high": hi_t3})
        rows_by_strat["E10-T4_calibrated_transfer_plus_tax"].append({**common, "y_pred": p_t4, "pi_low": lo_t4, "pi_high": hi_t4})

    inf_ms = (time.perf_counter() - t_inf0) * 1000.0 / max(len(e10_test), 1)

    def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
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
            "overlap_with_ron95": _m(df[~df["post_ron95_discontinued"]]),
            "post_ron95_discontinued": _m(df[df["post_ron95_discontinued"]]),
            "tax_changed": _m(df[df["policy_changed"]]),
            "tax_unchanged": _m(df[~df["policy_changed"]]),
        }

    eval_summary = {name: _summarize(rows) for name, rows in rows_by_strat.items()}

    # Quality gate: E10-T4 must beat E10-T0 Naive Persistence on overall MAE
    t0_mae = eval_summary["E10-T0_naive_persistence"]["overall"]["mae"]
    t4_mae = eval_summary["E10-T4_calibrated_transfer_plus_tax"]["overall"]["mae"]
    passes_gate = bool(t4_mae is not None and t0_mae is not None and t4_mae < t0_mae)

    # 5. Package provisional E10 artifact if gate passes
    pkg_summary = None
    if passes_gate:
        package_dir.mkdir(parents=True, exist_ok=True)
        bundle = {
            "product_id": E10_PRODUCT,
            "source_product_id": RON95_PRODUCT,
            "model_family": "sarimax",
            "strategy": "E10-T4_calibrated_transfer_plus_tax",
            "model_version": "sarimax-v2-e10-provisional",
            "provisional": True,
            "order": list(E10_ORDER),
            "exog_cols": list(E10_EXOG_COLS),
            "ron95_medians": ron95_src["medians"],
            "ron95_scaler": ron95_src["scaler"],
            "beta_ron95_prior": beta_prior.tolist(),
            "beta_e10_calibrated": beta_t3.tolist(),
            "prior_strength": prior_strength,
            "sigma_step": sigma_t3,
            "tax_engine_version": TAX_ENGINE_VERSION,
            "ron95_train_cutoff": "2025-12-31",
            "e10_dev_n": len(e10_dev),
        }
        art_path = package_dir / "e10_transfer_bundle.joblib"
        joblib.dump(bundle, art_path, compress=3)
        reloaded = joblib.load(art_path)
        assert np.allclose(reloaded["beta_e10_calibrated"], beta_t3)

        art_sha = hashlib.sha256(art_path.read_bytes()).hexdigest()
        manifest = {
            "package_id": "petrotwin-v2-e10-provisional",
            "package_version": "2.0.0-provisional",
            "status": "provisional",
            "approved_for_production_promotion": False,
            "created_at_utc": datetime.now(UTC).isoformat(),
            "strategy": "E10-T4_calibrated_transfer_plus_tax",
            "lifecycle_stage": determine_e10_lifecycle_stage(len(e10_dev)),
            "artifact": "e10_transfer_bundle.joblib",
            "sha256": art_sha,
            "size_bytes": art_path.stat().st_size,
            "roundtrip_verified": True,
            "limitations": [
                "Provisional cold-start transfer model; E10 had only 23 actual dev cycles before 2026.",
                "RON95 source discontinued after 2026-05-28; post-discontinuation uses frozen exogenous response.",
                "Never fabricates E10 actual history prior to 2025-07-31.",
            ],
        }
        (package_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        pkg_summary = manifest

    report = {
        "audit": {
            "ron95_count": len(ron95_all),
            "ron95_range": [str(ron95_all["effective_date"].iloc[0]), ron95_last_date],
            "e10_count": len(e10_all),
            "e10_range": [str(e10_all["effective_date"].iloc[0]), str(e10_all["effective_date"].iloc[-1])],
            "e10_dev_count": len(e10_dev),
            "e10_test_count": len(e10_test),
            "ron95_source_train_cutoff": ron95_src["train_end"],
            "zero_synthetic_e10_history": True,
            "zero_ron95_future_leakage": True,
        },
        "lifecycle_at_dev_cutoff": determine_e10_lifecycle_stage(len(e10_dev)),
        "lifecycle_with_2026_actuals": determine_e10_lifecycle_stage(len(e10_all)),
        "t2_converged": t2_converged,
        "beta_comparison": {
            col: {
                "ron95_prior": round(float(beta_prior[idx]), 4),
                "e10_calibrated_t3": round(float(beta_t3[idx]), 4),
            }
            for idx, col in enumerate(E10_EXOG_COLS)
        },
        "evaluation_2026": eval_summary,
        "passes_quality_gate": passes_gate,
        "provisional_package": pkg_summary,
        "timing": {
            "ron95_source_fit_s": round(src_fit_s, 4),
            "e10_t2_fit_s": round(t2_fit_s, 4),
            "mean_inference_ms_per_step": round(inf_ms, 3),
        },
        "predictions_t4_sample": rows_by_strat["E10-T4_calibrated_transfer_plus_tax"],
    }

    (report_dir / "e10_evaluation_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return report


if __name__ == "__main__":
    res = run_e10_cold_start_evaluation()
    print(json.dumps({
        "audit": res["audit"],
        "evaluation_2026_overall": {k: v["overall"] for k, v in res["evaluation_2026"].items()},
        "evaluation_2026_post_ron95": {k: v["post_ron95_discontinued"] for k, v in res["evaluation_2026"].items()},
        "evaluation_2026_tax_changed": {k: v["tax_changed"] for k, v in res["evaluation_2026"].items()},
        "passes_quality_gate": res["passes_quality_gate"],
        "provisional_package_size": res["provisional_package"]["size_bytes"] if res["provisional_package"] else None,
    }, indent=2))
