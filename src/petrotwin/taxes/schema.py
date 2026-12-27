"""Canonical schema, constants, and data structures for PetroTwin V2 tax policies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

POLICY_COLUMNS: list[str] = [
    "policy_id",
    "fuel_type",
    "tax_type",
    "tax_rate",
    "tax_amount",
    "tax_unit",
    "tax_status",
    "hs_code",
    "import_tax_regime",
    "country_of_origin",
    "issued_date",
    "published_date",
    "effective_from",
    "effective_to",
    "document_number",
    "source_url",
    "source_section",
    "retrieved_at",
    "verification_status",
    "notes",
]

SOURCE_COLUMNS: list[str] = [
    "document_number",
    "title",
    "issuing_authority",
    "tax_types_covered",
    "issued_date",
    "published_date",
    "effective_from",
    "effective_to",
    "source_url",
    "attachment_url",
    "verification_status",
    "retrieved_at",
    "notes",
]

DAILY_TAX_COLUMNS: list[str] = [
    "date",
    "fuel_type",
    "tax_type",
    "import_tax_regime",
    "tax_rate",
    "tax_amount",
    "tax_unit",
    "tax_status",
    "policy_id",
    "document_number",
    "source_url",
    "verification_status",
    "is_verified",
]

FUEL_CYCLE_TAX_COLUMNS: list[str] = [
    "effective_at_local",
    "effective_date",
    "fuel_type",
    "tax_type",
    "import_tax_regime",
    "tax_rate",
    "tax_amount",
    "tax_unit",
    "tax_status",
    "policy_id",
    "document_number",
    "source_url",
    "verification_status",
    "is_verified",
]

RAW_TAX_FILES: dict[str, str] = {
    "VAT": "vat_rates.csv",
    "EPT": "environmental_tax_rates.csv",
    "SCT": "special_consumption_tax_rates.csv",
    "IMPORT_DUTY": "import_duty_rates.csv",
}

VALID_TAX_TYPES: frozenset[str] = frozenset(RAW_TAX_FILES.keys())

VALID_FUEL_TYPES: frozenset[str] = frozenset({
    "gasoline_ron95_iii",
    "gasoline_ron95_iv",
    "gasoline_e5_ron92_ii",
    "gasoline_e10_ron95_iii",
    "diesel_005s_ii",
    "diesel_0001s_v",
    "diesel_0005s_iv",
    "kerosene_ko",
    "fuel_oil_35s",
    "fuel_oil_3s",
})

TARGET_PRIMARY_FUELS: frozenset[str] = frozenset({
    "gasoline_e10_ron95_iii",
    "gasoline_e5_ron92_ii",
    "diesel_0001s_v",
    "diesel_005s_ii",
})

GASOLINE_FUELS: frozenset[str] = frozenset({
    "gasoline_ron95_iii",
    "gasoline_ron95_iv",
    "gasoline_e5_ron92_ii",
    "gasoline_e10_ron95_iii",
})

VALID_TAX_UNITS: dict[str, frozenset[str]] = {
    "VAT": frozenset({"%"}),
    "SCT": frozenset({"%"}),
    "IMPORT_DUTY": frozenset({"%"}),
    "EPT": frozenset({"VND/liter", "VND/kg"}),
}

VALID_TAX_STATUSES: frozenset[str] = frozenset({
    "taxable_positive",
    "zero_rated",
    "tax_exempt",
    "not_taxable",
    "no_declaration_payment_required",
    "not_applicable",
    "unverified",
})

# Statuses that must leave numeric tax_rate / tax_amount blank (NULL) so they are
# never conflated with statutory zero_rated (0% or 0 VND/liter).
NON_NUMERIC_TAX_STATUSES: frozenset[str] = frozenset({
    "tax_exempt",
    "not_taxable",
    "no_declaration_payment_required",
    "not_applicable",
    "unverified",
})

VALID_VERIFICATION_STATUSES: frozenset[str] = frozenset({
    "verified",
    "partially_verified",
    "unverified",
})

VALID_IMPORT_REGIMES: frozenset[str] = frozenset({
    "N/A",
    "MFN",
    "ordinary",
    "FTA",
    "weighted_average_actual",
})

HISTORICAL_START_DATE = date(2018, 8, 21)


@dataclass(frozen=True)
class TaxPolicyLookupResult:
    """Result of point-in-time legal tax policy lookup (leakage-safe)."""

    fuel_type: str
    tax_type: str
    target_date: date
    as_of_date: date
    import_tax_regime: str
    found: bool
    policy_id: str | None = None
    tax_rate: float | None = None
    tax_amount: float | None = None
    tax_unit: str | None = None
    tax_status: str = "unverified"
    document_number: str | None = None
    source_url: str | None = None
    verification_status: str = "unverified"
    effective_from: date | None = None
    effective_to: date | None = None
    assumption_applied: bool = False
    assumption_note: str | None = None
