# PetroTwin V2 — Final Champion Selection Report

**Candidate Package:** `artifacts/models/petrotwin-v2/` (`petrotwin-v2-sarimax-candidate@2.0.0`, `612,742 bytes`)  
**Provisional E10 Package:** `artifacts/models/petrotwin-v2/e10_provisional/` (`petrotwin-v2-e10-provisional@2.0.0-provisional`, `1,048 bytes`)  
**Production Status:** Frozen Champion `petrotwin-m4-v1` remains active on production until explicit operator sign-off.

---

## 1. Selected Per-Fuel Champion Configurations (SARIMAX-Only)

| Fuel Product | Role | Order | Exogenous Set | Window / Refit Strategy | Val MAE | Status |
|---|---|---|---:|---|---:|---|
| `gasoline_ron95_iii` | Historical Source Model *(discontinued 2026-05-28)* | `(0,1,0)` | `S8` | `W4_fixed_state_update` | 276.30 | Verified (Source for E10 Transfer) |
| `gasoline_e5_ron92_ii` | Active Retail | `(0,1,0)` | `S8` | `W4_fixed_state_update` | 250.67 | Verified Candidate |
| `diesel_005s_ii` | Active Retail | `(1,1,0)` | `S8` | `W4_fixed_state_update` | 296.76 | Verified Candidate |
| `kerosene_ko` | Active Retail | `(0,1,1)` | `S8` | `W5b_periodic_refit_8` | 268.41 | Verified Candidate |
| `diesel_0001s_v` | Active Retail | `(0,1,0)` | `S8` | `W4_fixed_state_update` | 306.96 | Verified Candidate |
| `gasoline_e10_ron95_iii` | Active Retail *(Cold-Start)* | `(0,1,0)` Transfer | `S8` | `EW1_fixed_transfer_state_update` | 883.34 *(2026 n=60)* | **Provisional** |

- **Preserved BOG Modules:** `bog_logistic_regression` (`b6e0908b...`) & `bog_scenario_median` (`47b05f20...`) preserved **byte-for-byte**.
- **Rule-Based Tax Policy Engine:** `petrotwin-tax-engine-v2.0.0` (Method B Incremental Policy Adjustment, `0.00 VND` distortion on unchanged cycles).
- **Zero XGBoost / Zero SHAP** in code, configs, artifacts, Render, or GitHub Actions.

---

## 2. Final Acceptance Criteria & Honest Limitations

- **Passed:** 330+ backend/V2/BOG/window/notebook tests PASS; 16/16 frontend tests + `next build` PASS; 11/11 Jupyter Research Notebooks executed cleanly; 12 PNG research figures exported; byte-for-byte Gold reproducibility (`d15f0bcb467f88f56f75`).
- **Disclosed Limitations (Conditions for Full Production Promotion):**
  1. **Prospective Evaluation Pending:** 2026 data was used in retrospective benchmarking; prospective accuracy must be monitored on upcoming unobserved regulation cycles without fabricating future data.
  2. **E10 Provisional Status:** E10 remains `provisional` until >= 60 independent post-2025 training cycles pass the standalone acceptance gate.
  3. **Unverified Weighted-Average Import Duty:** 10 quarterly `IMPORT_DUTY:weighted_average_actual` periods remain `NULL/unverified` (never substituted with MFN).
