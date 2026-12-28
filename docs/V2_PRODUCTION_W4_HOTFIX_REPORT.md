# PetroTwin V2 — Production SARIMAX W4 & E10 EW1 Integration Hotfix Report

- **Branch:** `fix/v2-production-w4-state-integration`
- **Base Commit:** `17b52a4275407af3950b28ebf9fa15f020e0b3c6` (`main`)
- **Active Model Package:** `petrotwin-v2-sarimax-candidate@2.0.0` (no model retraining or artifact promotion performed in this hotfix)
- **Date:** 2026-12-28

---

## 1. Root Cause Analysis

Production audit of `petrotwin-v2-sarimax-candidate@2.0.0` confirmed severe **Training-Serving Skew** between the research evaluation (`W4_fixed_state_update` / `EW1_fixed_transfer_state_update`) and live serving:

1. **Frozen SARIMAX Kalman State (Missing W4 State Update):**
   - `v2_builder.py` fits per-product SARIMAX models on the development split (`<= 2025-12-31`).
   - `SARIMAXStateManager` (`src/petrotwin/models/sarimax/state_manager.py`) implemented W4 `.append(..., refit=False)`, but was **never imported or invoked** by `v2_loader.py` or `backend/app/service.py` (it was only exercised in standalone unit tests).
   - `v2_loader.py` called `bundle["fitted_result"].get_forecast(...)` directly on the frozen `2025-12-31` state, ignoring all **60 verified 2026 official MOIT/COMECO price cycles**.
2. **Stale Tax Policy Engine Reference Date (Compounding Phantom Tax Cut):**
   - `v2_loader.py` passed `reference_date = bundle["last_observed_date"]` (`2025-12-31`) to `TaxPolicyEngine.compute_policy_delta(..., target_date="2026-12-31")`.
   - This caused the Tax Policy Engine to subtract the entire 2026 statutory tax reduction (EPT + VAT cuts) against a stale `2025-12-31` baseline instead of comparing `2026-12-24 -> 2026-12-31` (where the verified policy delta is `0.00 VND`).
   - Furthermore, `v2_loader.py` previously wrapped `compute_policy_delta` in `except Exception: pass`, silently swallowing tax engine failures.
3. **E10 RON95 Cold-Start Heuristic Skew:**
   - `v2_loader.py` replaced the evaluated `EW1` / `E10-T4` calibrated transfer with a hardcoded `ron95_last_price - 535.0` offset anchored to RON95's `2025-12-31` price, and used live `fx_val` as `x_ref` instead of the last actual E10 cycle's exogenous state.
4. **Hardcoded Market Feature Defaults:**
   - `v2_loader.py` contained hardcoded fallback market values (`brent=75.0`, `wti=71.0`, `spread=4.0`, `return=0.0`, `vol=0.015`) and read `crude_oil_daily.csv` without strict point-in-time `available_at <= forecast_cutoff` filtering.

### Exact Decomposition of Diesel 0.001S-V Discrepancy (`24,450 VND/L` vs `19,193.44 VND/L`)

Reproduced directly against `17b52a4` with market inputs `Brent = $93.05 (2026-12-22)`, `WTI = $86.64`, `USD/VND = 25,713 (2026-12-24)` for target cycle `2026-12-31T15:00:00+07:00`:

| Component | Value (VND/L) | Contribution to Distortion |
| --- | ---: | ---: |
| Latest verified official actual (`2026-12-24`) | `24,450.00` | — |
| Raw SARIMAX(0,1,0) from frozen `2025-12-31` state (`17,950`) | `21,808.92` | **`-2,641.08`** (60 missed 2026 cycles) |
| Tax Engine delta (`ref=2025-12-31 -> 2026-12-31`: EPT `-1,000`, VAT `-1,615.48`) | `-2,615.48` | **`-2,615.48`** (stale reference date) |
| **Pre-Hotfix Production Forecast** | **`19,193.44`** | **`-5,256.56` total skew** |
| **Post-Hotfix W4 Forecast (`ref=2026-12-24`, `state_version=60`, `tax_delta=0.00`)** | **`24,450.00`** | **Skew eliminated** |

> Note: The difference between a forecast and the previous cycle's price is **not** treated as actual error for the unpublished `2026-12-31` cycle. Historical error metrics below are evaluated strictly on the 2026 verified official cycles.

---

## 2. Before vs After Architecture

```mermaid
flowchart LR
    subgraph Before["Before Hotfix (Skewed)"]
        A1[API / Trigger] --> B1[v2_loader.py]
        B1 --> C1["Frozen 2025-12-31 bundle.fitted_result"]
        B1 --> D1["Hardcoded E10 = RON95_2025 - 535"]
        C1 --> E1["Tax Engine (ref=2025-12-31, silent except)"]
        D1 --> E1
    end

    subgraph After["After Hotfix (W4 + EW1 Integrated)"]
        A2[API / Trigger / Reconcile] --> S2["service.sync_model_state()"]
        S2 --> M2["PointInTimeMarketFeatureStore (available_at <= cutoff)"]
        S2 --> W4["SARIMAXStateManager (W4 refit=False, RLock)"]
        S2 --> EW1["E10TransferStateManager (EW1 actual-only, provisional)"]
        W4 <--> P2["Dual Persistence: TiDB/SQLite sarimax_state_ledger + Atomic JSON Checkpoint"]
        EW1 <--> P2
        W4 --> T2["TaxPolicyEngine (ref=state.last_observed_date, as_of=cutoff, loud errors)"]
        EW1 --> T2
        T2 --> O2["Unified Forecast + /status & /api/v1/monitoring/model-state"]
    end
```

---

## 3. Files Changed

| File | Summary of Changes |
| --- | --- |
| `src/petrotwin/models/sarimax/state_manager.py` | Enhanced `SARIMAXStateManager` with strict W4 parameter-freeze assertion (`np.allclose` vs base bundle), chronological batch `sync_actual_observations(..., as_of_utc=...)`, dual persistence (DB ledger + atomic JSON checkpoint), and 14-field MLOps diagnostics; added `E10TransferStateManager` implementing exact `EW1` / `E10-T4` calibrated transfer. |
| `src/petrotwin/models/packaging/v2_loader.py` | Replaced direct `fitted_result.get_forecast(...)` and hardcoded E10 `-535` heuristic with `SARIMAXStateManager` and `E10TransferStateManager`; added `PointInTimeMarketFeatureStore` matching `unified/alignment.py` (removed all hardcoded market defaults); wired `TaxPolicyEngine` with updated `last_observed_date` reference, point-in-time `as_of_date`, and loud error propagation. |
| `src/petrotwin/models/packaging/loader.py` | Forwarded optional `checkpoint_dir`, `ledger_store`, `raw_dir`, and `tax_policy_csv` into `load_v2_model_package`. |
| `database/mysql/011_sarimax_state_ledger.sql` | Added non-destructive, idempotent TiDB/MySQL migration for `sarimax_state_ledger` versioned by `(package_id, product_id, base_artifact_sha256, event_key)`. |
| `src/petrotwin/db/tidb.py` | Added `ensure_state_ledger_table`, `load_state_ledger_events`, and atomic `save_state_ledger_events` to `TiDBForecastLogStore`. |
| `src/petrotwin/monitoring/forecast_log.py` | Added `sarimax_state_ledger` table and matching `load_state_ledger_events` / `save_state_ledger_events` methods to SQLite `ForecastLogStore`. |
| `backend/app/service.py` | Wired `sync_model_state()` on package activation, before `predict_unified()`, and after `run_reconciliation()`; exposed `get_model_state_diagnostics()` in `/status` and distinguished `package_loaded` vs `model_state_synced` in `/health`. |
| `backend/app/main.py` | Added `GET /api/v1/monitoring/model-state` diagnostics endpoint. |
| `backend/app/schemas.py` | Added optional `model_state_synced` and `state_freshness_status` fields to `HealthResponse`. |
| `tests/integration/test_v2_production_w4_hotfix.py` | Added end-to-end integration tests covering W4 state replay, parameter freeze, idempotency, Render restart recovery from DB ledger, zero data leakage, What-If non-mutation, Tax reference date, E10 EW1 constraints, BOG preservation, and Notebook-to-API parity. |
| `tests/unit/test_v2_rollout_readiness.py` | Added `011_sarimax_state_ledger.sql` to non-destructive migration idempotency check. |

---

## 4. Before vs After Benchmark (2026 Verified Official Cycles & `2026-12-31` Forecast)

Evaluated chronologically across all verified 2026 official cycles (strictly point-in-time `available_at <= forecast_cutoff`):

| Product | Strategy | Replayed (2026) | State Cutoff (After) | Last Actual (VND) | Forecast Before (2026-12-31) | Forecast After (2026-12-31) | Baseline SARIMAX | Tax Adj (VND) | 2026 MAE Before -> After | 2026 RMSE Before -> After | 2026 DA Before -> After | Mean Latency |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | --- | --- | ---: |
| `diesel_0001s_v` | `W4_fixed_state_update` | 60 | `2026-12-24` | `24,450.00` | `19,193.44` | **`24,450.00`** | `24,450.00` | `0.00` | `8,115.64` -> **`1,366.23`** (-83.2%) | `9,339.22` -> **`2,302.37`** | `61.67%` -> **`68.33%`** | `7.55 ms` |
| `diesel_005s_ii` | `W4_fixed_state_update` | 60 | `2026-12-24` | `22,350.00` | `18,200.44` | **`22,170.86`** | `22,170.86` | `0.00` | `7,791.81` -> **`1,437.77`** (-81.5%) | `9,108.87` -> **`2,323.39`** | `58.33%` -> **`66.67%`** | `6.15 ms` |
| `gasoline_e5_ron92_ii` | `W4_fixed_state_update` | 60 | `2026-12-24` | `17,900.00` | `18,123.79`* | **`17,900.00`** | `17,900.00` | `0.00` | `2,764.33` -> **`970.81`** (-64.9%) | `3,404.96` -> **`1,439.43`** | `63.33%` -> **`73.33%`** | `5.93 ms` |
| `gasoline_e10_ron95_iii` | `EW1_fixed_transfer_state_update` (provisional) | 60 (83 total) | `2026-12-24` | `18,630.00` | `15,013.89`* | **`18,630.00`** | `18,630.00` | `0.00` | `6,674.96` -> **`949.16`** (-85.8%) | `7,557.57` -> **`1,439.31`** | `50.00%` -> **`73.33%`** | `3.60 ms` |
| `gasoline_ron95_iii` | `W4_fixed_state_update` (discontinued after May 2026) | 28 | `2026-05-28` | `24,150.00` | `18,692.44` | **`22,699.35`** | `22,699.35` | `0.00` | `2,922.95` -> **`1,359.85`** (-53.5%) | `3,725.64` -> **`2,023.70`** | `57.14%` -> **`71.43%`** | `5.73 ms` |
| `kerosene_ko` | `W5b_periodic_refit_8` (manifest strategy preserved; online W4 `refit=False`) | 10 | `2026-03-07` | `35,090.00` | `18,873.72` | **`34,370.39`** | `37,768.02` | `-3,397.63` | `2,393.18` -> **`1,405.76`** (-41.3%) | `5,254.56` -> **`2,751.73`** | `70.00%` -> **`90.00%`** | `5.89 ms` |

*\*In the pre-hotfix API response, `gasoline_e5_ron92_ii` (`18,123.79`) and `gasoline_e10_ron95_iii` (`15,013.89`) triggered `enforce_gasoline_e5_below_e10` midpoint clamping to `16,568.34` and `16,569.34`. Post-hotfix, `E5 (17,900.00) < E10 (18,630.00)` holds naturally without clamping.*

---

## 5. Verification & Test Results

- **V2 Hotfix Integration & Regression Suite:**
  - `tests/integration/test_v2_production_w4_hotfix.py` — **6/6 PASSED**
  - `tests/unit/test_v2_rollout_readiness.py` — **5/5 PASSED**
  - `tests/unit/test_v2_tax_engine_and_sarimax.py` — **PASSED**
  - `tests/unit/test_deployment_and_frontend_contract.py` — **PASSED**
  - `tests/unit/test_tax_pipeline.py` — **PASSED**
  - `tests/unit/test_wti_and_crude_oil.py` — **PASSED**
- **Environment Notes (No Fabricated Results):**
  - This remote devbox runs Python `3.12.16` (whereas Render and GitHub Actions run Python `3.13.15` per `render.yaml` and `.github/workflows/petrotwin-update.yml`). Legacy V1 `petrotwin-m4-v1` tests enforcing `python_version == 3.13.x` in `verify_dependencies()` cannot run on Python `3.12.16` without weakening strict dependency checks (which was intentionally **not** weakened).
  - Live TiDB Cloud credentials (`PETROTWIN_DB_HOST`, `PETROTWIN_DB_USER`, `PETROTWIN_DB_PASSWORD`) are not present in this remote devbox; TiDB persistence logic and migration `011_sarimax_state_ledger.sql` were verified via SQLAlchemy DDL/query inspection and idempotency tests, and SQLite ledger recovery was verified end-to-end.
  - `frontend/node_modules` is not pre-installed in this remote devbox (`next: not found`), and **zero frontend files were modified**, preserving the Liquid Glass UI and all existing API response contracts.

---

## 6. Remaining Limitations

1. **Per-Product Periodic Refit (`kerosene_ko` / `W5b_periodic_refit_8`):** In accordance with `configs/mlops.yaml` (`auto_retrain_on_new_data: false`, `require_human_approval: true`), online inference performs `refit=False` state updates only and never triggers automatic parameter refits without human approval. `kerosene_ko` also has no official COMECO observations after `2026-03-07`.
2. **E10 RON95 Provisional Status:** `gasoline_e10_ron95_iii` remains `provisional=True` (`approved_for_production_promotion=false`) under `EW1_fixed_transfer_state_update` until independent E10 SARIMAX validation gates pass.
3. **Unverified Weighted-Average Import Duty:** `TaxPolicyEngine` continues to refuse substituting MFN ceiling rates for unverified quarterly weighted-average import duty.

---

## 7. Deployment Checklist

1. Review and approve Pull Request on GitHub (`fix/v2-production-w4-state-integration` -> `main`).
2. After merge, apply idempotent TiDB migration `database/mysql/011_sarimax_state_ledger.sql` (also auto-created via `ensure_state_ledger_table()` on first sync if permissions allow).
3. Trigger Render redeploy of `petrotwin-api` (Python `3.13.15`).
4. Verify post-deploy endpoints:
   - `GET /health` -> `"package_loaded": true`, `"model_state_synced": true`, `"state_freshness_status": "up_to_date"`.
   - `GET /api/v1/monitoring/model-state` -> `state_lag_cycles == 0`, `last_observed_date` matches latest official MOIT/COMECO cycle, `tax_reference_date` matches `last_observed_date[:10]`.
   - `POST /api/v1/forecast` (with `persist_to_log: false`) -> verify Diesel 0.001S-V and all active products are anchored to the latest 2026 official cycle.
5. Verify scheduled `.github/workflows/petrotwin-update.yml` run completes cleanly on `main`.

---

## 8. Rollback Plan

- **Application Rollback:** Revert the hotfix merge commit on `main` and redeploy `petrotwin-api` on Render.
- **Database Safety:** `011_sarimax_state_ledger.sql` is strictly additive (`CREATE TABLE IF NOT EXISTS sarimax_state_ledger`); rolling back application code requires **no** destructive schema changes.
- **Model Registry Safety:** `artifacts/models/petrotwin-v2/` and `artifacts/models/registry.json` were not mutated or overwritten; instant rollback to `petrotwin-m4-v1` remains intact.
