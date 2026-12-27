# PetroTwin V2 — Controlled Production Rollout & Rollback Plan

> **Current Gate:** STOPPED AT FINAL CHAMPION REVIEW. Do NOT execute any step below until explicit operator approval.

---

## 1. Pre-Rollout Checklist

- [ ] Approve PR from `feat/v2-historical-tax-data` → `main` and confirm all CI checks green.
- [ ] Record current production TiDB `dataset_current_pointer` (`e812a2fab05ff890d607`) and active `model_registry` entry (`petrotwin-m4-v1@1.0.0`).
- [ ] Confirm Render `render.yaml` deploys cleanly with Python 3.13.15 and **no** `xgboost`, `shap`, or `jupyter` packages.
- [ ] Confirm production GitHub Actions remain paused during migration window.

## 2. Step-by-Step Controlled Rollout (After Approval)

1. **Database Migrations (Staging → Production TiDB):**
   - Execute `database/mysql/008_tax_policy_tables.sql`, `009_wti_and_crude_oil_tables.sql`, and `010_unified_dataset_registry.sql` (all `CREATE TABLE IF NOT EXISTS`, non-destructive).
2. **Publish Unified Gold Dataset:**
   - Run `petrotwin-unified validate` and `petrotwin-unified build-dataset`, verify Bronze/Gold Quality Gates PASS, and promote atomically via `UnifiedTiDBLoader`.
3. **Register & Upload Candidate Model Package (`petrotwin-v2`):**
   - Upload `artifacts/models/petrotwin-v2/` (with SHA-256 `manifest.json`) to S3/R2 artifact bucket.
   - Register `petrotwin-v2-sarimax-candidate@2.0.0` in `model_registry` (keep `petrotwin-m4-v1@1.0.0` as instant rollback target).
4. **Deploy Render Backend & Smoke Test:**
   - Verify `GET /live` → HTTP 200 `alive`
   - Verify `GET /health` → HTTP 200 `ok`, `primary_model_version` active, `backup_model_version == null`
   - Verify `GET /ready` → HTTP 200 `ready`
   - Verify `POST /api/v1/forecast` (`model_role="primary"` → HTTP 200; `model_role="backup"` → HTTP 422)
   - Verify Vercel Liquid Glass UI loads charts, SARIMAX badge, and BOG panels with zero console errors.
5. **Re-enable Scheduled Workflows & Monitor Prospective Cycles:**
   - Re-enable `petrotwin-detect.yml` and `petrotwin-update.yml`.
   - Track prospective MAE/RMSE/DA on new unobserved cycles (including E10 provisional monitoring).

## 3. Instant Rollback Procedure (< 2 minutes)

If any smoke test or prospective check fails:
1. Repoint `model_registry` active entry back to `petrotwin-m4-v1@1.0.0` (preserved intact in S3 and repo).
2. Repoint `dataset_current_pointer` back to `e812a2fab05ff890d607` (zero historical data deleted).
3. Restart Render service and verify `GET /ready` returns HTTP 200.
