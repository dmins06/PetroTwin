# Pull Request — PetroTwin V2: Unified Pipeline, Tax Policy Engine, SARIMAX-Only Architecture & E10 Cold-Start

**Source Branch:** `feat/v2-historical-tax-data` → **Target Branch:** `main`  
**Release Decision:** `READY WITH DOCUMENTED LIMITATIONS`

## Summary of Changes
1. **Unified Bronze–Silver–Gold Data Pipeline (8 Sources):**
   - Integrated verified historical Vietnam fuel tax policies (`2018-08-21` → present, 29 official sources, 316 policies including Decision `482/QĐ-TTg`), EIA/FRED WTI Spot (`DCOILWTICO`, preserving April 2020 `-36.98`), and modular Bronze–Silver–Gold pipeline (`src/petrotwin/unified/`, CLI `petrotwin-unified`, 100% byte-for-byte reproducible Gold `d15f0bcb467f88f56f75`).
2. **SARIMAX-Only Architecture & Complete XGBoost/SHAP Removal:**
   - Removed `XGBoostModel`, `XGBoostSHAPExplainer`, `configs/xgboost.yaml`, and `xgboost`/`shap` dependencies from `pyproject.toml`, `render.yaml`, and GitHub Actions.
   - Preserved `bog_logistic_regression` and `bog_scenario_median` byte-for-byte; kept Liquid Glass UI intact with SARIMAX badge.
3. **Rule-Based Tax Policy Engine & FastAPI V2 Endpoints:**
   - Implemented `src/petrotwin/tax_engine/` (Method B Incremental Policy Adjustment, anti-double-counting `delta = 0` on unchanged cycles, never substitutes MFN for unverified weighted-average import duty).
   - Added backward-compatible `GET /api/v1/tax-policy/{product_id}` (with `e10_release_policy`) and `POST /api/v1/tax-scenario`.
4. **SARIMAX V2 Optimization, W4 State Manager & E10 Cold-Start:**
   - S0–S8 Ablation (`S8` wins validation `MAE 285.99`, `-12.6%` vs `S4`); Window Optimization `W0–W5` (`W4` wins validation `MAE 273.09`, `9.4×` faster than `W0`, beating sliding windows `W1–W3` by `12–14.5%`).
   - Implemented production W4 `SARIMAXStateManager` (`src/petrotwin/models/sarimax/state_manager.py`: thread-safe `RLock`, actual-only, idempotent, restart-deterministic checkpointing & rollback).
   - E10 Cold-Start (`E10-T4`/`EW1`: `MAE 883.34 VND/L`, `-19.1%` vs Naive, `status = provisional`, zero synthetic history).
5. **11 Executed Jupyter Research Notebooks (`notebooks/01..11_*.ipynb`):**
   - Isolated under `[project.optional-dependencies] research` (never installed on Render), 12 PNG research figures exported.

## Verification & Test Summary
- **Backend / V2 / BOG / W4 / Notebook pytest suite:** **334 passed, 0 failed** (with `xgboost` & `shap` uninstalled).
- **Frontend:** **16/16 Vitest PASS**, `tsc --noEmit` 0 errors, `next build` PASS.
- **Secrets Scan & Render Hygiene:** 0 secrets found; `render.yaml` excludes `jupyter`, `matplotlib`, `seaborn`, `plotly`, `xgboost`, `shap`.

## TiDB Migration Order (Run ONLY After Approval)
1. `database/mysql/008_tax_policy_tables.sql`
2. `database/mysql/009_wti_and_crude_oil_tables.sql`
3. `database/mysql/010_unified_dataset_registry.sql`

## Rollback Plan (< 2 minutes)
- Repoint `model_registry` active entry to `petrotwin-m4-v1@1.0.0` and `dataset_current_pointer` to `e812a2fab05ff890d607`.

See full rollout & approval gate in `docs/V2_RELEASE_READINESS_REPORT.md` and `docs/V2_PRODUCTION_ROLLOUT_PLAN.md`.
