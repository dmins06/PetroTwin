# Changelog

All notable changes to PetroTwin are documented in this file.

## [2.0.0-rc2] - 2026-12-28 (Branch: `feat/v2-historical-tax-data`)

### Added — Tax Policy Engine, SARIMAX V2 Optimization & Candidate Package
- **Rule-Based Tax Policy Engine (`src/petrotwin/tax_engine/`):** Implemented `TaxPolicyEngine` (`petrotwin-tax-engine-v2.0.0`) with Policy Resolver, Method A vs Method B Decomposition Feasibility assessment, Method B Incremental Policy Delta Calculator (strict anti-double-counting `delta = 0` when unchanged; never substitutes MFN for unverified `weighted_average_actual`; flags unobserved SCT bases honestly), and Conditional Tax What-If Scenario Simulator.
- **SARIMAX V2 Optimization & Ablation (`src/petrotwin/models/sarimax/v2_research.py`):** Completed train-only ADF/KPSS diagnostics, S0–S8 market feature ablation on validation (`S8` achieved `285.99 VND/L` vs `S4` `327.07` and `S0` `350.97`), per-product bounded `(p,d,q)` search, and one-shot locked 2026 test evaluation (`SARIMAX V2 + Tax Engine`: MAE `1,241.74 VND/L` overall, `-19.4%` MAE on Decision `482/QĐ-TTg` transitions, `0.00 VND` distortion on unchanged cycles).
- **SARIMAX V2 Candidate Package (`artifacts/models/petrotwin-v2/`):** Built via `src/petrotwin/models/packaging/v2_builder.py` (`609,140 bytes`, `-39.6%` vs `petrotwin-m4-v1`), roundtrip-verified for all 5 eligible SARIMAX products, preserving `bog_probability.joblib` and `bog_scenario.joblib` byte-for-byte, with zero XGBoost artifacts.
- **Testing & Docs:** Added `tests/unit/test_v2_tax_engine_and_sarimax.py` (**320 passed, 0 failed** across backend + V2 + BOG suite), authored `docs/V2_HYBRID_FORECASTING_AND_SARIMAX_REPORT.md`, and synchronized `README.md` & `docs/MODEL_CARD.md`.

## [2.0.0-rc1] - 2026-12-27 (Branch: `feat/v2-historical-tax-data`)

### Changed — SARIMAX-Only Forecasting Architecture
- Transitioned PetroTwin V2 to a **SARIMAX-only** forecasting architecture (*a SARIMAX-based fuel price forecasting system enhanced with market exogenous variables and a rule-based tax policy engine*).
- Removed `XGBoostModel` (`src/petrotwin/models/xgboost/`), `configs/xgboost.yaml`, `XGBoostSHAPExplainer` (`shap_explainer.py`), and `shap_benchmark.py`.
- Removed `xgboost` and `shap` dependencies from `pyproject.toml`, `render.yaml`, and `.github/workflows/petrotwin-update.yml`.
- Updated `loader.py`, `manifest.py`, `compatibility.py`, `inference.py`, and `builder.py` so legacy Champion `petrotwin-m4-v1` loads `primary` (SARIMAX) + BOG components with full SHA-256 verification without deserializing `xgboost.joblib` or requiring `xgboost`/`shap`.
- Updated FastAPI `ForecastRequest.model_role` to `Literal["primary"]` (rejects retired `"backup"` with HTTP 422) and replaced frontend legacy model selector dropdown with a SARIMAX indicator badge while preserving the Liquid Glass UI.

### Added — Unified Bronze–Silver–Gold Data Pipeline & V2 Data Sources
- **Historical Fuel Tax Data (`2018-08-21` → present):** 29 official government sources, 316 tax policy records (VAT, EPT, SCT, Import Duty MFN + weighted-average regime, including Decision `482/QĐ-TTg`), point-in-time `get_tax_policy()`, and TiDB migration `008_tax_policy_tables.sql`.
- **EIA/FRED Crude Oil Integration:** Added WTI Spot (`DCOILWTICO`, 2,084 sessions preserving April 2020 `-36.98`), archived legacy Brent snapshot (`data/archive/legacy_brent/`), daily & fuel-cycle crude oil datasets, and TiDB migration `009_wti_and_crude_oil_tables.sql`.
- **Unified Modular Monolith Pipeline (`src/petrotwin/unified/`):** Collector Registry, Bronze–Silver–Gold Quality Gate, Point-in-Time Temporal Alignment (`available_at <= forecast_cutoff`), deterministic Gold Dataset Builder (`dataset_id = d15f0bcb467f88f56f75`, 100% byte-for-byte reproducible), Unified TiDB Loader (`010_unified_dataset_registry.sql`), and `petrotwin-unified` CLI.
- **CI/CD:** Extended `.github/workflows/petrotwin-update.yml` with Bronze Quality Gate validation and Gold staging dataset build (`--staging-only`).
- **Acceptance & Design Docs:** Added `docs/FINAL_ACCEPTANCE_REPORT.md`, `docs/XGBOOST_REMOVAL_REPORT.md`, `docs/UNIFIED_PIPELINE_REPORT_AND_OPS.md`, and `docs/CRUDE_OIL_SOURCE_MIGRATION_REPORT.md`.

## [1.1.0] - 2026-12-24 (Merged PR #39 at `f990dac`)

### Fixed — 2026-12-24 Production Incident Recovery
- Fixed Algolab FX dot thousands separator (`25.719`) in `src/petrotwin/collectors/fx.py` and resilient COMECO table anchors in `src/petrotwin/collectors/comeco.py`.
- Hardened `src/petrotwin/data/pipeline.py` (Last Known Good FX preservation) and `src/petrotwin/data/mysql_loader.py` (Data Quality Gate blocking publication when Brent, USD/VND, or any of the 4 target fuel products is missing).
- Separated FastAPI `/live`, `/health` (HTTP 200 `degraded` on freshness errors), and `/ready` (HTTP 503 when not ready).
