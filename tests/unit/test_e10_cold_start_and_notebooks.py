"""Tests for PetroTwin V2 E10 Cold-Start Forecasting, Jupyter Research Notebooks,
and Production Inference Equivalence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import joblib
import nbformat
import pandas as pd

from petrotwin.models.packaging.inference import PackageInference
from petrotwin.models.packaging.loader import load_model_package
from petrotwin.models.sarimax.e10_cold_start import (
    E10_PACKAGE_DIR,
    E10_REPORT_DIR,
    determine_e10_lifecycle_stage,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
NB_DIR = REPO_ROOT / "notebooks"
FIG_DIR = REPO_ROOT / "reports/v2_sarimax/figures"


def test_e10_cold_start_zero_fake_history_and_anti_leakage() -> None:
    report = json.loads((REPO_ROOT / E10_REPORT_DIR / "e10_evaluation_report.json").read_text(encoding="utf-8"))
    audit = report["audit"]
    assert audit["e10_range"][0] == "2025-07-31"
    assert audit["e10_count"] == 83
    assert audit["e10_dev_count"] == 23
    assert audit["e10_test_count"] == 60
    assert audit["ron95_source_train_cutoff"].startswith("2025-12-31")
    assert audit["zero_synthetic_e10_history"] is True
    assert audit["zero_ron95_future_leakage"] is True
    assert report["passes_quality_gate"] is True

    # E10-T4 must beat E10-T0 Naive Persistence on overall 2026 MAE
    t0_mae = report["evaluation_2026"]["E10-T0_naive_persistence"]["overall"]["mae"]
    t4_mae = report["evaluation_2026"]["E10-T4_calibrated_transfer_plus_tax"]["overall"]["mae"]
    assert t4_mae < t0_mae


def test_e10_lifecycle_stage_transitions() -> None:
    assert determine_e10_lifecycle_stage(15)["stage"] == "early_stage_ron95_transfer"
    assert determine_e10_lifecycle_stage(35)["stage"] == "data_growth_recalibrated_transfer"
    assert determine_e10_lifecycle_stage(70)["stage"] == "mature_candidate_independent_e10_sarimax"


def test_e10_provisional_package_integrity() -> None:
    pkg_dir = REPO_ROOT / E10_PACKAGE_DIR
    manifest = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "provisional"
    assert manifest["approved_for_production_promotion"] is False
    assert manifest["roundtrip_verified"] is True
    art_path = pkg_dir / manifest["artifact"]
    assert art_path.is_file()
    assert hashlib.sha256(art_path.read_bytes()).hexdigest() == manifest["sha256"]
    bundle = joblib.load(art_path)
    assert bundle["model_family"] == "sarimax"
    assert bundle["provisional"] is True


def test_all_10_research_notebooks_executed_cleanly_with_exported_figures() -> None:
    expected_nbs = [
        "01_data_exploration.ipynb",
        "02_market_correlation_analysis.ipynb",
        "03_time_series_diagnostics.ipynb",
        "04_sarimax_training.ipynb",
        "05_sarimax_hyperparameter_tuning.ipynb",
        "06_exogenous_ablation_study.ipynb",
        "07_tax_policy_impact_analysis.ipynb",
        "08_e10_cold_start_forecasting.ipynb",
        "09_model_evaluation_backtesting.ipynb",
        "10_champion_model_selection.ipynb",
    ]
    expected_figs = [
        "01_data_exploration_overview.png",
        "02_market_correlation_matrix.png",
        "03_time_series_diagnostics.png",
        "04_sarimax_training_residuals.png",
        "05_hyperparameter_tuning_heatmap.png",
        "06_exogenous_ablation_s0_s8.png",
        "07_tax_policy_impact.png",
        "08_e10_cold_start_transfer.png",
        "09_backtesting_and_confusion.png",
        "10_champion_selection_scorecard.png",
    ]
    for nb_name in expected_nbs:
        nb_path = NB_DIR / nb_name
        assert nb_path.is_file(), f"Missing notebook: {nb_name}"
        nb = nbformat.read(nb_path, as_version=4)
        code_cells = [c for c in nb.cells if c.cell_type == "code"]
        assert len(code_cells) >= 2
        for cell in code_cells:
            assert cell.execution_count is not None, f"Un-executed code cell in {nb_name}"
            for out in cell.outputs:
                assert out.output_type != "error", f"Execution error in {nb_name}: {out}"
                text = str(out).lower()
                assert "petrotwin_db_password" not in text

    for fig_name in expected_figs:
        fig_path = FIG_DIR / fig_name
        assert fig_path.is_file() and fig_path.stat().st_size > 10_000, f"Missing/empty figure: {fig_name}"


def test_production_inference_equivalence_and_render_lightweight() -> None:
    """Verify frozen production Champion petrotwin-m4-v1 inference is deterministic and Render has no Jupyter."""
    render_txt = (REPO_ROOT / "render.yaml").read_text(encoding="utf-8").lower()
    for pkg in ("jupyter", "matplotlib", "seaborn", "plotly", "xgboost", "shap"):
        assert pkg not in render_txt, f"Production render.yaml must not depend on {pkg}"

    pkg = load_model_package(REPO_ROOT / "artifacts/models/petrotwin-m4-v1", trusted=True)
    inf = PackageInference(pkg)
    sample = pd.DataFrame(
        [
            {
                "product_id": "gasoline_ron95_iii",
                "effective_at_local": "2026-12-31T15:00:00+07:00",
                "brent_usd_per_barrel": 73.5,
                "usd_vnd_rate": 25400.0,
                "brent_observation_date": "2026-12-22",
                "fx_observation_date": "2026-12-23",
                "unit_code": "VND/liter",
            }
        ]
    )
    p1 = float(inf.predict_price(sample, role="primary")["y_pred"].iloc[0])
    p2 = float(inf.predict_price(sample, role="primary")["y_pred"].iloc[0])
    assert p1 == p2 and p1 > 0
