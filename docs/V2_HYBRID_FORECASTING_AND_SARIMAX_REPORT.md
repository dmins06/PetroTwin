# PetroTwin V2 — Tax Policy Engine, SARIMAX Optimization & Hybrid Forecasting Report

**Branch:** `feat/v2-historical-tax-data`  
**Candidate Package:** `artifacts/models/petrotwin-v2/` (`petrotwin-v2-sarimax-candidate@2.0.0`, status: `retrain_candidate`, **NOT yet promoted to production**)  
**Baseline Dataset:** Gold Dataset `d15f0bcb467f88f56f75` (`1,426` labeled cycles: `985` train / `163` val / `278` locked 2026 test; `9` inference rows)

---

## 1. Reconciled Availability Rules (Pre-Training Audit)

Audited against actual implementation in `src/petrotwin/unified/alignment.py` (`AVAILABILITY_ASSUMPTIONS`):

| Source | Canonical Availability Rule | Local ICT Equivalent | Observed Train+Val Age (Median / Max) |
|---|---|---|---|
| EIA/FRED Brent (`DCOILBRENTEU`) | `(observation_date + 1 day) 21:00:00Z` | `T+2 04:00 ICT` | `2.0 / 6.0` days |
| EIA/FRED WTI (`DCOILWTICO`) | `(observation_date + 1 day) 21:00:00Z` | `T+2 04:00 ICT` | `2.0 / 6.0` days |
| SBV USD/VND (`usd_vnd_sbv_reference`) | `observation_date 02:30:00Z` | `T 09:30 ICT` (before `15:00 ICT` adjustment) | `0.0 / 8.0` days |
| Tax Policies (`tax_policy_history.csv`) | `published_date <= forecast_cutoff_date` | Point-in-time `as_of_date` | Verified statutory dates |

All features satisfy `available_at <= forecast_cutoff`. Same-day multi-events per product = `0`.

---

## 2. Vietnam Official Fuel Price Formula & Decomposition Feasibility

Under **Decree 83/2014/NĐ-CP**, **Decree 95/2021/NĐ-CP**, **Decree 80/2023/NĐ-CP**, and **Circular 104/2021/TT-BTC**, the official base price structure follows the statutory cascade:

```text
BasePrice = (CIF_refined + ImportDuty_weighted + SCT + DomesticPremium
             + StandardBusinessCost + BOG_provision + StandardProfit + EPT) * (1 + VAT)
```

- **Method A (Full Pre-Tax Price Decomposition) — NOT FEASIBLE without fabrication:**
  - Missing verified historical inputs: Platts Singapore MOPS refined product CIF prices (`Brent`/`WTI` crude spot ≠ refined CIF), quarterly domestic/import weighting ratios, `IMPORT_DUTY:weighted_average_actual` (10 unverified periods), time-varying transport/port premiums, and complete historical BOG ledgers.
- **Method B (Incremental Policy Adjustment) — SELECTED & IMPLEMENTED (`src/petrotwin/tax_engine/`):**
  - `Adjusted Forecast = SARIMAX Baseline + Verified Policy Delta`
  - **Anti-Double-Counting Invariant:** When statutory VAT, EPT, and SCT do not change between `reference_date` and `target_date`, `Policy Delta = 0.00 VND`.
  - **Exact VAT + EPT Algebra:** `P_pre_vat = Baseline / (1 + VAT_ref/100)`; `ΔEPT_retail = (EPT_tgt - EPT_ref) * (1 + VAT_tgt/100)`; `ΔVAT_retail = P_pre_vat * (VAT_tgt - VAT_ref)/100`.
  - **Honest Handling of Unobserved Bases:** When SCT changes (e.g., Decision `482/QĐ-TTg` gasoline SCT `10% → 0%`) without a caller-supplied `cif_plus_import_duty_vnd`, SCT VND impact is reported as `None` (`partial_verified_missing_base`) rather than fabricated. `IMPORT_DUTY:weighted_average_actual` is NEVER substituted with MFN.

---

## 3. Market Feature Ablation Study S0–S8 (Validation Split Only, `n = 140`)

Evaluated on `unified_validation_dataset.csv` (`2025-07-01..2025-12-31`) across the 5 eligible products (`train >= 30`) with fixed `SARIMAX(1,1,0)` for fair feature comparison (2026 test set strictly locked):

| ID | Exogenous Variables | Val MAE (VND/L) | Val RMSE (VND/L) | Val MAPE (%) | Val DA (%) | Finding |
|---|---|---:|---:|---:|---:|---|
| S0 | None (univariate) | 350.97 | 454.61 | 1.8266 | 47.86 | Baseline without market signals |
| S1 | `brent_price` | 325.79 | 413.07 | 1.7011 | **70.00** | Strongest single raw driver (-7.2% MAE vs S0) |
| S2 | `wti_price` | 343.77 | 427.40 | 1.7939 | 63.57 | Weaker than Brent for Vietnam MOPS linkage |
| S3 | `usd_vnd` | 352.01 | 454.78 | 1.8320 | 45.00 | Insufficient alone |
| S4 | `brent_price`, `usd_vnd` | 327.07 | 415.44 | 1.7080 | 69.29 | Champion V1 feature set |
| S5 | `wti_price`, `usd_vnd` | 343.81 | 428.11 | 1.7942 | 61.43 | Inferior to S4 |
| S6 | `brent_price`, `wti_price` | 333.72 | 416.90 | 1.7419 | 67.14 | **Worse than S1** — confirms Brent/WTI collinearity (`r=0.977`) |
| S7 | `brent_price`, `wti_price`, `usd_vnd` | 332.44 | 417.51 | 1.7354 | 67.14 | **Worse than S4** — confirms raw WTI redundancy |
| **S8** | **`brent_price`, `usd_vnd`, `brent_wti_spread`, `brent_pct_change_safe`, `brent_volatility_7d`** | **285.99** | **388.63** | **1.4904** | **68.57** | **Winner (-18.5% MAE vs S0, -12.6% vs S4)** — orthogonalized Brent–WTI spread + momentum/volatility |

---

## 4. Per-Product Bounded Hyperparameter Search (Train → Val Only)

Bounded search over `d ∈ {0, 1}` and 8 `(p, d, q)` orders (non-seasonal `(0,0,0,0)` due to non-uniform regulation cycle intervals `min=0, median=8.0, max=21 days`), rejecting non-convergent or fallback trials:

| Product | Winning Feature Set | Selected Order | Val MAE (VND/L) | Val RMSE (VND/L) | Val DA (%) | AIC | Converged |
|---|---|---|---:|---:|---:|---:|---|
| `gasoline_ron95_iii` | S8 | `(0, 1, 0)` | 276.30 | 378.16 | 64.29 | 3596.54 | YES |
| `gasoline_e5_ron92_ii` | S8 | `(0, 1, 0)` | 250.67 | 346.77 | 67.86 | 3551.95 | YES |
| `diesel_005s_ii` | S8 | `(1, 1, 0)` | 296.76 | 399.33 | 71.43 | 3529.69 | YES |
| `kerosene_ko` | S8 | `(0, 1, 1)` | 268.64 | 367.58 | 71.43 | 3501.75 | YES |
| `diesel_0001s_v` | S8 | `(0, 1, 0)` | 306.96 | 432.88 | 67.86 | 552.09 | YES |

*Excluded short-history products:* `gasoline_e10_ron95_iii` (`train=0`, `val=23 < 30`) is NOT backfilled with RON95 history; legacy discontinued products (`diesel_0005s_iv`, `gasoline_ron95_iv`, `fuel_oil_35s`) have `<= 10` rows.

---

## 5. One-Shot Locked 2026 Test Benchmark & Tax Transition Evaluation

Evaluated ONCE on locked 2026 test cycles (`2026-01-08..2026-12-24`, `n = 218` across 5 eligible products) after freezing all hyperparameters:

### 5.1 Overall Locked 2026 Test (`n = 218`)
| Model | MAE (VND/L) | RMSE (VND/L) | MAPE (%) | sMAPE (%) | DA (%) | PI95 Cov (%) |
|---|---:|---:|---:|---:|---:|---:|
| `naive_persistence` *(benchmark only)* | 1,451.70 | 2,296.64 | 5.2563 | 5.3166 | 1.38 | — |
| `sarimax_champion_v1` `(1,1,0)+S4` | 1,313.56 | 2,126.04 | 4.7849 | 4.7931 | 62.39 | 61.47 |
| `sarimax_v2_optimized` (per-product S8) | 1,259.82 | 2,082.18 | 4.5499 | 4.5439 | 70.18 | 62.39 |
| **`sarimax_v2_plus_tax_engine` (Method B)** | **1,241.74** | **2,041.02** | **4.4741** | **4.4799** | **70.64** | **61.93** |

### 5.2 Tax Policy Transition Periods (`n = 8` — Decision `482/QĐ-TTg` Entry) vs Unchanged Periods (`n = 210`)
| Subset | Model | MAE (VND/L) | RMSE (VND/L) | DA (%) |
|---|---|---:|---:|---:|
| **Tax Changed (`n = 8`)** | `naive_persistence` | 2,728.75 | 3,437.18 | 25.0 |
| **Tax Changed (`n = 8`)** | `sarimax_champion_v1` | 2,934.16 | 3,431.12 | 12.5 |
| **Tax Changed (`n = 8`)** | `sarimax_v2_optimized` | 2,541.19 | 3,105.71 | 62.5 |
| **Tax Changed (`n = 8`)** | **`sarimax_v2_plus_tax_engine`** | **2,048.43 (-19.4% vs V2, -30.2% vs V1)** | **2,240.75** | **75.0** |
| **Tax Unchanged (`n = 210`)** | `sarimax_v2_optimized` | 1,211.01 | 2,033.02 | 70.48 |
| **Tax Unchanged (`n = 210`)** | `sarimax_v2_plus_tax_engine` | **1,211.01 (0.00 VND distortion)** | **2,033.02** | **70.48** |

- **Operational Efficiency:** Total fit time across 5 V2 SARIMAX products = `1.21 s`; mean 1-step inference latency = `8.29 ms`; V2 candidate package size = `609,140 bytes` (`-39.6%` vs `petrotwin-m4-v1` `1,008,711 bytes`).
- **Preserved BOG Modules:** `bog_probability.joblib` (`b6e0908b...`) and `bog_scenario.joblib` (`47b05f20...`) copied byte-for-byte with identical SHA-256 and verified by BOG regression tests.
- *Disclaimer:* Differences on tax-transition cycles reflect deterministic statutory adjustment applied to conditional forecasts, not causal inference.

---

## 6. Champion Replacement Plan & Production Rollout / Rollback Checklist

1. **Pre-Promotion Review Gate (Current State — STOPPED HERE):**
   - Review `artifacts/models/petrotwin-v2/manifest.json`, `evaluation_report.json`, and `tax_policy_config.json`.
   - Confirm production `petrotwin-m4-v1` remains active until explicit promotion approval.
2. **Controlled Production Rollout (After Approval):**
   - Run TiDB migrations `008`, `009`, `010` on production TiDB (recording rollback pointer first).
   - Register `petrotwin-v2-sarimax-candidate@2.0.0` in `model_registry` and upload to S3/R2 artifact store.
   - Smoke-test `/live`, `/health`, `/ready`, `POST /api/v1/forecast`, and Vercel Liquid Glass UI.
3. **Instant Rollback Plan:**
   - Repoint `model_registry` active entry back to `petrotwin-m4-v1@1.0.0` (preserved intact on disk and S3) and `dataset_current_pointer` to `e812a2fab05ff890d607`.
