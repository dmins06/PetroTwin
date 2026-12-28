# PetroTwin V2 — Historical Fuel Tax Data Dictionary

**Coverage:** `2018-08-21` to `2026-12-27`
**Directory Layout:**
- Raw legal CSVs: `data/raw/taxes/{vat_rates,environmental_tax_rates,special_consumption_tax_rates,import_duty_rates,sources}.csv`
- Processed datasets: `data/processed/taxes/{tax_policy_history,daily_tax_rates,fuel_cycle_tax_rates}.csv` and `coverage_report.json`
- TiDB migration: `database/mysql/008_tax_policy_tables.sql`

## 1. Tax Policy Schema (20 Columns)

| Column | Type | Description / Convention |
|---|---|---|
| `policy_id` | string (PK) | Unique deterministic identifier (`<TAX>_<fuel_type>_<YYYYMMDD>_<DOC>`). |
| `fuel_type` | enum | Canonical PetroTwin `product_id` (10 fuels; E10 RON95-III strictly separated from RON95-III). |
| `tax_type` | enum | `VAT`, `EPT`, `SCT`, `IMPORT_DUTY`. |
| `tax_rate` | decimal \| blank | Stored as numeric percent (`8` = 8%, NEVER `0.08`). Blank for `EPT` and all non-numeric statuses (`not_taxable`, `no_declaration_payment_required`, `tax_exempt`, `not_applicable`, `unverified`). |
| `tax_amount` | decimal \| blank | Statutory absolute amount (`EPT` in `VND/liter` or `VND/kg`). For E5/E10, stores exact statutory UBTVQH rate for `"Xăng, trừ etanol"` — never assumes unverified batch blend ratio. |
| `tax_unit` | enum | `%` (VAT, SCT, IMPORT_DUTY) or `VND/liter` / `VND/kg` (EPT). |
| `tax_status` | enum | Strict 7-value taxonomy: `taxable_positive`, `zero_rated`, `tax_exempt`, `not_taxable`, `no_declaration_payment_required`, `not_applicable`, `unverified`. |
| `hs_code` | string | Vietnam Customs HS code (`2710.12.24`, `2710.12.25`, `2710.19.71`, `2710.19.83`, `2710.19.79`). |
| `import_tax_regime` | enum | `N/A`, `MFN`, `ordinary`, `FTA`, `weighted_average_actual`. Never equates `MFN` with `weighted_average_actual`. |
| `country_of_origin` | string | `ALL`, `WTO_MFN`, `WEIGHTED_MIX`, or FTA partner code. |
| `issued_date` | ISO date | Date signed/issued (`YYYY-MM-DD`). |
| `published_date` | ISO date | Public release date (`YYYY-MM-DD`); governs point-in-time knowledge cutoff (`as_of_date`). |
| `effective_from` | ISO date | Inclusive start date (`YYYY-MM-DD`). E.g. `24:00 2026-03-26` (QĐ `482/QĐ-TTg`) maps to `2026-03-27`. |
| `effective_to` | ISO date \| blank | Inclusive end date (`YYYY-MM-DD`), or blank for permanent base statutes (`48/2024/QH15`, `579/2018/UBTVQH14`, `66/2025/QH15`, `26/2023/NĐ-CP`). |
| `document_number` | string | Official legal citation traced to `sources.csv`. |
| `source_url` | URL | Official HTTPS URL (`vanban.chinhphu.vn`, `vbpl.vn`, `mof.gov.vn`). |
| `source_section` | string | Specific Article / Clause / Annex. |
| `retrieved_at` | ISO UTC | Retrieval timestamp (`YYYY-MM-DDTHH:MM:SSZ`). |
| `verification_status` | enum | `verified`, `partially_verified`, `unverified`. |
| `notes` | string | Statutory scope, exclusions, bio-ethanol portion rules, or unverified explanation. |

## 2. Product Market History vs. Statutory Tax Timeline

Statutory tax policies cover `2018-08-21`–`2026-12-27` for all 10 fuels, while `fuel_cycle_tax_rates.csv` joins **strictly** to actual observed market price events (zero synthetic observations):
- `gasoline_e10_ron95_iii`: observed `2025-07-31` → `2026-12-24` (82 events; never renamed from `gasoline_ron95_iii`).
- `gasoline_ron95_iii`: observed `2018-08-21` → `2026-05-28` (287 events).
- `gasoline_e5_ron92_ii` & `diesel_005s_ii`: observed `2018-08-21` → `2026-12-24` (318 events each).
- `diesel_0001s_v`: observed `2024-09-26` → `2026-12-24` (127 events).
- `kerosene_ko`: observed `2018-08-21` → `2026-03-07` (269 events).
- `fuel_oil_35s` (`2018-08-21` → `2024-05-30`, 33 events), `fuel_oil_3s` (`2018-08-21` → `2019-11-30`, 32 events), `gasoline_ron95_iv` & `diesel_0005s_iv` (`2018-08-21` → `2018-12-31`, 10 events each).
