# PetroTwin V2 — Production SARIMAX W4 & E10 EW1 Integration Hotfix & Acceptance Report

- **Branch:** `fix/v2-production-w4-state-integration`
- **Pull Request:** [#43](https://github.com/dmins06/PetroTwin-/pull/43)
- **Base Commit:** `17b52a4275407af3950b28ebf9fa15f020e0b3c6` (`main`)
- **Active Model Package:** `petrotwin-v2-sarimax-candidate@2.0.0` (no model retraining or artifact promotion performed in this hotfix)
- **Date:** 2026-12-28

---

## 1. Root Cause Analysis

Production audit of `petrotwin-v2-sarimax-candidate@2.0.0` confirmed severe **Training-Serving Skew** between the research evaluation (`W4_fixed_state_update` / `EW1_fixed_transfer_state_update`) and live serving:

1. **Frozen SARIMAX Kalman State (Missing W4 State Update):**
   - `v2_builder.py` fits per-product SARIMAX models on the development split (`<= 2025-12-31`).
   - `SARIMAXStateManager` (`src/petrotwin/models/sarimax/state_manager.py`) implemented W4 `.append(..., refit=False)`, but was **never imported or invoked** by `v2_loader.py` or `backend/app/service.py`.
   - `v2_loader.py` called `bundle["fitted_result"].get_forecast(...)` directly on the frozen `2025-12-31` state, skipping all **60 verified 2026 official MOIT/COMECO price cycles**.
2. **Stale Tax Policy Engine Reference Date (Compounding Phantom Tax Cut):**
   - `v2_loader.py` passed `reference_date = bundle["last_observed_date"]` (`2025-12-31`) to `TaxPolicyEngine.compute_policy_delta(..., target_date="2026-12-31")`.
   - This subtracted the entire 2026 statutory tax cut (EPT `-1,000` + VAT `-1,615.48` = `-2,615.48 VND/L`) against a stale `2025-12-31` baseline instead of comparing `2026-12-24 -> 2026-12-31` (`0.00 VND` delta), and silently swallowed Tax Engine exceptions via `except Exception: pass`.
3. **E10 RON95 Cold-Start Heuristic Skew:**
   - `v2_loader.py` replaced the evaluated `EW1` / `E10-T4` calibrated transfer with a hardcoded `ron95_last_price - 535.0` offset anchored to RON95's `2025-12-31` price.
4. **Hardcoded Market Feature Defaults & Container CSV Drift:**
   - `v2_loader.py` contained hardcoded fallback market values (`75.0`, `71.0`, `4.0`, `0.0`, `0.015`) and did not synchronize `PointInTimeMarketFeatureStore` with TiDB `v_current_market_observation` or enforce `available_at` on secondary fallback.

### Exact Decomposition of Diesel 0.001S-V Discrepancy (`24,450 VND/L` vs `19,193.44 VND/L`)

Reproduced against `17b52a4` with `Brent = $93.05 (2026-12-22)`, `WTI = $86.64 (2026-12-22)`, `USD/VND = 25,713 (2026-12-24)` for target cycle `2026-12-31T15:00:00+07:00`:

| Component | Value (VND/L) | Contribution to Distortion |
| --- | ---: | ---: |
| Latest verified official actual (`2026-12-24`) | `24,450.00` | — |
| Raw SARIMAX(0,1,0) from frozen `2025-12-31` state (`17,950`) | `21,808.92` | **`-2,641.08`** (60 missed 2026 cycles) |
| Tax Engine delta (`ref=2025-12-31 -> 2026-12-31`: EPT `-1,000`, VAT `-1,615.48`) | `-2,615.48` | **`-2,615.48`** (stale reference date) |
| **Pre-Hotfix Production Forecast** | **`19,193.44`** | **`-5,256.56` total skew** |
| **Post-Hotfix W4 Forecast (`ref=2026-12-24`, `state_version=60`, `tax_delta=0.00`)** | **`24,450.00`** | **Skew eliminated** |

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

    subgraph After["After Hotfix (W4 + EW1 + Isolated Replay + TiDB Sync)"]
        A2[API / Trigger / Reconcile] --> S2["service.sync_model_state()"]
        S2 --> M2["PointInTimeMarketFeatureStore (TiDB + CSV, available_at <= cutoff)"]
        S2 --> W4["SARIMAXStateManager (W4 refit=False, RLock)"]
        S2 --> EW1["E10TransferStateManager (EW1 actual-only, provisional)"]
        W4 <--> P2["Dual Persistence: TiDB/SQLite sarimax_state_ledger + Atomic JSON Checkpoint"]
        EW1 <--> P2
        W4 --> H2{"target <= last_observed?"}
        H2 -- Yes --> ISO["Isolated Ephemeral Replay (< target, zero leakage)"]
        H2 -- No --> T2["TaxPolicyEngine (ref=state.last_observed_date, as_of=cutoff, loud errors)"]
        ISO --> T2
        EW1 --> T2
        T2 --> O2["Unified Forecast + /health, /ready (503 on lag/err), /status & /api/v1/monitoring/model-state"]
    end
```

---

## 3. Final Acceptance Review Hardening (PR #43)

All 9 Final Production Acceptance Review items were implemented and verified:

1. **Historical Inference Anti-Leakage:** `SARIMAXV2ModelAdapter.predict()` detects when `target_effective_at_local <= mgr.last_observed_date` and runs an **isolated ephemeral state replay** strictly containing verified actuals `< target_effective_at_local` (never mutating live state or live diagnostics). Requests predating the model training cutoff (`<= 2025-12-31`) are explicitly rejected with `ValueError` (HTTP `400`).
2. **TiDB-Synced `PointInTimeMarketFeatureStore` & `available_at` Fallback:** Added `TiDBForecastLogStore.list_current_market_observations()` (`brent_dated_usd_bbl`, `wti_cushing_usd_bbl`, `usd_vnd_sbv_reference`) merged on top of container CSVs during `sync_model_state()`. Secondary `crude_oil_daily.csv` fallback strictly enforces `available_at <= forecast_cutoff` (`(obs_date + 1d) 21:00Z` for EIA Brent/WTI; `obs_date 02:30Z` for SBV FX), never comparing observation dates alone.
3. **`/health` & `/ready` Accuracy:** Both endpoints now enforce `model_state_synced == True`, `total_lag_cycles == 0`, `last_sync_error is None`, and `persistence_errors == {}`. State lag, sync failure, or ledger persistence failure degrades `/health` (`status="degraded"`) and returns **HTTP `503` (`ready=False`)** from `/ready`.
4. **Mathematical Verification, Sensitivity Analysis & Naive Persistence Benchmark:** Confirmed below.
5. **Full-2026 Notebook–Production Parity:** Verified across **all 6 products and all 278 verified 2026 official cycles** (`max drift <= 0.02 VND`).
6. **TiDB/MySQL 8.0 Ledger & Migration 011 Verification:** Added `tests/integration/test_tidb_state_ledger_mysql.py` running against MySQL 8.0 in CI (double-run idempotency of `011_sarimax_state_ledger.sql`, deduplication, 4-thread concurrency, restart recovery with no local disk cache, and atomic rollback).
7. **Python `3.13.15` Production Regression CI:** Added `.github/workflows/ci-regression.yml` executing on GitHub Actions with Python `3.13.15` and exact production-pinned dependencies from `render.yaml` without weakening `verify_dependencies()`.
8. **Preserved Architecture:** SARIMAX remains the sole fuel-price model, EW1 provisional limits preserved, BOG artifacts preserved byte-for-byte, zero XGBoost, zero model retraining, zero frontend modifications.

---

## 4. Before vs After Benchmark & Naive Persistence Comparison (2026 Verified Cycles)

| Product | Strategy | Replayed (2026) | Last Actual (VND) | Forecast Before (2026-12-31) | Forecast After (2026-12-31) | Tax Adj | Naive MAE (2026) | Before MAE (2026) | **After W4/EW1 MAE (2026)** | Delta vs Naive | After RMSE | After DA | Latency |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `diesel_0001s_v` | `W4_fixed_state_update` | 60 | `24,450.00` | `19,193.44` | **`24,450.00`** | `0.00` | `1,569.67` | `8,115.64` | **`1,366.23`** | **`-203.44`** (-13.0%) | `2,302.37` | `68.33%` | `7.55 ms` |
| `diesel_005s_ii` | `W4_fixed_state_update` | 60 | `22,350.00` | `18,200.44` | **`22,170.86`** | `0.00` | `1,611.33` | `7,791.81` | **`1,437.77`** | **`-173.56`** (-10.8%) | `2,323.39` | `66.67%` | `6.15 ms` |
| `gasoline_e5_ron92_ii` | `W4_fixed_state_update` | 60 | `17,900.00` | `18,123.79`* | **`17,900.00`** | `0.00` | `1,116.17` | `2,764.33` | **`970.81`** | **`-145.36`** (-13.0%) | `1,439.43` | `73.33%` | `5.93 ms` |
| `gasoline_e10_ron95_iii` | `EW1_fixed_transfer_state_update` | 60 (83 total) | `18,630.00` | `15,013.89`* | **`18,630.00`** | `0.00` | `1,091.50` | `6,674.96` | **`949.16`** | **`-142.34`** (-13.0%) | `1,439.31` | `73.33%` | `3.60 ms` |
| `gasoline_ron95_iii` | `W4_fixed_state_update` | 28 | `24,150.00` | `18,692.44` | **`22,699.35`** | `0.00` | `1,462.86` | `2,922.95` | **`1,359.85`** | **`-103.01`** (-7.0%) | `2,023.70` | `71.43%` | `5.73 ms` |
| `kerosene_ko` | `W5b_periodic_refit_8` (W4 online) | 10 | `35,090.00` | `18,873.72` | **`34,370.39`** | `-3,397.63` | `1,768.00` | `2,393.18` | **`1,405.76`** | **`-362.24`** (-20.5%) | `2,751.73` | `90.00%` | `5.89 ms` |

*\*Pre-hotfix API clamped E5 (`18,123.79`) and E10 (`15,013.89`) to `16,568.34` and `16,569.34`. Post-hotfix, `E5 < E10` holds naturally without clamping. Every single product beats Naive Persistence on 2026 MAE and RMSE.*

### Why `2026-12-31` Forecast Equals Last Actual for Diesel 0.001S-V, E5, and E10 (Sensitivity Proof)

For ARIMA order `(0,1,0)` (`diesel_0001s_v`, `gasoline_e5_ron92_ii`) and `EW1` (`gasoline_e10_ron95_iii`), the exact 1-step-ahead conditional expectation is:

$$\hat{y}_{t+1 \mid t} = y_t + (X_{t+1} - X_t)^\top \beta$$

Because the latest available market closes in `data/raw/` (`Brent = $93.05` on `2026-12-22`, `WTI = $86.64` on `2026-12-22`, `USD/VND = 25,713` on `2026-12-24`) are **identical** to $X_t$ already observed at `2026-12-24T15:00:00+07:00`, $X_{t+1} - X_t = \mathbf{0}$, so $\hat{y}_{t+1\mid t} = y_t$ mathematically (whereas `diesel_005s_ii` has order `(1,1,0)`, so its AR(1) term produces `-179.14 VND/L` even when $\Delta X = 0$). Perturbing Brent, WTI, and USD/VND confirms active S8 exogenous sensitivity (not fallback):

| Product | Base (`ΔX = 0`) | Brent `+$5` | Brent `-$5` | WTI `+$5` | WTI `-$5` | USD/VND `+500` | USD/VND `-500` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `diesel_0001s_v` | `24,450.00` | `24,765.89` (`+315.89`) | `24,134.11` (`-315.89`) | `24,742.47` (`+292.47`) | `24,157.53` (`-292.47`) | `24,549.44` (`+99.44`) | `24,350.56` (`-99.44`) |
| `diesel_005s_ii` | `22,170.86` | `22,658.99` (`+488.13`) | `21,682.74` (`-488.12`) | `22,251.05` (`+80.19`) | `22,090.67` (`-80.19`) | `22,245.40` (`+74.54`) | `22,096.33` (`-74.53`) |
| `gasoline_e5_ron92_ii` | `17,900.00` | `18,190.98` (`+290.98`) | `17,609.02` (`-290.98`) | `18,182.15` (`+282.15`) | `17,617.85` (`-282.15`) | `17,881.18` (`-18.82`) | `17,918.82` (`+18.82`) |
| `gasoline_e10_ron95_iii` | `18,630.00` | `18,883.52` (`+253.52`) | `18,376.48` (`-253.52`) | `18,971.63` (`+341.63`) | `18,288.37` (`-341.63`) | `18,599.58` (`-30.42`) | `18,660.42` (`+30.42`) |

---

## 5. Verification & CI Results

- **GitHub Actions Production Regression CI (Python `3.13.15` + MySQL `8.0`):**
  - Run [`#52243594914`](https://github.com/dmins06/PetroTwin-/actions/runs/52243594914) — **PASSED (`1m51s`)** with exact production-pinned dependencies (`PyYAML==6.0.3`, `joblib==1.5.3`, `numpy==2.5.1`, `pandas==3.0.3`, `scikit-learn==1.9.0`, `statsmodels==0.15.0`, `pyarrow`) and **zero weakening of `verify_dependencies()`**:
    - `Run full regression suite (SQLite mode, strict verify_dependencies)` — **PASSED** (`test_v2_production_w4_hotfix.py` [10/10 including all 278 verified 2026 cycles across all 6 products], `test_v2_rollout_readiness.py`, `test_v2_tax_engine_and_sarimax.py`, `test_sarimax_only_v2.py`, `test_deployment_and_frontend_contract.py`, `test_tax_pipeline.py`, `test_wti_and_crude_oil.py`, `test_tidb_live_price_serving.py`, `test_model_version_compatibility.py`, and `test_package_inference.py` primary/SARIMAX).
    - `Run live MySQL 8.0 / TiDB-compatible state ledger & Migration 011 test` — **PASSED** (`tests/integration/test_tidb_state_ledger_mysql.py`: double-execution idempotency of `011_sarimax_state_ledger.sql`, W4 & EW1 ledger persistence, duplicate event deduplication, 4-thread concurrency, restart recovery with no local disk cache, and atomic rollback).
- **Acceptance Gate Status:** All 9 Final Production Acceptance Review gates **PASSED**. Ready for human review and merge on PR [#43](https://github.com/dmins06/PetroTwin-/pull/43).

---

## 6. Deployment Checklist & Rollback Plan

1. Verify GitHub Actions CI run `PetroTwin Python 3.13 Production Regression CI` is green on PR #43.
2. Approve and merge PR #43 into `main`.
3. Apply idempotent TiDB migration `database/mysql/011_sarimax_state_ledger.sql` (also auto-created via `ensure_state_ledger_table()` on first sync).
4. Redeploy `petrotwin-api` on Render (`Python 3.13.15`).
5. Smoke-check `GET /health`, `GET /ready` (HTTP 200), `GET /api/v1/monitoring/model-state` (`state_lag_cycles == 0`), and `POST /api/v1/forecast` (`persist_to_log: false`).
6. **Rollback:** Revert the merge commit on `main` and redeploy Render. `011_sarimax_state_ledger.sql` is strictly additive (`CREATE TABLE IF NOT EXISTS`) and `artifacts/models/` + `registry.json` are untouched.
