# PetroTwin V2 — Legacy Model (XGBoost) Removal & SARIMAX-Only Architecture Report

**Branch:** `feat/v2-historical-tax-data`  
**Decision:** **SARIMAX is the sole active forecasting algorithm in PetroTwin V2.** XGBoost (and its XGBoost-only TreeSHAP dependency `shap`) have been completely removed from active forecasting code, model registry, API routing, frontend UI, dependencies, and CI/CD configurations.

---

## 1. Champion Model (`petrotwin-m4-v1`) Dependency Analysis & Safe Replacement Plan

- **Audit Finding:** The frozen T35 Champion package `artifacts/models/petrotwin-m4-v1` contains:
  - `primary`: `sarimax_tuned` (`sarimax-t31-tuned-v1`, `sarimax.joblib`, 737,726 bytes)
  - `backup`: `xgboost_tuned` (`xgboost-t31-tuned-v1`, `xgboost.joblib`, 231,947 bytes) — **LEGACY**
  - `bog_probability`: `bog_logistic_regression` (`bog_probability.joblib`, 4,434 bytes)
  - `bog_scenario`: `bog_scenario_median` (`bog_scenario.joblib`, 1,889 bytes)
- **Safe Non-Breaking Handling (No Silent Tampering / No Premature Retraining):**
  - `artifacts/models/petrotwin-m4-v1/` is preserved **intact on disk** with all SHA-256 hashes verified by `load_model_package()`.
  - `src/petrotwin/models/packaging/loader.py` **never deserializes `xgboost.joblib`** into memory (`LoadedModelPackage.backup` is `None`; `get_model("backup")` raises `ValueError`).
  - `src/petrotwin/models/packaging/manifest.py::verify_dependencies()` skips retired legacy dependencies (`xgboost`, `shap`) so SARIMAX-only runtimes never require them.
  - `RETRAIN_V2_PROFILE` in `compatibility.py` enforces `family_versions = {"sarimax": ...}` exclusively.
- **Champion Replacement Plan:** In the next phase (*SARIMAX Hybrid Training*), a fresh V2 SARIMAX-only package (`retrain-v2` profile) will be trained on the Gold dataset, validated against the acceptance gate, and promoted to replace `petrotwin-m4-v1` without any `xgboost.joblib` file.

---

## 2. Components Removed or Refactored

| Layer | Action | Files |
|---|---|---|
| Model implementation | **Deleted** | `src/petrotwin/models/xgboost/` (`__init__.py`, `model.py`) |
| Explainability (TreeSHAP) | **Deleted** | `src/petrotwin/models/explainability/shap_explainer.py`, `src/petrotwin/evaluation/shap_benchmark.py` |
| Configs | **Deleted / Refactored** | Deleted `configs/xgboost.yaml`; updated `configs/{model_package,tuning,validation,model_selection,scenarios}.yaml` |
| Packaging & Registry | **Refactored** | `src/petrotwin/models/packaging/{loader,inference,manifest,compatibility,builder}.py` |
| Tuning & Evaluation | **Refactored** | `src/petrotwin/models/tuning/search.py`, `src/petrotwin/evaluation/{model_benchmark,what_if_benchmark,bog_benchmark}.py`, `src/petrotwin/scenarios/comparison.py` |
| Backend API | **Refactored** | `backend/app/schemas.py` (`model_role: Literal["primary"]`), `backend/app/service.py` (`backup_model_version: None`) |
| Frontend (Liquid Glass preserved) | **Refactored** | `frontend/src/components/PetroTwinWorkspace.tsx`, `ForecastExplanationPanel.tsx`, `lib/i18n.ts`, `app/layout.tsx`, `lib/marketTerminal.test.tsx` |
| Dependencies & CI/CD | **Refactored** | `pyproject.toml`, `render.yaml`, `.github/workflows/petrotwin-update.yml` (removed `xgboost` & `shap`) |

---

## 3. Before-and-After Benchmark (Measured on Same Host, Python 3.13.15)

> Note: Forecast accuracy is NOT claimed to have changed because no model retraining was performed in this phase.

| Metric | Before Removal | After Removal (SARIMAX-Only) | Delta |
|---|---:|---:|---:|
| Active price forecasting models | 2 (`sarimax_tuned`, `xgboost_tuned`) | **1 (`sarimax_tuned`)** | `-1` |
| Active loaded packaged models | 4 | **3** (`sarimax`, `bog_prob`, `bog_scen`) | `-1` |
| Installed Python distributions (`.venv`) | 96 | **94** (`xgboost` & `shap` uninstalled) | `-2` |
| Active loaded model artifact bytes | 1,008,711 B | **776,764 B** | `-231,947 B (-23.0%)` |
| Service startup + package load time | 1.2873 s | 2.1878 s *(cold cache)* | — |
| SARIMAX inference latency (5-run mean) | 53.90 ms | **46.85 ms** | `-7.05 ms` |
| Unified Gold pipeline build runtime | 2.3861 s | **2.3591 s** | `-0.027 s` |
| Unified Gold pipeline peak memory | 8.24 MB | **8.24 MB** | `0.00 MB` |
| Pytest suite (V2 + backend + pipeline) | 206 passed | **257 passed, 0 failed** | `+51 passed` |
| Frontend Vitest + `tsc` + `next build` | Pass | **16/16 PASS, 0 TS errors, Build PASS** | Maintained |

---

## 4. Test Suite Delta

- **Added (+11 tests):** `tests/unit/test_sarimax_only_v2.py` — validates all 10 required XGBoost-removal invariants (including `xgboost`/`shap` uninstalled runtime, registry/routing rejection, frontend/API/config/deployment checks) plus byte-for-byte Gold reproducibility & 1,490-vs-1,426 reconciliation.
- **Modified (3 tests):**
  - `tests/unit/test_backend_xai_integrity.py` (2 tests): updated from testing retired `model_role="backup"` TreeSHAP to verifying HTTP 422 rejection of `backup` and 2026 timestamp preservation / component failure isolation on `primary` SARIMAX.
  - `frontend/src/lib/marketTerminal.test.tsx` (1 fixture): updated mock fixture from `xgboost-t31-tuned-v1`/`backup` to `sarimax-t31-tuned-v1`/`primary`.
- **Removed (2 obsolete XGBoost-only test files):**
  - `tests/unit/test_xgboost.py` — tested deleted `XGBoostModel` class.
  - `tests/unit/test_shap_explainer.py` — tested deleted `XGBoostSHAPExplainer` TreeSHAP class.
- **Zero shared regression tests disabled.**
