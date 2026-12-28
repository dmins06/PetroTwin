# PetroTwin V2 — Final Audit & Tax Data Quality / Coverage Report

**Date Range:** `2018-08-21` → `2026-12-27` (3,051 calendar days)
**Branch:** `feat/v2-historical-tax-data`
**Generated From:** `data/processed/taxes/coverage_report.json`

## 1. Before vs. After Remediation Reconciliation

| Metric | Before Remediation | After Remediation | Delta / Reason |
|---|---:|---:|---|
| Official legal sources (`sources.csv`) | 24 | **29** | +5 (`482/QĐ-TTg`, `95/2021/NĐ-CP`, `104/2021/TT-BTC`, `80/2023/NĐ-CP`, `15141/BTC-QLG`) |
| Total policy records (`tax_policy_history.csv`) | 296 | **316** | +20 (added `482/QĐ-TTg` + permanent base statutes; consolidated SCT restoration) |
| Verified policies | 286 | **306** | +20 |
| Unverified policies | 10 | **10** | `IMPORT_DUTY:weighted_average_actual` across 10 fuels (retained `unverified`) |
| Policy conflicts | 0 | **0** | Versioned point-in-time precedence eliminates backtest leakage |
| Daily rows (`daily_tax_rates.csv`) | 152,550 | **152,550** | 3,051 days × 10 fuels × 5 tax/regime tracks |
| Fuel-cycle rows (`fuel_cycle_tax_rates.csv`) | 7,450 | **7,450** | 1,490 real observed fuel events × 5 tracks (0 synthetic observations) |
| Verified daily coverage | 80.0% | **80.0%** | 4 verified tracks (`100%`) + 1 unverified track (`0%`) |

## 2. Explanation of the 80.0% Coverage Formula

Coverage is computed transparently across **three distinct dimensions** (never conflated):
1. **Temporal Coverage (Statutory Tracks — VAT, EPT, SCT, Import Duty MFN):** `4 × 30,510 = 122,040 / 122,040` = **100.0%** (0 missing days from `2018-08-21` to `2026-12-27`).
2. **Weighted-Average Actual Import Duty (`IMPORT_DUTY:weighted_average_actual`):** `0 / 30,510` = **0.0%** verified (`30,510` unverified daily rows across 10 fuels).
3. **Combined Daily Verified Feature Completeness:** `122,040 / 152,550` = **80.0%** (`4 / 5` tracks verified).

## 3. Task 1 Audit — Decision `482/QĐ-TTg` (2026-03-26)

Verified directly from signed PDF (`https://datafiles.chinhphu.vn/cpp/files/vbpq/2026/3/482-ttg.signed.pdf`, `docid=217316`):
- **Effective window:** From `24:00 2026-03-26` (`= 00:00 2026-03-27`) through `2026-04-15`.
- **Covered fuels:** Gasoline (excl. ethanol) and Diesel ONLY (plus jet fuel).
- **Explicitly EXCLUDED:** `kerosene_ko`, `fuel_oil_35s`, `fuel_oil_3s` remain at `8%` VAT (`204/2025/QH15`) and `600`/`1000` VND/liter EPT (`109/2025/UBTVQH15`) until `2026-04-16` (`19/2026/QH16`).
- **Tax semantics:** EPT = `0 VND/liter` (`zero_rated`), SCT (gasoline) = `0%` (`zero_rated`), VAT = `no_declaration_payment_required` (`tax_rate = NULL`, input VAT deductible — strictly distinguished from `zero_rated`).

## 4. Task 2 Audit — Weighted-Average Import Duty (`weighted_average_actual`)

Sources investigated:
- Legal framework verified: `95/2021/NĐ-CP`, `104/2021/TT-BTC` (`104-btc.pdf`), `80/2023/NĐ-CP`, and quarterly MOF notice citation `15141/BTC-QLG` (`2025-09-30` for Q4/2025).
- Public portals searched: `vanban.chinhphu.vn`, `mof.gov.vn`, `moit.gov.vn`, `vietnamtradeportal.gov.vn`.
- **Finding:** Quarterly MOF notices (`BTC-QLG`) are inter-ministerial administrative letters sent directly to MOIT and key petroleum wholesalers (`thương nhân đầu mối`) and are not published as a complete open public series across all 33 quarters (`Q3/2018`–`Q4/2026`). Per strict non-fabrication rules, all `weighted_average_actual` values remain `NULL` / `unverified` and are **never** replaced with MFN.

## 5. Regression & Verification Results

- `pytest tests/unit/test_tax_pipeline.py tests/unit/test_pipeline_t14.py tests/unit/test_mysql_loader.py tests/integration/test_pipeline_integration.py -q`: **113 passed, 0 failed** (3.15s).
- Verified all 12 mandatory transition dates (`2026-03-26`, `2026-03-27`, `2026-04-15`, `2026-04-16`, `2026-06-30`, `2026-07-01`, `2026-10-31`, `2026-11-01`, `2026-12-31`, `2027-01-01`, `2027-03-31`, `2027-04-01`) plus point-in-time backtest anti-leakage on superseding decrees.
