# PetroTwin V2 — E10 RON95 Cold-Start & Jupyter Research Architecture Report

**Branch:** `feat/v2-historical-tax-data`  
**Status:** `PASS — READY FOR FINAL CHAMPION ACCEPTANCE REVIEW`  
**Production Compatibility:** Frozen Champion `petrotwin-m4-v1` inference verified byte-identical; `render.yaml` has zero Jupyter/visualization/XGBoost/SHAP dependencies.

---

## 1. E10 RON95 Historical Data Audit & Dataset Reconciliation

| Dataset / Subset | Records | Date Range | Notes |
|---|---:|---|---|
| Raw fuel cycles (`crude_oil_fuel_cycle.csv`) | 1,490 | 2018-08-22 → 2026-12-24 | Includes 64 quarantined `fuel_oil` zero-price rows |
| Labeled Gold (`unified_all_features.csv`) | 1,426 | 2018-08-22 → 2026-12-24 | Positive verified retail prices only |
| Locked 2026 Gold Test (`unified_test_dataset.csv`) | 278 | 2026-01-08 → 2026-12-24 | `218` core (5 mature products) + **`60` E10 RON95** |
| Gold Inference (`unified_inference_dataset.csv`) | 9 | Latest cycle | Target-free (46 cols) |
| `gasoline_ron95_iii` (actuals) | 287 | 2018-08-22 → 2026-05-28 | Discontinued after `2026-05-28` |
| `gasoline_e10_ron95_iii` (actuals) | 83 | 2025-07-31 → 2026-12-24 | `23` dev (2025) + `60` test (2026); **0 synthetic pre-2025 history** |
| Actual Overlap (`RON95 ∩ E10`) | 51 | 2025-07-31 → 2026-05-28 | Level `r = 0.9980`, diff `r = 0.9959`, spread `-535.49 ± 508.89 VND/L` |
| Post-RON95 Discontinuation (`E10 only`) | 32 | 2026-06-04 → 2026-12-24 | Handled cleanly without fabricating RON95 actuals |

---

## 2. E10 Cold-Start Evaluation (`E10-T0` → `E10-T4`, `n = 60` Locked 2026 E10 Cycles)

Source RON95 SARIMAX(`(0,1,0)+S8`) fitted strictly on `<= 2025-12-31` (`zero_ron95_future_leakage = true`):

| Strategy | Overall MAE (n=60) | Overall RMSE | MAPE (%) | DA (%) | Post-RON95 MAE (n=32) | Tax-Changed MAE (n=3) |
|---|---:|---:|---:|---:|---:|---:|
| `E10-T0` Naive Persistence *(benchmark)* | 1,091.50 | 1,574.26 | 4.61% | 0.00% | 904.06 | 3,400.00 |
| `E10-T2` Direct SARIMAX Config Transfer (`n_dev=23`) | 1,166.91 *(overfits)* | 1,723.53 | 4.93% | 46.67% | 1,022.53 | 3,356.42 |
| `E10-T1` RON95 Trend Transfer | 962.67 | 1,433.56 | 4.06% | 71.67% | 748.90 | 3,086.07 |
| `E10-T3` Calibrated SARIMAX Transfer (MAP shrinkage) | 942.71 | 1,430.94 | 3.97% | 71.67% | **730.30** | 3,007.19 |
| **`E10-T4` Calibrated Transfer + Tax Engine (E10)** | **883.34 (-19.1% vs T0)** | **1,343.49** | **3.72%** | **73.33%** | 742.39 (**DA 75.0%**) | **1,819.88 (-46.5%, DA 100%)** |

- **Provisional Package:** `artifacts/models/petrotwin-v2/e10_provisional/` (`e10_transfer_bundle.joblib`, `1,048 bytes`, `status: "provisional"`, `approved_for_production_promotion: false`, `roundtrip_verified: true`).
- **Lifecycle Transition Policy:** `Early (<25)` → `Data Growth (25–59)` → `Mature Independent E10 SARIMAX (>=60 + validation gate)`.

---

## 3. Jupyter Research Notebook Suite & Exported Figures

All **10 notebooks** in `notebooks/` (`01_data_exploration.ipynb` → `10_champion_model_selection.ipynb`) were executed cleanly via `jupyter nbconvert --to notebook --execute --inplace` (0 errors, 0 secrets, reusable imports from `src/petrotwin/`) and exported **10 publication-grade PNG figures** (`1.3 MB`) in `reports/v2_sarimax/figures/`.

- Research optional dependencies isolated under `[project.optional-dependencies] research` in `pyproject.toml` (`pip install -e ".[research]"`), keeping Render production builds lightweight.
