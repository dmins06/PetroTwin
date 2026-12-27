# PetroTwin V2 — Final Release Readiness Report (Approval Gate)

**Branch:** `feat/v2-historical-tax-data` → Target: `main`  
**Final Decision:** **`READY WITH DOCUMENTED LIMITATIONS`**  
**Current Production Safety:** Frozen Champion `petrotwin-m4-v1` remains active on Render/TiDB; zero production mutations, zero pushes, zero merges performed prior to operator approval.

---

```text
PetroTwin V2 Release Readiness
├── Data Acceptance               : PASS (1,426 labeled Gold, 64 quarantined, 9 inference, 5/5 SHA-256 byte-reproducible)
├── SARIMAX Candidate Acceptance  : PASS (artifacts/models/petrotwin-v2/, 612.7 KB, 5/5 roundtrip verified, 0 XGBoost)
├── W4 Runtime Verification       : PASS (SARIMAXStateManager: actual-only, idempotent, RLock thread-safe, restart-exact, rollback)
├── E10 Provisional Status        : PASS (status=provisional, approved_for_production_promotion=false, E10-T4 MAE 883.34 -19.1% vs T0)
├── Tax Engine Acceptance         : PASS (Method B anti-double-counting delta=0 unchanged; QĐ 482 -19.4% MAE; MFN never substituted)
├── BOG Preservation              : PASS (bog_probability & bog_scenario byte-for-byte identical SHA-256; all BOG tests PASS)
├── Backend Integration           : PASS (/live, /health, /ready, /api/v1/forecast primary-only, /api/v1/tax-policy, /api/v1/tax-scenario)
├── Frontend Integration          : PASS (Liquid Glass UI preserved, SARIMAX-only badge, 16/16 Vitest + tsc + next build PASS)
├── CI Workflow Verification      : PASS (petrotwin-update.yml extended with unified validate + staging build; no xgboost/shap/jupyter)
├── Database Migration Readiness  : PASS (008, 009, 010 idempotent CREATE TABLE IF NOT EXISTS; zero destructive DDL; staged only)
├── Full Regression Tests         : PASS (334/334 pytest PASS with xgboost/shap uninstalled + 16/16 frontend tests PASS)
├── Staging Results               : PASS (End-to-end staging tests: W4 restart/rollback, Tax API, E10 provisional, TiDB DDL checks)
├── Known Limitations             : DOCUMENTED (prospective 2027 monitoring pending; E10 provisional; 10 unverified weighted-avg import duty)
├── Rollback Readiness            : PASS (<2 min rollback to petrotwin-m4-v1@1.0.0 & dataset pointer e812a2fab05ff890d607)
└── Final Decision                : READY WITH DOCUMENTED LIMITATIONS
```

---

## Key Limitations Explicitly Disclosed Before Promotion
1. **Retrospective vs Prospective Evaluation:** All 2026 metrics (`n = 218` mature + `n = 60` E10) are retrospective benchmarks used during V2 research; prospective monitoring on new unobserved cycles is required post-rollout.
2. **E10 Provisional Release Policy:** `gasoline_e10_ron95_iii` (`83` actuals since `2025-07-31`) remains `provisional` (`approved_for_production_promotion = false`) and must display experimental/provisional warnings if enabled in UI.
3. **Unverified Weighted-Average Import Duty & SCT Base:** 10 quarterly `IMPORT_DUTY:weighted_average_actual` periods remain `NULL/unverified` (MFN is never substituted), and SCT transitions without caller-supplied `CIF + Import Duty` are flagged `partial_verified_missing_base`.
4. **Mature Product Window Coverage:** `diesel_0001s_v` (`train = 40`) could not run sliding windows `W1–W3` (`52/104/156`); common window benchmark (`n = 112`) covers the 4 full-history products (`ron95_iii`, `e5_ron92_ii`, `diesel_005s_ii`, `kerosene_ko`).
