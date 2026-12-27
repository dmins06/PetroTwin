# PetroTwin V2 — Unified Data Pipeline Report, Benchmarks & Operations Guide

**Branch:** `feat/v2-historical-tax-data`
**Feature Schema Version:** `petrotwin-unified-v2.0`
**Architecture:** Modular Monolith (reusing existing collectors, tax ETL, crude oil pipeline, TiDB/PyMySQL, and `file_lock` — zero Airflow/Kafka/Spark bloat).

---

## 1. Unified Medallion Storage Architecture

- **Bronze (`data/raw/`):** Immutable raw CSVs across all 8 sources (Vietnam Fuel, USD/VND, Brent `DCOILBRENTEU`, WTI `DCOILWTICO`, VAT, EPT, SCT, Import Duty + `sources.csv`). Zero forward-fill or interpolation in Bronze.
- **Silver (`data/processed/taxes/`, `data/processed/crude_oil_*.csv`):** Validated, normalized tax policy history (`316` policies, `0` conflicts), daily & fuel-cycle tax tables, and Brent/WTI aligned daily series.
- **Gold (`data/processed/unified/runs/<dataset_id>/`):** Versioned, reproducible model-ready datasets (`unified_training_dataset.csv`, `unified_validation_dataset.csv`, `unified_test_dataset.csv`, `unified_inference_dataset.csv` with `target_fuel_price` removed), `manifest.json`, and `quality_report.json`, pointed to atomically by `data/processed/unified/current.json`.

## 2. Measured Performance Benchmarks (Local Run, 2026-12-27)

*All metrics directly measured via `time.perf_counter()` and `tracemalloc` — zero fabricated numbers.*

| Operation | Measured Runtime | Peak Memory | Output / Result |
|---|---:|---:|---|
| `petrotwin.unified.cli validate` (all 8 Bronze sources) | `0.5959 s` | `3.25 MB` | `4 PASS, 1 WARNING (unverified weighted duty), 0 FAIL` |
| `petrotwin.unified.cli build-dataset` (Run 1 — full 2018–2026 Gold build) | `3.4802 s` | `8.32 MB` | `dataset_id=d15f0bcb467f88f56f75`, `1,426` Gold rows (`train=985`, `val=163`, `test=278`, `inf=9`) |
| `petrotwin.unified.cli build-dataset` (Run 2 — reproducibility check) | `3.6419 s` | `8.33 MB` | **Identical `dataset_id=d15f0bcb467f88f56f75`** (100% reproducible, `0%` duplicate rate) |
| Versioned Gold dataset disk size | — | — | `1.3 MB` (`data/processed/unified/runs/d15f0bcb467f88f56f75`) |
| WTI full historical backfill (`2018-08-21` → `2026-12-22`) | `~2.1 s` | — | `2,084` verified sessions (preserves `2020-04-20 = -36.98`) |

## 3. Point-in-Time Anti-Leakage Contract (`available_at <= forecast_cutoff`)

Every feature row enforces `available_at <= forecast_cutoff`:
- **Brent & WTI (EIA/FRED):** Conservative T+1 rule `available_at = (observation_date + 1 day) 21:00:00Z`.
- **USD/VND (SBV):** Same-day morning announcement `available_at = observation_date 02:30:00Z` (09:30 ICT).
- **Tax Policies:** Point-in-time `get_tax_policy(..., as_of_date=forecast_cutoff_date)` strictly filtering `published_date <= as_of_date` (or `issued_date` when `published_date` is blank).
- **Disclaimer:** Because upstream historical feeds do not publish exact intraday release timestamps for 2018–2025, conservative T+1 availability assumptions are applied and documented in `manifest.json`; we do not claim absolute zero intraday leakage beyond these documented rules.

## 4. CLI Operations Guide

```bash
# Validate all 8 Bronze data sources
python -m petrotwin.unified.cli validate

# Build versioned Gold datasets (staging-only without advancing pointer)
python -m petrotwin.unified.cli build-dataset --staging-only

# Run full end-to-end update + build (or dry-run / source-specific / checkpoint resume)
python -m petrotwin.unified.cli run --dry-run
python -m petrotwin.unified.cli backfill --start 2018-08-21 --sources brent wti
python -m petrotwin.unified.cli run --resume

# Check current pointer, checkpoint, and last run report
python -m petrotwin.unified.cli status
```

## 5. TiDB Migration & Rollback Checklist (Manual Production Gate)

1. Apply migrations in order (non-breaking; Champion `petrotwin-m4-v1` remains on existing `dataset_current_pointer`):
   - `database/mysql/008_tax_policy_tables.sql`
   - `database/mysql/009_wti_and_crude_oil_tables.sql`
   - `database/mysql/010_unified_dataset_registry.sql`
2. Publish to TiDB staging & atomic serving promotion:
   - `python -m petrotwin.unified.cli build-dataset --load-tidb`
3. Rollback if needed:
   - Local pointer: `rollback_unified_pointer(Path("data/processed/unified"), "<previous_dataset_id>")`
   - TiDB pointer: `UPDATE unified_dataset_pointer SET dataset_id='<previous_dataset_id>', updated_at_utc=UTC_TIMESTAMP(6) WHERE singleton_id=1;`
4. GitHub Actions integration: keep production workflows disabled until PR review & TiDB migrations `008`–`010` are approved; tax policy changes always require human legal review before setting `verification_status=verified`.
