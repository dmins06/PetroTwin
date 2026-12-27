# PetroTwin V2 — Tax Data Update & Operations Guide

## 1. Adding a New Tax Legal Document (Incremental Update)

1. Verify the original signed document & annex on `vanban.chinhphu.vn`, `vbpl.vn`, `mof.gov.vn`, or `moit.gov.vn`.
2. Add the document citation to `data/raw/taxes/sources.csv`.
3. Update the corresponding raw CSV(s) under `data/raw/taxes/`:
   - Close `effective_to` on the superseded policy record (day before new `effective_from`) so no overlapping periods occur.
   - Append the new policy row(s) with exact `issued_date`, `published_date`, `effective_from`, `effective_to`, `document_number`, `source_url`, and `source_section`.
   - Never overwrite verified historical rows with unverified data.
   - Store percentage rates as numbers (`8`, not `0.08`).
4. Run the idempotent ETL pipeline:
   ```bash
   python -m petrotwin.taxes.pipeline
   ```
   Optional: add `--check-sources` to live-verify `vanban.chinhphu.vn` document URLs.
5. Run the test suite:
   ```bash
   pytest tests/unit/test_tax_pipeline.py -q
   ```

## 2. Applying TiDB Migration & Loading Tax Tables (Manual Approval Required)

1. Apply `database/mysql/008_tax_policy_tables.sql` to TiDB.
2. Upsert verified tax datasets idempotently:
   ```bash
   python -m petrotwin.taxes.pipeline --load-tidb
   ```

## 3. Leakage-Safe Querying for Backtesting & Future Tax Engine

```python
from petrotwin.taxes import get_tax_policy

# Backtesting: as_of_date guarantees future decrees are never visible
res = get_tax_policy("gasoline_e10_ron95_iii", "VAT", target_date="2026-04-20", as_of_date="2026-04-01")

# Future projection past effective_to: opt-in explicit carry-forward assumption
proj = get_tax_policy(
    "gasoline_e10_ron95_iii", "VAT",
    target_date="2027-01-15", as_of_date="2026-12-27",
    allow_carry_forward_assumption=True,
)
```
