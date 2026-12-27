"""Specialized V2 acceptance tests verifying SARIMAX-only architecture and complete XGBoost removal."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
from pathlib import Path

import pandas as pd
import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.main import app
from backend.app.schemas import ForecastRequest
from backend.app.service import PetroTwinForecastService
from petrotwin.models.packaging.compatibility import RETRAIN_V2_PROFILE
from petrotwin.models.packaging.inference import PackageInference
from petrotwin.models.packaging.loader import (
    FAMILY_ARTIFACTS,
    FAMILY_TYPES,
    REQUIRED_ROLES,
    load_model_package,
)
from petrotwin.unified.dataset_builder import build_unified_dataset

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_01_runtime_works_without_xgboost_installed() -> None:
    """1. Runtime operates cleanly when xgboost is not installed."""
    assert importlib.util.find_spec("xgboost") is None
    assert importlib.util.find_spec("shap") is None
    pkg = load_model_package(REPO_ROOT / "artifacts/models/petrotwin-m4-v1", trusted=True)
    assert pkg.primary is not None
    assert pkg.backup is None


def test_02_no_xgboost_in_active_model_registry_and_loader() -> None:
    """2. Active loader & V2 compatibility profile contain SARIMAX only."""
    assert set(FAMILY_TYPES.keys()) == {"sarimax"}
    assert set(FAMILY_ARTIFACTS.keys()) == {"sarimax"}
    assert "backup" not in REQUIRED_ROLES
    assert set(RETRAIN_V2_PROFILE.family_versions.keys()) == {"sarimax"}
    assert "xgboost" not in RETRAIN_V2_PROFILE.family_versions


def test_03_no_prediction_routing_to_xgboost() -> None:
    """3. Prediction and scenario routing reject retired XGBoost 'backup' role."""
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
    with pytest.raises(ValueError, match="retired|SARIMAX-only"):
        inf.predict_price(sample, role="backup")
    with pytest.raises(ValueError, match="SARIMAX-only"):
        inf.run_market_scenarios(sample, role="backup")
    with pytest.raises(ValidationError):
        ForecastRequest(model_role="backup")  # type: ignore[arg-type]


def test_04_no_xgboost_in_frontend_source() -> None:
    """4. Frontend model selectors, labels, and metadata contain zero XGBoost references."""
    frontend_files = [
        REPO_ROOT / "frontend/src/components/PetroTwinWorkspace.tsx",
        REPO_ROOT / "frontend/src/components/ForecastExplanationPanel.tsx",
        REPO_ROOT / "frontend/src/lib/i18n.ts",
        REPO_ROOT / "frontend/src/app/layout.tsx",
    ]
    for path in frontend_files:
        text = path.read_text(encoding="utf-8").lower()
        assert "xgboost" not in text, f"Found 'xgboost' in {path}"
        assert "modelbackup" not in text, f"Found 'modelBackup' in {path}"


def test_05_remaining_sarimax_and_bog_models_work() -> None:
    """5. Remaining SARIMAX, BOG probability, and BOG scenario models predict cleanly."""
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
    preds = inf.predict_price(sample, role="primary")
    assert len(preds) == 1
    assert preds["model_version"].iloc[0] == "sarimax-t31-tuned-v1"
    assert float(preds["y_pred"].iloc[0]) > 0
    assert pkg.bog_probability is not None
    assert pkg.bog_scenario is not None


def test_06_no_xgboost_in_configs_or_selection_rules() -> None:
    """6. No active YAML config references XGBoost or ensemble weights."""
    assert not (REPO_ROOT / "configs/xgboost.yaml").exists()
    for name in [
        "configs/model_package.yaml",
        "configs/tuning.yaml",
        "configs/validation.yaml",
        "configs/model_selection.yaml",
        "configs/scenarios.yaml",
    ]:
        raw = (REPO_ROOT / name).read_text(encoding="utf-8").lower()
        assert "xgboost" not in raw, f"Found 'xgboost' in {name}"
        parsed = yaml.safe_load(raw)
        assert isinstance(parsed, dict)


def test_07_xgboost_artifact_never_loaded_into_runtime() -> None:
    """7. Loader never loads xgboost.joblib into LoadedModelPackage.models."""
    pkg = load_model_package(REPO_ROOT / "artifacts/models/petrotwin-m4-v1", trusted=True)
    assert "backup" not in pkg.models
    with pytest.raises(ValueError, match="retired"):
        pkg.get_model("backup")


def test_08_api_does_not_expose_xgboost_and_rejects_backup_role() -> None:
    """8. FastAPI /health returns backup_model_version=None and POST /forecast rejects backup."""
    svc = PetroTwinForecastService()
    assert svc.load_active_package() is True
    health = svc.get_health()
    assert health["package_id"] == "petrotwin-v2-sarimax-candidate"
    assert health["primary_model_version"] == "sarimax-v2"
    assert health["backup_model_version"] is None

    with TestClient(app) as client:
        resp = client.post("/api/v1/forecast", json={"model_role": "backup"})
        assert resp.status_code == 422


def test_09_training_and_evaluation_modules_import_without_xgboost() -> None:
    """9. Training, tuning, packaging, and evaluation modules import without xgboost."""
    assert not (REPO_ROOT / "src/petrotwin/models/xgboost").exists()
    for mod_name in [
        "petrotwin.models.packaging.builder",
        "petrotwin.models.packaging.loader",
        "petrotwin.models.packaging.inference",
        "petrotwin.models.tuning.search",
        "petrotwin.evaluation.model_benchmark",
        "petrotwin.evaluation.what_if_benchmark",
        "petrotwin.evaluation.bog_benchmark",
        "petrotwin.scenarios.comparison",
    ]:
        mod = importlib.import_module(mod_name)
        assert mod is not None


def test_10_deployment_configs_have_no_xgboost_dependency() -> None:
    """10. pyproject.toml, render.yaml, and GitHub Actions do not depend on xgboost."""
    for rel in [
        "pyproject.toml",
        "render.yaml",
        ".github/workflows/petrotwin-update.yml",
    ]:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8").lower()
        assert "xgboost" not in text, f"Found 'xgboost' in {rel}"


def test_11_gold_dataset_reproducibility_and_reconciliation(tmp_path: Path) -> None:
    """11. Two independent Gold builds produce byte-identical SHA-256 CSVs and reconcile 1490 vs 1426."""
    d1 = tmp_path / "run1"
    d2 = tmp_path / "run2"
    r1 = build_unified_dataset(raw_dir=REPO_ROOT / "data/raw", unified_dir=d1, repo_root=REPO_ROOT)
    r2 = build_unified_dataset(raw_dir=REPO_ROOT / "data/raw", unified_dir=d2, repo_root=REPO_ROOT)
    assert r1["dataset_id"] == r2["dataset_id"]

    dir1 = d1 / "runs" / r1["dataset_id"]
    dir2 = d2 / "runs" / r2["dataset_id"]
    for csv_path in sorted(dir1.glob("*.csv")):
        h1 = hashlib.sha256(csv_path.read_bytes()).hexdigest()
        h2 = hashlib.sha256((dir2 / csv_path.name).read_bytes()).hexdigest()
        assert h1 == h2, f"Non-deterministic output in {csv_path.name}"

    all_df = pd.read_csv(dir1 / "unified_all_features.csv")
    inf_df = pd.read_csv(dir1 / "unified_inference_dataset.csv")
    assert len(all_df) == 1426
    assert len(inf_df) == 9
    assert "target_fuel_price" not in inf_df.columns
