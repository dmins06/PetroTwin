"""PetroTwin V2 Historical Fuel Tax Data module.

Provides independent legal tax policy storage, validation, normalization,
Effective-Date Temporal Join, and point-in-time leakage-safe policy lookup
(``get_tax_policy``) for future Hybrid Forecasting integration.
"""

from petrotwin.taxes.pipeline import run_tax_pipeline
from petrotwin.taxes.schema import (
    DAILY_TAX_COLUMNS,
    FUEL_CYCLE_TAX_COLUMNS,
    HISTORICAL_START_DATE,
    POLICY_COLUMNS,
    SOURCE_COLUMNS,
    TaxPolicyLookupResult,
)
from petrotwin.taxes.temporal import (
    TaxPolicyRepository,
    build_daily_tax_rates,
    build_fuel_cycle_tax_rates,
    compute_coverage_report,
    get_tax_policy,
)
from petrotwin.taxes.validator import TaxValidationError, validate_policies

__all__ = [
    "DAILY_TAX_COLUMNS",
    "FUEL_CYCLE_TAX_COLUMNS",
    "HISTORICAL_START_DATE",
    "POLICY_COLUMNS",
    "SOURCE_COLUMNS",
    "TaxPolicyLookupResult",
    "TaxPolicyRepository",
    "TaxValidationError",
    "build_daily_tax_rates",
    "build_fuel_cycle_tax_rates",
    "compute_coverage_report",
    "get_tax_policy",
    "run_tax_pipeline",
    "validate_policies",
]
