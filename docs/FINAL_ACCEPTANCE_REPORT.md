# PetroTwin V2 — Final Pipeline Acceptance, SARIMAX-Only Design & Tax Engine Handoff

**Branch:** `feat/v2-historical-tax-data`  
**Status:** `PASS — READY FOR REVIEW` (No push, no `main` merge, no production deployment, no model retraining)  
**Architecture Definition:** *PetroTwin V2 is a SARIMAX-based fuel price forecasting system enhanced with market exogenous variables and a rule-based tax policy engine.*

---

## 1. Executive Summary

| Gate / Criterion | Status | Evidence |
|---|---|---|
| Unified Bronze–Silver–Gold Pipeline (8 data sources) | **PASS** | `src/petrotwin/unified/`, CLI `petrotwin-unified`, `dataset_id = d15f0bcb467f88f56f75` |
| Dataset Reconciliation (`1,490` vs `1,426` + `9` inference) | **PASS** | Exact 64-row difference accounted for (`32 fuel_oil_35s` + `32 fuel_oil_3s` zero-price quarantined) |
| Byte-for-Byte Reproducibility (2 independent builds) | **PASS** | 5/5 Gold CSV files have 100% identical SHA-256 across isolated runs |
| Historical Tax Data (2018-08-21 → present, incl. Decision `482/QĐ-TTg`) | **PASS (with documented limitation)** | 29 official sources, 316 policies (306 verified, 10 unverified `weighted_average_actual` kept `NULL/unverified`, 0 conflicts) |
| Crude Oil Data (`DCOILBRENTEU` + `DCOILWTICO`, April 2020 `-36.98`) | **PASS** | 2,175 Brent + 2,084 WTI spot sessions; April 2020 negative price preserved; no synthetic OHLC/volume |
| SARIMAX-Only Architecture & Complete XGBoost Removal | **PASS** | Zero `xgboost` / `shap` in runtime, configs, API, frontend, `pyproject.toml`, `render.yaml`, GitHub Actions |
| Regression & Frontend Verification | **PASS** | **257/257 pytest PASS** (with `xgboost` & `shap` uninstalled) + **16/16 Vitest PASS** + `tsc` & `next build` PASS |
| TiDB Migrations `008`, `009`, `010` | **PASS (staged)** | Idempotent DDL verified in unit tests; production TiDB untouched awaiting approval |

---

## 2. Dataset Reconciliation (`1,490` Fuel Cycles vs `1,426` Labeled Gold Rows)

| Dataset | Unique `(fuel_type, date)` Keys | Rows | Notes |
|---|---:|---:|---|
| `data/processed/crude_oil_fuel_cycle.csv` | 1,490 | 1,490 | All historical cycle rows before zero-price quarantine |
| `unified_all_features.csv` (Gold labeled) | 1,426 | 1,426 | Positive verified retail prices (`price > 0`) |
| — `unified_training_dataset.csv` | 985 | 985 | Chronological training split (`< 2025-01-01`) |
| — `unified_validation_dataset.csv` | 163 | 163 | Chronological validation split (`2025-01-01 .. 2025-12-31`) |
| — `unified_test_dataset.csv` | 278 | 278 | Chronological test split (`>= 2026-01-01`, locked) |
| `unified_inference_dataset.csv` | 9 | 9 | Latest cycle per product; **NO `target_fuel_price` column** (46 cols vs 47 cols) |
| **Excluded difference (`1,490 - 1,426`)** | **64** | **64** | **0 missing valid rows; 0 silent drops** |

### Exact Breakdown of the 64 Excluded Rows
All 64 excluded rows originate from `data/raw/data_price_petro.csv` during `2018-08-22` to `2019-11-30` with `price_vnd = 0` (unquoted/placeholder zeros quarantined by `src/petrotwin/unified/alignment.py::_load_fuel_events`):
- `fuel_oil_35s`: **32 rows** (`2018-08-22` → `2019-11-30`), `reason = zero_or_non_positive_price_quarantined`, `verification_status = quarantined`.
- `fuel_oil_3s`: **32 rows** (`2018-08-22` → `2019-11-30`), `reason = zero_or_non_positive_price_quarantined`, `verification_status = quarantined`.

---

## 3. Byte-for-Byte Dataset Reproducibility Verification

Two independent builds of `build_unified_dataset()` into isolated temporary directories produced identical `dataset_id = d15f0bcb467f88f56f75` and **100% byte-identical SHA-256 checksums** across all 5 Gold CSV files:

| Gold Artifact | Rows | Cols | SHA-256 (Run 1 == Run 2) | Exact Match |
|---|---:|---:|---|---|
| `unified_all_features.csv` | 1,426 | 47 | `9c646a52855e0788f28199a3b0011d66f9bd9b115a37e98ba833834f38e0f3e3` | **YES** |
| `unified_training_dataset.csv` | 985 | 47 | `b676b801ec5abfb2d2cb6f11e275a466865d56015bf9eec5af44966e6a9a2ec7` | **YES** |
| `unified_validation_dataset.csv` | 163 | 47 | `e4a16ef409601bdd305d5a2bdddbf652b9c22c73c16f51264045495bac613132` | **YES** |
| `unified_test_dataset.csv` | 278 | 47 | `824cb67f594397bd4caa0a9204992a212bbd528a2e14d79a311c74673040d508` | **YES** |
| `unified_inference_dataset.csv` | 9 | 46 | `fcb92938b1951a45a9752c25191169dc35918aaac5eacfe4501567d1c56fb87e` | **YES** |

---

## 4. Point-in-Time Leakage Audit & Explicit Availability Assumptions

- Enforced rule across all market and tax joins: `available_at <= forecast_cutoff` (`effective_at_local - 1 second`).
- Chronological train/validation/test split only; zero random shuffling; zero centered rolling windows; zero backward-fill; `unified_inference_dataset.csv` excludes `target_fuel_price`.
- **Explicit Availability Assumptions (cannot claim absolute zero leakage without historical vendor publish logs):**
  - **EIA/FRED Brent (`DCOILBRENTEU`) & WTI (`DCOILWTICO`):** Historical daily spot closes are assigned conservative next-business-day availability proxy (`observation_date + 1 day` at `00:00+07:00`) because FRED does not expose historical per-row intraday release timestamps.
  - **SBV USD/VND (`usd_vnd_sbv_reference`):** Assigned `observation_date` at `09:00+07:00` (SBV morning announcement schedule).
  - **Tax Policies:** Governed by verified `published_date` and `effective_from`/`effective_to` from official Government Portal (`vanban.chinhphu.vn`) documents, including Decision `482/QĐ-TTg` (`2026-03-27..2026-04-15` for gasoline & diesel only).

---

## 5. SARIMAX-Only Forecasting Design & Empirical Time-Series Diagnostics

### 5.1 Empirical Diagnostics on `gasoline_ron95_iii` (287 Regulation Cycles, 2018–2026)
- **Non-uniform regulation cycle spacing:** `min = 0 days`, `max = 21 days`, `median = 8.0 days`, `mean = 9.84 days`.
- **Top observed inter-cycle gaps:** `7 days (112)`, `15 days (61)`, `10 days (20)`, `8 days (13)`, `16 days (11)`, `11 days (11)`, `14 days (10)`, `6 days (10)`.
  - Reflects Vietnam's regulatory regime shifts (Decree 83 → 15-day; Decree 95 → 10-day; Decree 80 → 7-day). **Uniform 7-day spacing MUST NOT be assumed.**
- **Stationarity (Augmented Dickey-Fuller test):**
  - Price level: `ADF = -3.2444`, `p = 0.0176` (borderline / regime-drifting).
  - First difference (`d = 1`): `ADF = -7.3018`, `p < 1e-8` (strongly stationary — confirms `d = 1` as default differencing order).
- **Multicollinearity (Brent vs WTI):** Pearson `r = 0.977139` on Gold cycles — confirms severe collinearity; Brent and WTI MUST be evaluated via ablation rather than blindly combined.
- **Seasonality Policy:** Do NOT force seasonal orders `(P, D, Q, s)` unless per-product ACF/PACF and walk-forward validation empirically justify a seasonal period on the chosen cycle index.

### 5.2 Future Exogenous Variables Policy
SARIMAX requires exogenous values at forecast horizon `h = 1`. PetroTwin V2 **prohibits** building a secondary ML/forecasting algorithm for Brent, WTI, or USD/VND. Permitted exogenous supply modes (each explicitly tagged in forecast metadata):
1. **Lagged Known Exogenous (`available_at <= forecast_cutoff`):** Strictly historical values known at cutoff (default for walk-forward backtesting).
2. **Persistence Baseline Scenario:** Carry forward the latest verified Brent/WTI/FX observation at forecast cutoff.
3. **User-Supplied Market Shock Scenarios:** Explicit percentage shocks (e.g., Brent ±15%, USD/VND ±2%) for conditional what-if analysis.

### 5.3 SARIMAX Ablation Study Plan (Next Phase — Retraining)
Evaluated per fuel product using identical chronological expanding/rolling walk-forward folds and `naive_persistence` strictly as a statistical benchmark (never deployed as a serving model):
- **S0:** `SARIMAX(p,d,q)` — price history only (univariate benchmark)
- **S1:** `SARIMAX + Brent` (`DCOILBRENTEU` + lags)
- **S2:** `SARIMAX + WTI` (`DCOILWTICO` + lags)
- **S3:** `SARIMAX + Brent + WTI` (collinearity sensitivity check)
- **S4:** `SARIMAX + Brent + WTI + USD/VND`
- **S5:** `SARIMAX + selected market features` (e.g., Brent–WTI spread, lagged returns, rolling volatility)
- **Post-Tax Engine:** `SARIMAX (no tax adjustment)` vs `SARIMAX + Rule-Based Tax Policy Engine`

Metrics: `MAE` (primary), `RMSE`, `MAPE`, `sMAPE`, `Directional Accuracy`, `Prediction Interval Coverage`, `Training Time`, `Inference Latency`.

---

## 6. Tax Policy Engine Integration Design (Rule-Based Separation)

```mermaid
flowchart TD
    A[Historical Fuel Prices] --> D[SARIMAX Forecasting Engine]
    B[Brent WTI USD-VND] --> D
    C[Verified Historical Tax Policies] --> E[Rule-Based Tax Policy Engine]
    D --> F[Market-Based Forecast]
    F --> G[Price Reconstruction Layer]
    E --> G
    G --> H[Final Retail Fuel Price Forecast]
```

- **Strict Separation:** `Tax Policy Engine` is a deterministic legal-rule calculator (`get_tax_policy(fuel_type, tax_type, target_date, as_of_date)`), NOT a second machine learning model.
- **Anti-Double-Counting Invariant:** Because current Champion `petrotwin-m4-v1` SARIMAX is trained on **tax-inclusive retail prices**, taxes MUST NOT be naively added onto its predictions.
- **Prerequisites before activating Hybrid Price Reconstruction (Next Phase):**
  1. Verify official base-price formula components (CIF, standard business cost, standard profit, BOG provision, order of Import Duty → SCT → EPT → VAT).
  2. Resolve or explicitly parameterize `IMPORT_DUTY:weighted_average_actual` (currently `NULL/unverified` for 10 periods — never substituted with MFN).
  3. Validate either verified pre-tax historical decomposition OR incremental policy-delta adjustment (`ΔTax(t)` between cutoff and target effective date) without double-counting.

---

## 7. Remaining Limitations & Blocking Items for Production Promotion

1. **Non-blocking for V2 Data Acceptance, Blocking for Full Tax-Decomposed Retraining:** `IMPORT_DUTY:weighted_average_actual` remains `NULL/unverified` (10 quarterly records) because MOF quarterly weighted-average circulars are not machine-published in full historical series.
2. **Champion Replacement Pending Retraining Phase:** Current production Champion `petrotwin-m4-v1` remains frozen on disk (`sarimax-t31-tuned-v1` active primary). No new model has been trained or promoted in this acceptance phase.
3. **Production TiDB Migrations `008`, `009`, `010`:** Ready and tested locally; awaiting explicit operator approval before execution against production TiDB.

---

## 8. Next-Phase Handoff

**Next Phase:** *Tax Policy Engine, Price Decomposition & SARIMAX Hybrid Training*
1. Implement deterministic `TaxPolicyEngine` module consuming `data/processed/taxes/tax_policy_history.csv`.
2. Conduct Vietnam base-price decomposition audit (Decree 95/2021, Decree 80/2023, Circular 104/2021/TT-BTC).
3. Execute per-product SARIMAX S0–S5 ablation study on Gold dataset `d15f0bcb467f88f56f75`.
4. Package & validate SARIMAX-only V2 Champion (`retrain-v2` profile) without any legacy tree-boosting dependency.
