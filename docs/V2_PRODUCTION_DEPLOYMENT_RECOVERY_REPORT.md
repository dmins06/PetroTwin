# PetroTwin V2 — Production Deployment Recovery & Tax Intelligence Release Report

**Branch:** `feat/v2-production-recovery-tax-ui` (branched from `origin/main` `b7adc57`)  
**Production Services Audited:**
- Backend: `https://petrotwin-api.onrender.com`
- Frontend: `https://petro-twin-three.vercel.app`
- Database: TiDB Cloud (`gateway01.ap-southeast-1.prod.aws.tidbcloud.com:4000/petrotwin`)

---

## 1. Live Production Audit & Root Cause Analysis

| # | Problem | Evidence Status | Verified Root Cause | Remediation Applied |
|---|---|---|---|---|
| 1 | Render still serving V1 backend (`backup_model_version: xgboost-t31-tuned-v1`) | **VERIFIED** | Live probe `GET /live` returned **HTTP 404** (pre-PR #39/PR #41 build) because `render.yaml` sets `autoDeploy: false` and Render has not been manually deployed since `b7adc57`. | Keep `autoDeploy: false` for controlled rollout; provide explicit Stage 4 manual deploy sequence after PR merge. |
| 2 | Production TiDB `model_registry` has no active V2 entry | **VERIFIED** | Live `GET /health` returned `registry_active_package_id: null`; `artifacts/models/petrotwin-v2/` is local and excluded from Git by `.gitignore`. | Preserve `petrotwin-m4-v1@1.0.0` for rollback; upload `petrotwin-v2` to S3/R2 and register in `model_registry` only after backend V2 is live. |
| 3 | Legacy `configs/mlops.yaml` referenced `fallback_model_role: backup` | **VERIFIED** | `configs/mlops.yaml` retained V1 `backup` role, omitted `wti`, and had `min_official_periods_between_retrains: 4`. | Removed `fallback_model_role: backup`; added `W4_fixed_state_update`, `EW1_fixed_transfer_state_update`, `wti` watched source, and `periodic_refit_cycles: 8`. |
| 4 | `.github/workflows/petrotwin-update.yml` rejected `wti` in dispatch payload | **VERIFIED** | `allowed = {"brent", "fx", "domestic_fuel"}` omitted `"wti"`. | Updated `allowed = {"brent", "wti", "fx", "domestic_fuel"}`. |
| 5 | Production TiDB migrations `008–010` not yet applied | **PENDING OPERATOR EXECUTION** | Sandbox has no TiDB credentials; migrations are verified idempotent (`CREATE TABLE IF NOT EXISTS`, zero `DROP`/`TRUNCATE`). | Provide exact non-destructive 1-line execution sequence for host terminal after approval. |
| 6 | Frontend lacked Tax Intelligence & WTI views | **VERIFIED** | Vercel UI lacked 4 tax cards, historical tax step-line chart, WTI Spot display, and Tax What-If simulator. | Added `GET /status`, `GET /api/v1/tax-history/{product_id}`, `GET /api/v1/market/crude-oil`, and Liquid Glass `TaxIntelligenceSection.tsx` across Overview, Market, and Forecast views with graceful error isolation. |

---

## 2. Controlled Production Rollout Sequence (Run After Approval)

1. **Merge PR** (`feat/v2-production-recovery-tax-ui` → `main`) and verify CI passes.
2. **Apply Non-Destructive TiDB Migrations (`008`, `009`, `010`)** on host terminal (recording `dataset_current_pointer = e812a2fab05ff890d607` first):
   ```bash
   for f in database/mysql/008_tax_policy_tables.sql database/mysql/009_wti_and_crude_oil_tables.sql database/mysql/010_unified_dataset_registry.sql; do python3 -c "import os,pymysql,pathlib; c=pymysql.connect(host=os.environ['PETROTWIN_DB_HOST'],port=int(os.environ.get('PETROTWIN_DB_PORT','4000')),user=os.environ['PETROTWIN_DB_USER'],password=os.environ['PETROTWIN_DB_PASSWORD'],database=os.environ.get('PETROTWIN_DB_NAME','petrotwin'),ssl={'ca':os.environ.get('PETROTWIN_DB_SSL_CA','/etc/ssl/certs/ca-certificates.crt')},autocommit=True); cur=c.cursor(); [cur.execute(s) for s in pathlib.Path('$f').read_text().split(';') if s.strip()]; c.close(); print('APPLIED:', '$f')"; done
   ```
3. **Trigger Manual Deploy on Render Dashboard** (`petrotwin-api` from `main`) and verify:
   - `GET https://petrotwin-api.onrender.com/live` → HTTP 200 `alive`
   - `GET https://petrotwin-api.onrender.com/health` → HTTP 200, `backup_model_version: null`
   - `GET https://petrotwin-api.onrender.com/status` → HTTP 200, `api_version: "2.0.0"`
   - `GET https://petrotwin-api.onrender.com/api/v1/tax-policy/gasoline_ron95_iii?target_date=2026-12-28` → HTTP 200
   - `GET https://petrotwin-api.onrender.com/api/v1/tax-history/gasoline_ron95_iii` → HTTP 200
   - `GET https://petrotwin-api.onrender.com/api/v1/market/crude-oil` → HTTP 200 (Brent + WTI Spot)
4. **Verify Vercel Frontend (`https://petro-twin-three.vercel.app/`):**
   - Overview shows 4 Tax Policy Cards synced with fuel selector (`Chưa xác minh / Unverified` for weighted-average import duty).
   - Market shows Brent Spot, WTI Spot, Brent–WTI Spread, and separate `%` vs `VND/L` Tax Step-Line charts.
   - Forecast shows Tax Impact Breakdown + Tax What-If Simulator (`Hypothetical Scenario`).
5. **Artifact Upload & Champion V2 Promotion (Separate Gate):**
   - Upload `artifacts/models/petrotwin-v2/` to S3/R2 (keeping `petrotwin-m4-v1@1.0.0` untouched) and register in `model_registry` only when ready to promote Champion V2.

---

## 3. Final Deployment Status Tree

```text
PetroTwin V2 Production Release
├── Root Cause Analysis       : VERIFIED (Render running pre-PR#39 V1 due to autoDeploy: false)
├── GitHub Commit Status      : READY (feat/v2-production-recovery-tax-ui off main b7adc57)
├── Render Deployment Status  : PENDING MANUAL DEPLOY (currently V1; /live returns 404)
├── Vercel Deployment Status  : READY FOR V2 TAX INTELLIGENCE SYNC (next build PASS)
├── TiDB Migration Status     : STAGED & IDEMPOTENT (008, 009, 010 awaiting host execution)
├── Artifact Storage Status   : LOCAL VERIFIED (petrotwin-v2 612.7 KB; S3/R2 upload pending approval)
├── Active Champion Version   : petrotwin-m4-v1@1.0.0 (preserved safely until V2 promotion)
├── SARIMAX State Update      : VERIFIED (W4 SARIMAXStateManager tested for restart & rollback)
├── E10 Provisional Status    : ENFORCED (status=provisional, approved_for_production_promotion=false)
├── Tax Engine Status         : VERIFIED (GET /tax-policy, /tax-history, POST /tax-scenario)
├── Tax Dashboard Status      : VERIFIED (4 cards, step-line charts, What-If simulator, Liquid Glass)
├── WTI Integration           : VERIFIED (GET /api/v1/market/crude-oil + Market UI + CI allowed)
├── BOG Preservation          : VERIFIED (byte-for-byte intact; all BOG tests PASS)
├── CI/CD Verification        : VERIFIED (wti added to petrotwin-update.yml; unified validate active)
├── End-to-End Tests          : PASS (335/335 backend pytest + 19/19 frontend Vitest + next build PASS)
├── Rollback Readiness        : PASS (<2 min rollback to petrotwin-m4-v1@1.0.0 & e812a2fab05ff890d607)
├── Known Limitations         : DOCUMENTED (10 unverified weighted-avg import duty; E10 provisional)
└── Final Release Decision    : CODE & STAGING READY — AWAITING CONTROLLED PRODUCTION DEPLOYMENT
```
