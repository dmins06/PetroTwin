# PetroTwin V2 — SARIMAX Training Window Optimization Report

**Branch:** `feat/v2-historical-tax-data`  
**Dataset:** Gold `d15f0bcb467f88f56f75`  
**Selection Protocol:** Validation-only selection (`<= 2025-12-31`, `n = 112` common origins across 4 full-history products + `n = 28` for `diesel_0001s_v`); 2026 metrics are explicitly labeled **Exploratory Retrospective Benchmark** (NOT a new independent holdout).

---

## 1. Audit of Current SARIMAX Training Strategy

- `src/petrotwin/models/sarimax/v2_research.py::walk_forward_sarimax()` uses **W4 (Fixed Parameters + State Update)**: calls `SARIMAX(...).fit()` once on `train_df`, then calls `cur_res.append(..., refit=False)` after each actual observation.
- `src/petrotwin/models/sarimax/model.py::SARIMAXModel.predict_walk_forward()` fits once per expanding/rolling fold and updates state via `.append(..., refit=False)` within each fold.

---

## 2. Mature Fuel Products Window Benchmark (Common Validation `n = 112`)

Holding per-product SARIMAX orders and `S8` exogenous features strictly fixed:

| Strategy | Val MAE (VND/L) | Val RMSE (VND/L) | Val DA (%) | Total Refits | Total Runtime (s) | Verdict |
|---|---:|---:|---:|---:|---:|---|
| **`W4_fixed_state_update`** | **273.09** | **373.44** | **68.75%** | **4** | **5.18** | **Winner (Best MAE + 9.4× faster than W0)** |
| `W5b_periodic_refit_8` | 273.39 | **373.42** | 68.75% | 16 | 10.75 | Winner on `kerosene_ko` (`268.41` vs `268.64`) |
| `W5a_periodic_refit_4` | 273.83 | 374.57 | 68.75% | 28 | 15.22 | Higher refit cost, no MAE gain |
| `W0_expanding_refit` | 274.25 | 373.91 | 68.75% | 112 | 48.53 | 28× more refits, 9.4× slower, worse MAE |
| `W1_sliding_52` | 306.60 | 412.51 | 57.14% | 112 | 34.71 | **Rejected (+12.3% worse MAE)** — drops shock history |
| `W2_sliding_104` | 312.69 | 404.39 | 58.93% | 112 | 44.62 | **Rejected (+14.5% worse MAE)** |
| `W3_sliding_156` | 311.31 | 405.38 | 62.50% | 112 | 51.96 | **Rejected (+14.0% worse MAE)** |

*Note:* For `diesel_0001s_v` (`train = 40`), `W1`/`W2`/`W3` are honestly marked `unavailable` (insufficient initial history); `W4_fixed_state_update` wins (`Val MAE = 306.96`).

### Exploratory Retrospective 2026 & Statistical Reliability (`n = 218`)
- `W4 + Tax Engine`: MAE `1,241.74`, RMSE `2,041.02`, DA `70.64%`
- `WindowOpt + Tax Engine` (`W4` for 4 fuels + `W5b` for `kerosene_ko`): MAE `1,241.47`, RMSE `2,040.23`, DA `70.64%`
- **Diebold–Mariano Test (`WindowOpt+Tax` vs `W4+Tax`):** `mean_diff = -0.27 VND/L`, `DM = -1.3586`, `p = 0.1757` (**not statistically significant at 5%**).

---

## 3. E10 Cold-Start Calibration Window Benchmark (`EW0`–`EW4`)

| Strategy | Evaluated `n` | Tax-Adjusted MAE | Tax-Adjusted DA (%) | Refits | Status |
|---|---:|---:|---:|---:|---|
| **`EW1_fixed_transfer_state_update`** | **60** | **883.34** | **73.33%** | **1** | **Winner (Provisional E10 Champion)** |
| `EW0_expanding_calibration` | 60 | 901.97 | 73.33% | 60 | Higher variance on early small samples |
| `EW3_sliding_calibration_24` | 60 | 915.05 | 70.00% | 61 | Truncated E10 history hurts stability |
| `EW2_periodic_calibration_8` | 60 | 1,008.48 | 73.33% | 8 | Sensitive to mid-2026 tax shock |
| `EW4_independent_e10_sarimax` | 43 *(n>=40 only)* | 878.16 | 72.09% | 44 | Different subset (`n=43 ≠ 60`); monitor prospectively |

---

## 4. Recommended MLOps Training Schedule

1. **Daily:** Automated collection of Brent, WTI, USD/VND, COMECO, and tax policy change checks (NO model refit triggered on daily market ticks!).
2. **Per Regulation Cycle (when official actual price is published):** Kalman **State Update (`W4`)** via `.append(..., refit=False)` (~8 ms) + generate next-cycle SARIMAX + Tax Engine forecast.
3. **Periodic Parameter Refit (`W5b`):** Every **8 regulation cycles** (~bi-monthly/quarterly) on the **full expanding history** (never sliding truncation!), gated behind automated validation checks before promotion.
