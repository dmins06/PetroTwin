"""Builder for the PetroTwin V2 SARIMAX-only candidate model package (artifacts/models/petrotwin-v2/).

Preserves existing BOG Logistic Regression and BOG Median Scenario artifacts byte-for-byte
from artifacts/models/petrotwin-m4-v1/ without altering BOG algorithms, training, or inference.
Contains ZERO XGBoost artifacts or dependencies.
"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import warnings
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from statsmodels.tsa.statespace.sarimax import SARIMAX

from petrotwin.models.packaging.compatibility import LOADER_CONTRACT
from petrotwin.models.sarimax.v2_research import ELIGIBLE_PRODUCTS, GOLD_RUN_DIR
from petrotwin.tax_engine import DEFAULT_TAX_POLICY_CSV, TAX_ENGINE_VERSION, TaxPolicyEngine

V1_PACKAGE_DIR = Path("artifacts/models/petrotwin-m4-v1")
V2_PACKAGE_DIR = Path("artifacts/models/petrotwin-v2")
RESEARCH_REPORT_PATH = Path("reports/v2_sarimax/v2_research_report.json")
WINDOW_SELECTION_PATH = Path("reports/v2_sarimax/window_optimization/champion_selection.json")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def build_v2_candidate_package(
    *,
    gold_dir: Path = GOLD_RUN_DIR,
    research_report_path: Path = RESEARCH_REPORT_PATH,
    v1_package_dir: Path = V1_PACKAGE_DIR,
    output_dir: Path = V2_PACKAGE_DIR,
) -> dict[str, Any]:
    """Fit per-product V2 SARIMAX models on full development split (<= 2025-12-31),
    preserve BOG artifacts byte-for-byte, and emit verified V2 candidate package."""
    report = json.loads(research_report_path.read_text(encoding="utf-8"))
    selected_configs: dict[str, dict[str, Any]] = report["selected_v2_configs"]
    window_sel: dict[str, Any] = (
        json.loads(WINDOW_SELECTION_PATH.read_text(encoding="utf-8")).get("champion_per_fuel_val_selected", {})
        if WINDOW_SELECTION_PATH.is_file()
        else {}
    )

    tr_df = pd.read_csv(gold_dir / "unified_training_dataset.csv")
    va_df = pd.read_csv(gold_dir / "unified_validation_dataset.csv")
    dev_df = pd.concat([tr_df, va_df], ignore_index=True)

    sarimax_dir = output_dir / "sarimax"
    bog_dir = output_dir / "bog"
    sarimax_dir.mkdir(parents=True, exist_ok=True)
    bog_dir.mkdir(parents=True, exist_ok=True)

    fitted_products_meta: dict[str, Any] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for prod in ELIGIBLE_PRODUCTS:
            cfg = selected_configs[prod]
            order = tuple(int(x) for x in cfg["order"])
            exog_cols = list(cfg["exog_cols"])

            sub = dev_df[dev_df["fuel_type"] == prod].sort_values("target_date").reset_index(drop=True)
            y = sub["target_fuel_price"].to_numpy(dtype=float)
            exog_df = sub[exog_cols].apply(pd.to_numeric, errors="coerce")
            medians = exog_df.median().fillna(0.0).to_dict()
            exog_filled = exog_df.fillna(medians)
            scaler = StandardScaler()
            exog_scaled = scaler.fit_transform(exog_filled.to_numpy(dtype=float))

            model = SARIMAX(
                endog=y,
                exog=exog_scaled,
                order=order,
                seasonal_order=(0, 0, 0, 0),
                trend="c" if order[1] == 0 else None,
                enforce_stationarity=False,
                enforce_invertibility=False,
            )
            res = model.fit(disp=False, maxiter=200)

            bundle = {
                "product_id": prod,
                "model_family": "sarimax",
                "model_version": "sarimax-v2",
                "order": list(order),
                "seasonal_order": [0, 0, 0, 0],
                "exog_cols": exog_cols,
                "medians": {k: float(v) for k, v in medians.items()},
                "scaler": scaler,
                "fitted_result": res,
                "last_observed_date": str(sub["target_date"].iloc[-1]),
                "last_observed_price": float(y[-1]),
                "training_n": int(len(sub)),
            }
            art_path = sarimax_dir / f"{prod}.joblib"
            joblib.dump(bundle, art_path, compress=3)

            # Roundtrip check
            reloaded = joblib.load(art_path)
            fc1 = float(res.get_forecast(steps=1, exog=exog_scaled[-1:]).predicted_mean[0])
            fc2 = float(reloaded["fitted_result"].get_forecast(steps=1, exog=exog_scaled[-1:]).predicted_mean[0])
            if abs(fc1 - fc2) > 1e-6:
                raise RuntimeError(f"Roundtrip mismatch for {prod}: {fc1} vs {fc2}")

            win_meta = window_sel.get(prod, {})
            fitted_products_meta[prod] = {
                "artifact": f"sarimax/{prod}.joblib",
                "model_version": "sarimax-v2",
                "fuel_type": prod,
                "order": list(order),
                "seasonal_order": [0, 0, 0, 0],
                "exog_cols": exog_cols,
                "ablation_id": cfg["ablation_id"],
                "training_window_type": win_meta.get("window_type", "fixed_state_update"),
                "training_window_size": win_meta.get("window_size"),
                "refit_strategy": win_meta.get("selected_strategy", "W4_fixed_state_update"),
                "forecast_horizon": 1,
                "training_cutoff": "2026-01-01",
                "dataset_version": report["dataset_id"],
                "tax_engine_version": TAX_ENGINE_VERSION,
                "verification_status": "verified_roundtrip",
                "training_n": int(len(sub)),
                "converged": bool(res.mle_retvals.get("converged", True)),
                "aic": round(float(res.aic), 2),
                "bic": round(float(res.bic), 2),
                "roundtrip_verified": True,
            }

    # Preserve BOG Logistic Regression & BOG Median Scenario byte-for-byte
    bog_files = ("bog_probability.joblib", "bog_scenario.joblib")
    bog_hashes: dict[str, str] = {}
    for fname in bog_files:
        src = v1_package_dir / fname
        dst = bog_dir / fname
        shutil.copy2(src, dst)
        if _sha256(src) != _sha256(dst):
            raise RuntimeError(f"BOG preservation SHA-256 mismatch for {fname}")
        bog_hashes[fname] = _sha256(dst)

    # Write feature_schema.json
    feature_schema = {
        "schema_version": "petrotwin-feature-schema-v2",
        "package_id": "petrotwin-v2-sarimax-candidate",
        "timezone": "Asia/Ho_Chi_Minh",
        "forecast_horizon": 1,
        "availability_policy": {
            "brent_eia_fred": "available_at = (observation_date + 1 day) 21:00:00Z",
            "wti_eia_fred": "available_at = (observation_date + 1 day) 21:00:00Z",
            "usd_vnd_sbv": "available_at = observation_date 02:30:00Z (09:30 ICT)",
            "tax_policies": "available_at = published_date <= forecast_cutoff",
        },
        "models": {
            "primary": {
                "model_family": "sarimax",
                "model_version": "sarimax-v2",
                "per_product_exog": {p: selected_configs[p]["exog_cols"] for p in ELIGIBLE_PRODUCTS},
            },
            "bog_probability": {"preserved_from": "petrotwin-m4-v1", "algorithm": "logistic_regression"},
            "bog_scenario": {"preserved_from": "petrotwin-m4-v1", "algorithm": "historical_positive_median"},
        },
    }
    _write_json(output_dir / "feature_schema.json", feature_schema)

    # Write tax_policy_config.json (independently versioned rule-based Tax Policy Engine)
    feas = TaxPolicyEngine.assess_decomposition_feasibility()
    tax_policy_config = {
        "tax_engine_version": TAX_ENGINE_VERSION,
        "engine_type": "rule_based_deterministic_non_ml",
        "selected_hybrid_method": feas.recommended_method,
        "method_a_full_decomposition_feasible": feas.method_a_feasible,
        "anti_double_counting_enforced": True,
        "mfn_never_substituted_for_weighted_average": True,
        "tax_policy_history_csv": str(DEFAULT_TAX_POLICY_CSV),
        "tax_policy_history_sha256": _sha256(DEFAULT_TAX_POLICY_CSV),
        "missing_decomposition_components": feas.missing_components,
    }
    _write_json(output_dir / "tax_policy_config.json", tax_policy_config)

    # Write evaluation_report.json
    evaluation_report = {
        "dataset_id": report["dataset_id"],
        "ablation_pooled_val": {k: v["pooled_val_metrics"] for k, v in report["ablation_pooled_val"].items()},
        "selected_v2_configs": selected_configs,
        "locked_2026_test_benchmark": report["locked_2026_test_benchmark"],
        "tax_transitions_2026": report["tax_transitions_2026"],
        "timing": report["timing"],
    }
    _write_json(output_dir / "evaluation_report.json", evaluation_report)

    # Write metadata.json
    active_pkgs = ["numpy", "pandas", "scikit-learn", "statsmodels", "joblib", "PyYAML"]
    metadata = {
        "package_id": "petrotwin-v2-sarimax-candidate",
        "package_version": "2.0.0",
        "package_status": "retrain_candidate",
        "created_at_utc": datetime.now(UTC).isoformat(),
        "architecture": "SARIMAX-only fuel price forecasting + preserved BOG Logistic Regression & Median Scenario + rule-based Tax Policy Engine",
        "xgboost_removed": True,
        "dataset_id": report["dataset_id"],
        "training_cutoff_exclusive": "2026-01-01",
        "development_rows": int(len(dev_df)),
        "dependencies": {
            "python_version": platform.python_version(),
            "packages": {name: version(name) for name in active_pkgs},
        },
        "source_checksums": {
            "unified_training_dataset.csv": _sha256(gold_dir / "unified_training_dataset.csv"),
            "unified_validation_dataset.csv": _sha256(gold_dir / "unified_validation_dataset.csv"),
            "tax_policy_history.csv": _sha256(DEFAULT_TAX_POLICY_CSV),
        },
    }
    _write_json(output_dir / "metadata.json", metadata)

    # Compute artifact checksums for manifest.json
    artifacts_index: dict[str, dict[str, Any]] = {}
    for p in sorted(output_dir.rglob("*")):
        if p.is_file() and p.name != "manifest.json":
            rel = p.relative_to(output_dir).as_posix()
            artifacts_index[rel] = {
                "sha256": _sha256(p),
                "size_bytes": p.stat().st_size,
            }

    manifest = {
        "schema_version": "petrotwin-model-package-v2",
        "package_id": "petrotwin-v2-sarimax-candidate",
        "package_version": "2.0.0",
        "package_status": "retrain_candidate",
        "compatibility": {"loader_contract": LOADER_CONTRACT},
        "serialization": "joblib",
        "production_ready": False,
        "approved_for_production_promotion": False,
        "xgboost_present": False,
        "dataset": {
            "run_id": report["dataset_id"],
            "training_scope": "full_development",
            "training_cutoff_exclusive": "2026-01-01",
        },
        "training": {
            "training_n": int(len(dev_df)),
            "eligible_fitted_products": list(ELIGIBLE_PRODUCTS),
            "excluded_short_history_products": report["excluded_short_history_products"],
        },
        "forecast": {"horizon": 1, "timezone": "Asia/Ho_Chi_Minh"},
        "models": {
            "primary": {
                "model_family": "sarimax",
                "model_name": "sarimax_v2_per_product",
                "model_version": "sarimax-v2",
                "products": fitted_products_meta,
            },
            "bog_probability": {
                "model_name": "bog_logistic_regression",
                "model_version": "bog-logistic-regression-v1",
                "artifact": "bog/bog_probability.joblib",
                "preserved_sha256": bog_hashes["bog_probability.joblib"],
            },
            "bog_scenario": {
                "model_name": "bog_scenario_median",
                "model_version": "bog-scenario-median-v1",
                "artifact": "bog/bog_scenario.joblib",
                "preserved_sha256": bog_hashes["bog_scenario.joblib"],
            },
        },
        "tax_engine": {
            "version": TAX_ENGINE_VERSION,
            "config_file": "tax_policy_config.json",
            "method": "method_b_incremental_policy_adjustment",
        },
        "artifacts": artifacts_index,
        "verification": {"status": "PASS", "roundtrip_verified": True},
    }
    _write_json(output_dir / "manifest.json", manifest)

    total_bytes = sum(v["size_bytes"] for v in artifacts_index.values()) + (output_dir / "manifest.json").stat().st_size
    return {
        "package_dir": str(output_dir),
        "artifact_count": len(artifacts_index) + 1,
        "total_bytes": total_bytes,
        "fitted_products": list(ELIGIBLE_PRODUCTS),
        "bog_preserved": bog_hashes,
        "roundtrip_verified": True,
    }


if __name__ == "__main__":
    summary = build_v2_candidate_package()
    print(json.dumps(summary, indent=2))
