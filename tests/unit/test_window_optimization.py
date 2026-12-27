"""Tests for PetroTwin V2 SARIMAX Training Window Optimization (W0-W5, EW0-EW4),
Notebook 11 execution, and updated V2 Candidate Package metadata."""

from __future__ import annotations

import json
from pathlib import Path

import nbformat
import numpy as np
import pandas as pd

from petrotwin.models.sarimax.window_optimization import (
    WINDOW_REPORT_DIR,
    WINDOW_STRATEGIES,
    diebold_mariano_test,
    run_single_window_strategy,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
WIN_DIR = REPO_ROOT / WINDOW_REPORT_DIR
V2_DIR = REPO_ROOT / "artifacts/models/petrotwin-v2"


def test_window_insufficient_sample_returns_unavailable() -> None:
    """Sliding window W=52 MUST return status='unavailable' when train history < 52 (never backfill)."""
    tr = pd.read_csv(REPO_ROOT / "data/processed/unified/runs/d15f0bcb467f88f56f75/unified_training_dataset.csv")
    va = pd.read_csv(REPO_ROOT / "data/processed/unified/runs/d15f0bcb467f88f56f75/unified_validation_dataset.csv")
    tr_d = tr[tr["fuel_type"] == "diesel_0001s_v"]  # 40 rows < 52
    va_d = va[va["fuel_type"] == "diesel_0001s_v"]
    res = run_single_window_strategy(
        tr_d,
        va_d,
        order=(0, 1, 0),
        exog_cols=["brent_price", "usd_vnd"],
        strategy_id="W1_sliding_52",
        spec=WINDOW_STRATEGIES["W1_sliding_52"],
    )
    assert res["status"] == "unavailable"
    assert res["metrics"]["n"] == 0


def test_diebold_mariano_identical_errors_is_not_significant() -> None:
    e = np.array([100.0, -200.0, 150.0, -50.0, 80.0, 120.0, -90.0, 60.0, 110.0, -70.0, 40.0, -30.0])
    dm = diebold_mariano_test(e, e)
    assert dm["mean_diff_mae"] == 0.0
    assert dm["p_value"] == 1.0


def test_window_optimization_artifacts_and_w4_beats_sliding() -> None:
    for fname in [
        "window_configurations.json",
        "evaluation_metrics.csv",
        "per_fuel_results.csv",
        "forecast_predictions.csv",
        "runtime_benchmark.csv",
        "convergence_report.json",
        "e10_window_results.csv",
        "champion_selection.json",
    ]:
        assert (WIN_DIR / fname).is_file(), f"Missing artifact: {fname}"

    eval_df = pd.read_csv(WIN_DIR / "evaluation_metrics.csv").set_index("strategy_id")
    assert float(eval_df.loc["W4_fixed_state_update", "mae"]) < float(eval_df.loc["W1_sliding_52", "mae"])
    assert float(eval_df.loc["W4_fixed_state_update", "mae"]) < float(eval_df.loc["W2_sliding_104", "mae"])
    assert float(eval_df.loc["W4_fixed_state_update", "mae"]) < float(eval_df.loc["W3_sliding_156", "mae"])
    assert int(eval_df.loc["W4_fixed_state_update", "total_refits"]) == 4

    e10_df = pd.read_csv(WIN_DIR / "e10_window_results.csv").set_index("strategy_id")
    assert int(e10_df.loc["EW1_fixed_transfer_state_update", "n_evaluated"]) == 60
    assert float(e10_df.loc["EW1_fixed_transfer_state_update", "tax_adjusted_mae"]) < 900.0


def test_v2_candidate_manifest_includes_window_and_refit_metadata() -> None:
    manifest = json.loads((V2_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["xgboost_present"] is False
    assert manifest["approved_for_production_promotion"] is False
    for prod, meta in manifest["models"]["primary"]["products"].items():
        assert meta["training_window_type"] in {"fixed_state_update", "periodic_refit", "expanding"}
        assert meta["refit_strategy"].startswith(("W4", "W5", "W0"))
        assert meta["forecast_horizon"] == 1
        assert meta["verification_status"] == "verified_roundtrip"


def test_notebook_11_executed_cleanly_with_figures() -> None:
    nb_path = REPO_ROOT / "notebooks/11_training_window_optimization.ipynb"
    assert nb_path.is_file()
    nb = nbformat.read(nb_path, as_version=4)
    for cell in nb.cells:
        if cell.cell_type == "code":
            assert cell.execution_count is not None
            for out in cell.outputs:
                assert out.output_type != "error", f"Notebook 11 error: {out}"
    for fig in ("11_window_optimization_overview.png", "11_window_stability_and_e10.png"):
        p = WIN_DIR / "figures" / fig
        assert p.is_file() and p.stat().st_size > 10_000
