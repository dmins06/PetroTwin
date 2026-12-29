"""Rule-based Tax Policy Engine for PetroTwin V2.

Strictly deterministic legal-rule engine (NOT a second ML model).
Implements:
- Policy Resolver (point-in-time via TaxPolicyRepository)
- Price Decomposition Feasibility Assessment (Method A vs Method B)
- Incremental Policy Delta Calculator (Method B, anti-double-counting)
- Conditional Tax & Market What-If Scenario Simulator
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

from petrotwin.tax_engine.models import (
    DecompositionFeasibility,
    PolicyDeltaResult,
    TaxCalculationTrace,
    TaxComponentSnapshot,
    TaxPolicySnapshot,
    TaxScenarioResult,
)
from petrotwin.taxes.temporal import TaxPolicyRepository

TAX_ENGINE_VERSION = "petrotwin-tax-engine-v2.0.0"
DEFAULT_TAX_POLICY_CSV = Path("data/processed/taxes/tax_policy_history.csv")

PRODUCT_PRICE_UNITS: dict[str, str] = {
    "fuel_oil_35s": "VND/kg",
    "fuel_oil_3s": "VND/kg",
}

BIOFUEL_FOSSIL_SHARES: dict[str, float] = {
    "gasoline_e5_ron92_ii": 0.95,
    "gasoline_e10_ron95_iii": 0.90,
}


def _to_date(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip()[:10])


class TaxPolicyEngine:
    """Deterministic, auditable Vietnam fuel tax policy engine."""

    def __init__(self, repository: TaxPolicyRepository) -> None:
        self.repository = repository
        self.engine_version = TAX_ENGINE_VERSION

    @classmethod
    def from_csv(cls, policy_history_csv: str | Path = DEFAULT_TAX_POLICY_CSV) -> TaxPolicyEngine:
        return cls(TaxPolicyRepository.from_csv(Path(policy_history_csv)))

    def _resolve_one(
        self,
        fuel_type: str,
        tax_type: str,
        target_date: date,
        as_of_date: date,
        *,
        import_tax_regime: str | None = None,
    ) -> TaxComponentSnapshot:
        res = self.repository.get_tax_policy(
            fuel_type=fuel_type,
            tax_type=tax_type,
            target_date=target_date,
            as_of_date=as_of_date,
            import_tax_regime=import_tax_regime,
            allow_carry_forward_assumption=False,
        )
        return TaxComponentSnapshot(
            tax_type=res.tax_type,
            fuel_type=res.fuel_type,
            target_date=res.target_date,
            as_of_date=res.as_of_date,
            import_tax_regime=res.import_tax_regime,
            found=res.found,
            policy_id=res.policy_id,
            tax_rate=res.tax_rate,
            tax_amount=res.tax_amount,
            tax_unit=res.tax_unit,
            tax_status=res.tax_status,
            document_number=res.document_number,
            source_url=res.source_url,
            verification_status=res.verification_status,
            effective_from=res.effective_from,
            effective_to=res.effective_to,
        )

    def resolve_snapshot(
        self,
        fuel_type: str,
        target_date: date | datetime | str,
        as_of_date: date | datetime | str | None = None,
    ) -> TaxPolicySnapshot:
        """Resolve all 4 statutory fuel taxes strictly using knowledge available on/before as_of_date."""
        t_date = _to_date(target_date)
        a_date = _to_date(as_of_date) if as_of_date is not None else t_date
        return TaxPolicySnapshot(
            fuel_type=fuel_type,
            target_date=t_date,
            as_of_date=a_date,
            vat=self._resolve_one(fuel_type, "VAT", t_date, a_date),
            ept=self._resolve_one(fuel_type, "EPT", t_date, a_date),
            sct=self._resolve_one(fuel_type, "SCT", t_date, a_date),
            import_duty_mfn=self._resolve_one(
                fuel_type, "IMPORT_DUTY", t_date, a_date, import_tax_regime="MFN"
            ),
            import_duty_weighted=self._resolve_one(
                fuel_type,
                "IMPORT_DUTY",
                t_date,
                a_date,
                import_tax_regime="weighted_average_actual",
            ),
        )

    @staticmethod
    def assess_decomposition_feasibility() -> DecompositionFeasibility:
        """Assess Method A (full pre-tax decomposition) vs Method B (incremental policy adjustment).

        Under Decrees 83/2014, 95/2021, 80/2023 and Circular 104/2021/TT-BTC, official retail base price is:
            BasePrice = (CIF_refined + ImportDuty_weighted + SCT + DomesticPremium + BusinessCost
                         + BOG_provision + StandardProfit + EPT) * (1 + VAT)
        Because refined Platts MOPS CIF, import/domestic blending weights, standard business cost,
        and quarterly weighted-average import duty (10 unverified periods) are not completely
        available in verified historical form, full pre-tax decomposition (Method A) is NOT feasible
        without fabricating unobserved components.
        """
        return DecompositionFeasibility(
            method_a_feasible=False,
            recommended_method="method_b_incremental_policy_adjustment",
            available_components=[
                "retail_fuel_price_vnd (COMECO / MOIT official announcements)",
                "VAT statutory rate & status (2018-08-21 to present, verified)",
                "EPT fixed VND/liter statutory amount (2018-08-21 to present, verified)",
                "SCT statutory percentage rate (2018-08-21 to present, verified)",
                "IMPORT_DUTY MFN statutory ceiling rate (verified, NOT actual weighted-average)",
                "Brent & WTI crude spot prices (EIA/FRED — market proxies, NOT refined MOPS CIF)",
                "SBV USD/VND central reference rate",
            ],
            missing_components=[
                "Platts Singapore MOPS refined product CIF prices (RON95/RON92/DO/KO)",
                "Quarterly import vs domestic refinery share weights (Decree 95/2021 & 80/2023)",
                "IMPORT_DUTY weighted_average_actual quarterly MOF notifications (unverified)",
                "Time-varying standard business cost & transport/port premiums (Circular 104/2021)",
                "Exact per-cycle BOG provision & disbursement ledger for all historical periods",
            ],
            rationale=(
                "Method A (full pre-tax decomposition) cannot be executed without fabricating unobserved "
                "CIF, premium, and weighted-average import duty components. Method B (incremental policy "
                "adjustment on top of tax-inclusive SARIMAX baseline) is mathematically exact for EPT "
                "and VAT transitions, preserves anti-double-counting (delta=0 when policy is unchanged), "
                "and transparently flags SCT/Import Duty base-component gaps."
            ),
        )

    def compute_policy_delta(
        self,
        *,
        fuel_type: str,
        baseline_price_vnd: float,
        reference_date: date | datetime | str,
        target_date: date | datetime | str,
        as_of_date: date | datetime | str | None = None,
        cif_plus_import_duty_vnd: float | None = None,
        price_unit: str | None = None,
        biofuel_fossil_share: float | None = None,
    ) -> PolicyDeltaResult:
        """Compute verified Method B incremental tax policy delta between reference_date and target_date.

        Anti-double-counting invariant:
        - ``baseline_price_vnd`` is assumed to already reflect the tax policy active on ``reference_date``.
        - When statutory effective tax parameters do not change between ``reference_date`` and
          ``target_date``, ``verified_delta_vnd == 0.0`` and ``adjusted_forecast_vnd == baseline_price_vnd``.
        - Never substitutes MFN for unverified weighted-average import duty.
        - Never fabricates CIF to estimate SCT changes when ``cif_plus_import_duty_vnd`` is not provided.
        """
        if baseline_price_vnd <= 0:
            raise ValueError("baseline_price_vnd must be strictly positive.")

        ref_date = _to_date(reference_date)
        tgt_date = _to_date(target_date)
        a_date = _to_date(as_of_date) if as_of_date is not None else tgt_date

        ref_snap = self.resolve_snapshot(fuel_type, ref_date, as_of_date=a_date)
        tgt_snap = self.resolve_snapshot(fuel_type, tgt_date, as_of_date=a_date)

        ref_docs = sorted(
            {
                c.document_number
                for c in (ref_snap.vat, ref_snap.ept, ref_snap.sct, ref_snap.import_duty_mfn)
                if c.document_number
            }
        )
        tgt_docs = sorted(
            {
                c.document_number
                for c in (tgt_snap.vat, tgt_snap.ept, tgt_snap.sct, tgt_snap.import_duty_mfn)
                if c.document_number
            }
        )

        if biofuel_fossil_share is not None and not (0.0 < biofuel_fossil_share <= 1.0):
            raise ValueError("biofuel_fossil_share must be in (0, 1].")

        ref_vat = ref_snap.vat.effective_cash_rate()
        tgt_vat = tgt_snap.vat.effective_cash_rate()
        ref_ept = ref_snap.ept.effective_cash_amount()
        tgt_ept = tgt_snap.ept.effective_cash_amount()
        ref_sct = ref_snap.sct.effective_cash_rate()
        tgt_sct = tgt_snap.sct.effective_cash_rate()

        missing_inputs: list[str] = []
        unverified_components: list[str] = []
        formula_steps: list[str] = []
        assumptions: list[str] = [
            f"Baseline SARIMAX price ({baseline_price_vnd:.2f} VND) embeds tax regime active on {ref_date.isoformat()}.",
            "Statutory cascade: EPT is included in the VAT tax base (Decree 95/2021 & Decree 80/2023).",
        ]

        if fuel_type in BIOFUEL_FOSSIL_SHARES:
            if biofuel_fossil_share is not None:
                if ref_ept is not None:
                    ref_ept *= biofuel_fossil_share
                if tgt_ept is not None:
                    tgt_ept *= biofuel_fossil_share
                assumptions.append(
                    f"Applied caller-supplied fossil gasoline share {biofuel_fossil_share:.2f} to {fuel_type} EPT."
                )
            else:
                assumptions.append(
                    f"Biofuel note: statutory EPT applies only to fossil gasoline fraction "
                    f"(typical {BIOFUEL_FOSSIL_SHARES[fuel_type]:.0%} for {fuel_type}); raw statutory rate used without blend assumption."
                )

        if tgt_snap.import_duty_weighted.verification_status != "verified":
            unverified_components.append("IMPORT_DUTY:weighted_average_actual")
            missing_inputs.append(
                "Weighted-average actual import duty is unverified; MFN ceiling is NOT substituted."
            )

        # If core VAT or EPT is unverified, refuse to fabricate an adjustment
        if ref_vat is None or tgt_vat is None or ref_ept is None or tgt_ept is None:
            if ref_vat is None or tgt_vat is None:
                unverified_components.append("VAT")
            if ref_ept is None or tgt_ept is None:
                unverified_components.append("EPT")
            trace = TaxCalculationTrace(
                engine_version=self.engine_version,
                method="method_b_incremental_policy_adjustment",
                reference_documents=ref_docs,
                target_documents=tgt_docs,
                formula_steps=["Core VAT or EPT policy unverified; baseline held unchanged (delta = 0)."],
                applied_assumptions=assumptions,
                missing_inputs=missing_inputs,
                unverified_components=unverified_components,
            )
            return PolicyDeltaResult(
                fuel_type=fuel_type,
                reference_date=ref_date,
                target_date=tgt_date,
                as_of_date=a_date,
                baseline_price_vnd=round(baseline_price_vnd, 2),
                policy_changed=False,
                verified_delta_vnd=0.0,
                ept_delta_vnd=0.0,
                vat_delta_vnd=0.0,
                sct_delta_vnd=None,
                import_duty_delta_vnd=None,
                adjusted_forecast_vnd=round(baseline_price_vnd, 2),
                adjustment_status="unverified_held_baseline",
                reference_snapshot=ref_snap,
                target_snapshot=tgt_snap,
                trace=trace,
            )

        ept_changed = abs(tgt_ept - ref_ept) > 1e-9
        vat_changed = abs(tgt_vat - ref_vat) > 1e-9
        sct_changed = (
            ref_sct is not None
            and tgt_sct is not None
            and abs(tgt_sct - ref_sct) > 1e-9
        )
        policy_changed = ept_changed or vat_changed or sct_changed

        # Strict anti-double-counting: when no verified statutory rate/amount changes, delta is 0.0
        if not policy_changed:
            formula_steps.append(
                f"No statutory change between {ref_date.isoformat()} and {tgt_date.isoformat()} "
                f"(VAT={tgt_vat}%, EPT={tgt_ept} VND, SCT={tgt_sct}%); Policy Delta = 0.00 VND."
            )
            trace = TaxCalculationTrace(
                engine_version=self.engine_version,
                method="method_b_incremental_policy_adjustment",
                reference_documents=ref_docs,
                target_documents=tgt_docs,
                formula_steps=formula_steps,
                applied_assumptions=assumptions,
                missing_inputs=missing_inputs,
                unverified_components=unverified_components,
            )
            return PolicyDeltaResult(
                fuel_type=fuel_type,
                reference_date=ref_date,
                target_date=tgt_date,
                as_of_date=a_date,
                baseline_price_vnd=round(baseline_price_vnd, 2),
                policy_changed=False,
                verified_delta_vnd=0.0,
                ept_delta_vnd=0.0,
                vat_delta_vnd=0.0,
                sct_delta_vnd=0.0 if (ref_sct is not None and tgt_sct is not None) else None,
                import_duty_delta_vnd=None,
                adjusted_forecast_vnd=round(baseline_price_vnd, 2),
                adjustment_status="no_change",
                reference_snapshot=ref_snap,
                target_snapshot=tgt_snap,
                trace=trace,
            )

        # Exact Method B algebraic decomposition for VAT + EPT (no unobserved CIF required):
        # P_ref = P_pre_vat * (1 + vat_ref/100)  =>  P_pre_vat = P_ref / (1 + vat_ref/100)
        pre_vat_ref = baseline_price_vnd / (1.0 + ref_vat / 100.0)
        expected_price_unit = price_unit or PRODUCT_PRICE_UNITS.get(fuel_type, "VND/liter")
        ept_unit = tgt_snap.ept.tax_unit or ref_snap.ept.tax_unit or "VND/liter"
        unit_mismatch = ept_changed and (ept_unit != expected_price_unit)

        status = "verified_exact"
        if unit_mismatch:
            ept_delta_vnd = 0.0
            status = "partial_verified_missing_base"
            missing_inputs.append(
                f"EPT unit ({ept_unit}) does not match {fuel_type} price unit ({expected_price_unit}); "
                "EPT delta is NOT added without density conversion."
            )
            unverified_components.append("EPT_unit_mismatch")
            formula_steps.append(
                f"EPT unit mismatch ({ept_unit} vs {expected_price_unit}): EPT delta held at 0.00 VND."
            )
        else:
            raw_ept_diff = tgt_ept - ref_ept
            # Step 1: EPT delta (evaluated at target VAT multiplier)
            ept_delta_vnd = raw_ept_diff * (1.0 + tgt_vat / 100.0)
            formula_steps.append(
                f"EPT retail delta = ({tgt_ept:.2f} - {ref_ept:.2f}) * (1 + {tgt_vat}/100) = {ept_delta_vnd:+.2f} VND"
            )

        # Step 2: Pure VAT rate delta on existing pre-VAT price
        vat_delta_vnd = pre_vat_ref * ((tgt_vat - ref_vat) / 100.0)

        formula_steps.insert(
            0,
            f"P_pre_vat_ref = {baseline_price_vnd:.2f} / (1 + {ref_vat}/100) = {pre_vat_ref:.2f} VND",
        )
        formula_steps.append(
            f"VAT rate delta = {pre_vat_ref:.2f} * ({tgt_vat} - {ref_vat})/100 = {vat_delta_vnd:+.2f} VND"
        )

        # Step 3: SCT delta (only computable if caller supplies verified CIF+ImportDuty base)
        sct_delta_vnd: float | None = 0.0
        if sct_changed:
            assert ref_sct is not None and tgt_sct is not None
            if cif_plus_import_duty_vnd is not None and cif_plus_import_duty_vnd > 0:
                sct_pre_vat = cif_plus_import_duty_vnd * ((tgt_sct - ref_sct) / 100.0)
                sct_delta_vnd = sct_pre_vat * (1.0 + tgt_vat / 100.0)
                formula_steps.append(
                    f"SCT retail delta = {cif_plus_import_duty_vnd:.2f} * ({tgt_sct} - {ref_sct})/100 "
                    f"* (1 + {tgt_vat}/100) = {sct_delta_vnd:+.2f} VND"
                )
            else:
                sct_delta_vnd = None
                status = "partial_verified_missing_base"
                missing_inputs.append(
                    f"SCT changed ({ref_sct}% -> {tgt_sct}%) but CIF+ImportDuty tax base is unobserved; "
                    "SCT VND impact is NOT fabricated."
                )
                unverified_components.append("SCT_base_CIF_plus_import_duty")

        verified_delta = ept_delta_vnd + vat_delta_vnd + (sct_delta_vnd or 0.0)
        adjusted = max(0.0, baseline_price_vnd + verified_delta)

        trace = TaxCalculationTrace(
            engine_version=self.engine_version,
            method="method_b_incremental_policy_adjustment",
            reference_documents=ref_docs,
            target_documents=tgt_docs,
            formula_steps=formula_steps,
            applied_assumptions=assumptions,
            missing_inputs=missing_inputs,
            unverified_components=unverified_components,
        )
        return PolicyDeltaResult(
            fuel_type=fuel_type,
            reference_date=ref_date,
            target_date=tgt_date,
            as_of_date=a_date,
            baseline_price_vnd=round(baseline_price_vnd, 2),
            policy_changed=True,
            verified_delta_vnd=round(verified_delta, 2),
            ept_delta_vnd=round(ept_delta_vnd, 2),
            vat_delta_vnd=round(vat_delta_vnd, 2),
            sct_delta_vnd=round(sct_delta_vnd, 2) if sct_delta_vnd is not None else None,
            import_duty_delta_vnd=None,
            adjusted_forecast_vnd=round(adjusted, 2),
            adjustment_status=status,
            reference_snapshot=ref_snap,
            target_snapshot=tgt_snap,
            trace=trace,
        )

    def simulate_scenario(
        self,
        *,
        scenario_name: str,
        fuel_type: str,
        target_date: date | datetime | str,
        baseline_forecast_vnd: float,
        as_of_date: date | datetime | str | None = None,
        hypothetical_vat_rate: float | None = None,
        hypothetical_ept_amount: float | None = None,
        hypothetical_sct_rate: float | None = None,
        hypothetical_import_duty_rate: float | None = None,
        cif_vnd: float | None = None,
        cif_plus_import_duty_vnd: float | None = None,
    ) -> TaxScenarioResult:
        """Simulate a hypothetical tax what-if scenario relative to the active policy on target_date.

        Always returns ``is_hypothetical_scenario=True`` and never alters baseline or actual datasets.
        """
        if baseline_forecast_vnd <= 0:
            raise ValueError("baseline_forecast_vnd must be strictly positive.")

        t_date = _to_date(target_date)
        a_date = _to_date(as_of_date) if as_of_date is not None else t_date
        base_snap = self.resolve_snapshot(fuel_type, t_date, as_of_date=a_date)

        base_vat = base_snap.vat.effective_cash_rate()
        base_ept = base_snap.ept.effective_cash_amount()
        base_sct = base_snap.sct.effective_cash_rate()

        if base_vat is None or base_ept is None:
            raise ValueError(f"Cannot simulate scenario without verified baseline VAT/EPT on {t_date}.")

        tgt_vat = base_vat if hypothetical_vat_rate is None else float(hypothetical_vat_rate)
        tgt_ept = base_ept if hypothetical_ept_amount is None else float(hypothetical_ept_amount)
        tgt_sct = base_sct if hypothetical_sct_rate is None else float(hypothetical_sct_rate)

        pre_vat_base = baseline_forecast_vnd / (1.0 + base_vat / 100.0)
        ept_delta = (tgt_ept - base_ept) * (1.0 + tgt_vat / 100.0)
        vat_delta = pre_vat_base * ((tgt_vat - base_vat) / 100.0)
        total_delta = ept_delta + vat_delta

        formula_steps = [
            f"Baseline forecast = {baseline_forecast_vnd:.2f} VND (VAT={base_vat}%, EPT={base_ept} VND, SCT={base_sct}%)",
            f"Hypothetical EPT delta = ({tgt_ept:.2f} - {base_ept:.2f}) * (1 + {tgt_vat}/100) = {ept_delta:+.2f} VND",
            f"Hypothetical VAT delta = {pre_vat_base:.2f} * ({tgt_vat} - {base_vat})/100 = {vat_delta:+.2f} VND",
        ]
        assumptions = [
            "Hypothetical what-if scenario only — NOT an official price or base forecast.",
            "Assumes 100% pass-through of incremental statutory tax delta into retail price.",
        ]
        missing_inputs: list[str] = []
        unverified_components: list[str] = []
        verification_status = "conditional_verified_base"

        if hypothetical_sct_rate is not None and base_sct is not None and abs(tgt_sct - base_sct) > 1e-9:
            if cif_plus_import_duty_vnd is not None and cif_plus_import_duty_vnd > 0:
                sct_delta = cif_plus_import_duty_vnd * ((tgt_sct - base_sct) / 100.0) * (1.0 + tgt_vat / 100.0)
                total_delta += sct_delta
                formula_steps.append(f"Hypothetical SCT delta = {sct_delta:+.2f} VND (supplied base={cif_plus_import_duty_vnd:.2f})")
            else:
                missing_inputs.append("cif_plus_import_duty_vnd required to quantify hypothetical SCT change.")
                unverified_components.append("SCT_base_CIF_plus_import_duty")
                verification_status = "conditional_partial_missing_base"

        if hypothetical_import_duty_rate is not None:
            if cif_vnd is not None and cif_vnd > 0:
                base_imp = base_snap.import_duty_weighted.effective_cash_rate()
                if (
                    base_imp is None
                    and base_snap.import_duty_mfn.verification_status == "verified"
                    and base_snap.import_duty_mfn.effective_cash_rate() == 0.0
                ):
                    base_imp = 0.0
                if base_imp is not None:
                    effective_tgt_sct = tgt_sct if tgt_sct is not None else 0.0
                    imp_delta = (
                        cif_vnd
                        * ((hypothetical_import_duty_rate - base_imp) / 100.0)
                        * (1.0 + effective_tgt_sct / 100.0)
                        * (1.0 + tgt_vat / 100.0)
                    )
                    total_delta += imp_delta
                    formula_steps.append(
                        f"Hypothetical Import Duty delta = {cif_vnd:.2f} * ({hypothetical_import_duty_rate} - {base_imp})/100 "
                        f"* (1 + {effective_tgt_sct}/100) * (1 + {tgt_vat}/100) = {imp_delta:+.2f} VND"
                    )
                else:
                    missing_inputs.append("Baseline weighted_average_actual import duty is unverified; cannot compute import duty delta.")
                    unverified_components.append("IMPORT_DUTY:weighted_average_actual")
                    verification_status = "conditional_partial_missing_base"
            else:
                missing_inputs.append("cif_vnd required to quantify hypothetical Import Duty change.")
                unverified_components.append("IMPORT_DUTY_base_CIF")
                verification_status = "conditional_partial_missing_base"

        adjusted = max(0.0, baseline_forecast_vnd + total_delta)
        ref_docs = sorted(
            {c.document_number for c in (base_snap.vat, base_snap.ept, base_snap.sct) if c.document_number}
        )
        trace = TaxCalculationTrace(
            engine_version=self.engine_version,
            method="conditional_what_if_scenario",
            reference_documents=ref_docs,
            target_documents=ref_docs,
            formula_steps=formula_steps,
            applied_assumptions=assumptions,
            missing_inputs=missing_inputs,
            unverified_components=unverified_components,
        )
        return TaxScenarioResult(
            scenario_name=scenario_name,
            is_hypothetical_scenario=True,
            fuel_type=fuel_type,
            target_date=t_date,
            baseline_forecast_vnd=round(baseline_forecast_vnd, 2),
            estimated_incremental_impact_vnd=round(total_delta, 2),
            adjusted_forecast_vnd=round(adjusted, 2),
            hypothetical_policy={
                "vat_rate": tgt_vat,
                "ept_amount": tgt_ept,
                "sct_rate": tgt_sct,
                "import_duty_rate": hypothetical_import_duty_rate,
            },
            applied_assumptions=assumptions,
            missing_inputs=missing_inputs,
            verification_status=verification_status,
            trace=trace,
        )
