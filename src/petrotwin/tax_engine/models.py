"""Data models for the PetroTwin V2 rule-based Tax Policy Engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass(frozen=True)
class TaxComponentSnapshot:
    """Single resolved statutory tax component with full legal provenance."""

    tax_type: str
    fuel_type: str
    target_date: date
    as_of_date: date
    import_tax_regime: str
    found: bool
    policy_id: str | None
    tax_rate: float | None  # Percentage (e.g. 10.0 for 10%)
    tax_amount: float | None  # Absolute VND/liter or VND/kg
    tax_unit: str | None
    tax_status: str
    document_number: str | None
    source_url: str | None
    verification_status: str
    effective_from: date | None
    effective_to: date | None

    def effective_cash_rate(self) -> float | None:
        """Return effective cash percentage rate while preserving statutory tax_status semantics."""
        if not self.found or self.verification_status != "verified":
            return None
        if self.tax_status in {
            "zero_rated",
            "exempt",
            "not_taxable",
            "no_declaration_payment_required",
            "no_vat_declaration_payment",
            "not_applicable",
        }:
            return 0.0
        return self.tax_rate

    def effective_cash_amount(self) -> float | None:
        """Return effective cash fixed VND amount while preserving statutory tax_status semantics."""
        if not self.found or self.verification_status != "verified":
            return None
        if self.tax_status in {"zero_rated", "exempt", "not_taxable", "not_applicable"}:
            return 0.0
        return self.tax_amount

    def to_dict(self) -> dict[str, Any]:
        return {
            "tax_type": self.tax_type,
            "fuel_type": self.fuel_type,
            "target_date": self.target_date.isoformat(),
            "as_of_date": self.as_of_date.isoformat(),
            "import_tax_regime": self.import_tax_regime,
            "found": self.found,
            "policy_id": self.policy_id,
            "tax_rate": self.tax_rate,
            "tax_amount": self.tax_amount,
            "tax_unit": self.tax_unit,
            "tax_status": self.tax_status,
            "document_number": self.document_number,
            "source_url": self.source_url,
            "verification_status": self.verification_status,
            "effective_from": self.effective_from.isoformat() if self.effective_from else None,
            "effective_to": self.effective_to.isoformat() if self.effective_to else None,
        }


@dataclass(frozen=True)
class TaxPolicySnapshot:
    """All four statutory fuel taxes resolved point-in-time for a fuel and date."""

    fuel_type: str
    target_date: date
    as_of_date: date
    vat: TaxComponentSnapshot
    ept: TaxComponentSnapshot
    sct: TaxComponentSnapshot
    import_duty_mfn: TaxComponentSnapshot
    import_duty_weighted: TaxComponentSnapshot

    def to_dict(self) -> dict[str, Any]:
        return {
            "fuel_type": self.fuel_type,
            "target_date": self.target_date.isoformat(),
            "as_of_date": self.as_of_date.isoformat(),
            "vat": self.vat.to_dict(),
            "ept": self.ept.to_dict(),
            "sct": self.sct.to_dict(),
            "import_duty_mfn": self.import_duty_mfn.to_dict(),
            "import_duty_weighted": self.import_duty_weighted.to_dict(),
        }


@dataclass(frozen=True)
class DecompositionFeasibility:
    """Assessment of whether Method A (full pre-tax price decomposition) is legally & empirically feasible."""

    method_a_feasible: bool
    recommended_method: str
    available_components: list[str]
    missing_components: list[str]
    rationale: str


@dataclass(frozen=True)
class TaxCalculationTrace:
    """Auditable legal and mathematical trace of a policy delta or scenario calculation."""

    engine_version: str
    method: str
    reference_documents: list[str]
    target_documents: list[str]
    formula_steps: list[str]
    applied_assumptions: list[str]
    missing_inputs: list[str]
    unverified_components: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "engine_version": self.engine_version,
            "method": self.method,
            "reference_documents": self.reference_documents,
            "target_documents": self.target_documents,
            "formula_steps": self.formula_steps,
            "applied_assumptions": self.applied_assumptions,
            "missing_inputs": self.missing_inputs,
            "unverified_components": self.unverified_components,
        }


@dataclass(frozen=True)
class PolicyDeltaResult:
    """Result of Method B incremental policy adjustment between reference_date and target_date."""

    fuel_type: str
    reference_date: date
    target_date: date
    as_of_date: date
    baseline_price_vnd: float
    policy_changed: bool
    verified_delta_vnd: float
    ept_delta_vnd: float
    vat_delta_vnd: float
    sct_delta_vnd: float | None
    import_duty_delta_vnd: float | None
    adjusted_forecast_vnd: float
    adjustment_status: str  # "no_change" | "verified_exact" | "partial_verified_missing_base" | "unverified_held_baseline"
    reference_snapshot: TaxPolicySnapshot
    target_snapshot: TaxPolicySnapshot
    trace: TaxCalculationTrace

    def to_dict(self) -> dict[str, Any]:
        return {
            "fuel_type": self.fuel_type,
            "reference_date": self.reference_date.isoformat(),
            "target_date": self.target_date.isoformat(),
            "as_of_date": self.as_of_date.isoformat(),
            "baseline_price_vnd": self.baseline_price_vnd,
            "policy_changed": self.policy_changed,
            "verified_delta_vnd": self.verified_delta_vnd,
            "ept_delta_vnd": self.ept_delta_vnd,
            "vat_delta_vnd": self.vat_delta_vnd,
            "sct_delta_vnd": self.sct_delta_vnd,
            "import_duty_delta_vnd": self.import_duty_delta_vnd,
            "adjusted_forecast_vnd": self.adjusted_forecast_vnd,
            "adjustment_status": self.adjustment_status,
            "trace": self.trace.to_dict(),
        }


@dataclass(frozen=True)
class TaxScenarioResult:
    """Conditional what-if scenario result (explicitly distinguished from baseline & official prices)."""

    scenario_name: str
    is_hypothetical_scenario: bool
    fuel_type: str
    target_date: date
    baseline_forecast_vnd: float
    estimated_incremental_impact_vnd: float
    adjusted_forecast_vnd: float
    hypothetical_policy: dict[str, Any]
    applied_assumptions: list[str]
    missing_inputs: list[str]
    verification_status: str
    trace: TaxCalculationTrace = field(repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario_name": self.scenario_name,
            "is_hypothetical_scenario": self.is_hypothetical_scenario,
            "fuel_type": self.fuel_type,
            "target_date": self.target_date.isoformat(),
            "baseline_forecast_vnd": self.baseline_forecast_vnd,
            "estimated_incremental_impact_vnd": self.estimated_incremental_impact_vnd,
            "adjusted_forecast_vnd": self.adjusted_forecast_vnd,
            "hypothetical_policy": self.hypothetical_policy,
            "applied_assumptions": self.applied_assumptions,
            "missing_inputs": self.missing_inputs,
            "verification_status": self.verification_status,
            "trace": self.trace.to_dict(),
        }
