"""Comprehensive unit and integration tests for PetroTwin V2 Tax Policy Engine,
SARIMAX V2 optimization, and Candidate Model Package (artifacts/models/petrotwin-v2/)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pytest

from petrotwin.tax_engine import TAX_ENGINE_VERSION, TaxPolicyEngine

REPO_ROOT = Path(__file__).resolve().parents[2]
V1_DIR = REPO_ROOT / "artifacts/models/petrotwin-m4-v1"
V2_DIR = REPO_ROOT / "artifacts/models/petrotwin-v2"


@pytest.fixture(scope="module")
def engine() -> TaxPolicyEngine:
    return TaxPolicyEngine.from_csv(REPO_ROOT / "data/processed/taxes/tax_policy_history.csv")


def test_decomposition_feasibility_selects_method_b_honestly() -> None:
    feas = TaxPolicyEngine.assess_decomposition_feasibility()
    assert feas.method_a_feasible is False
    assert feas.recommended_method == "method_b_incremental_policy_adjustment"
    assert any("Platts" in item for item in feas.missing_components)
    assert any("weighted_average_actual" in item for item in feas.missing_components)


def test_anti_double_counting_no_policy_change_returns_exact_zero(engine: TaxPolicyEngine) -> None:
    """When statutory taxes do not change between reference_date and target_date, delta MUST be 0.0."""
    res = engine.compute_policy_delta(
        fuel_type="gasoline_ron95_iii",
        baseline_price_vnd=21500.0,
        reference_date="2026-02-05",
        target_date="2026-02-12",
        as_of_date="2026-02-12",
    )
    assert res.policy_changed is False
    assert res.verified_delta_vnd == 0.0
    assert res.ept_delta_vnd == 0.0
    assert res.vat_delta_vnd == 0.0
    assert res.adjusted_forecast_vnd == 21500.0
    assert res.adjustment_status == "no_change"
    assert res.trace.engine_version == TAX_ENGINE_VERSION


def test_decision_482_entry_diesel_exact_ept_and_vat_delta(engine: TaxPolicyEngine) -> None:
    """Decision 482/QD-TTg on 2026-03-27 drops diesel EPT 1000->0 and VAT 8%->no_declaration_payment_required."""
    res = engine.compute_policy_delta(
        fuel_type="diesel_005s_ii",
        baseline_price_vnd=37890.0,
        reference_date="2026-03-25",
        target_date="2026-03-27",
        as_of_date="2026-03-27",
    )
    assert res.policy_changed is True
    assert res.adjustment_status == "verified_exact"
    assert res.ept_delta_vnd == -1000.0  # EPT 1000 -> 0 at 0% target VAT
    assert res.vat_delta_vnd == round(37890.0 / 1.08 * (-0.08), 2)
    assert res.verified_delta_vnd < -3000.0
    assert res.adjusted_forecast_vnd == round(37890.0 + res.verified_delta_vnd, 2)
    assert res.target_snapshot.vat.tax_status == "no_declaration_payment_required"


def test_decision_482_entry_ron95_flags_unobserved_sct_base_without_fabrication(engine: TaxPolicyEngine) -> None:
    """For RON95 on 2026-03-27, SCT drops 10%->0% but CIF+ImportDuty base is unobserved, so SCT delta is None."""
    res = engine.compute_policy_delta(
        fuel_type="gasoline_ron95_iii",
        baseline_price_vnd=29950.0,
        reference_date="2026-03-25",
        target_date="2026-03-27",
        as_of_date="2026-03-27",
    )
    assert res.policy_changed is True
    assert res.adjustment_status == "partial_verified_missing_base"
    assert res.sct_delta_vnd is None
    assert "SCT_base_CIF_plus_import_duty" in res.trace.unverified_components
    assert "IMPORT_DUTY:weighted_average_actual" in res.trace.unverified_components
    assert res.ept_delta_vnd == -2000.0
    assert res.verified_delta_vnd < -4000.0


def test_decision_482_does_not_affect_kerosene(engine: TaxPolicyEngine) -> None:
    """Decision 482/QD-TTg does NOT apply to kerosene_ko."""
    res = engine.compute_policy_delta(
        fuel_type="kerosene_ko",
        baseline_price_vnd=22000.0,
        reference_date="2026-03-25",
        target_date="2026-03-27",
        as_of_date="2026-03-27",
    )
    assert res.policy_changed is False
    assert res.verified_delta_vnd == 0.0
    assert res.adjustment_status == "no_change"


def test_decision_482_extension_and_statutory_restoration(engine: TaxPolicyEngine) -> None:
    """On 2026-04-16, 19/2026/QH16 seamlessly extends Decision 482 (delta=0);
    on 2027-01-01 VAT restores to 10% while 54/2026/NQ-CP keeps EPT at 0 through 2027-03-31;
    on 2027-04-01 EPT restores upward to 579/2018/UBTVQH14."""
    ext = engine.compute_policy_delta(
        fuel_type="diesel_005s_ii",
        baseline_price_vnd=32960.0,
        reference_date="2026-04-09",
        target_date="2026-04-16",
        as_of_date="2026-04-16",
    )
    assert ext.policy_changed is False
    assert ext.verified_delta_vnd == 0.0
    assert ext.target_snapshot.vat.document_number == "19/2026/QH16"

    restored_vat = engine.compute_policy_delta(
        fuel_type="diesel_005s_ii",
        baseline_price_vnd=25000.0,
        reference_date="2026-12-31",
        target_date="2027-01-01",
        as_of_date="2027-01-01",
    )
    assert restored_vat.policy_changed is True
    assert restored_vat.ept_delta_vnd == 0.0
    assert restored_vat.target_snapshot.ept.document_number == "54/2026/NQ-CP"
    assert restored_vat.vat_delta_vnd == 2500.0
    assert restored_vat.verified_delta_vnd == 2500.0
    assert restored_vat.adjusted_forecast_vnd == 27500.0

    restored_ept = engine.compute_policy_delta(
        fuel_type="diesel_005s_ii",
        baseline_price_vnd=27500.0,
        reference_date="2027-03-31",
        target_date="2027-04-01",
        as_of_date="2027-04-01",
    )
    assert restored_ept.policy_changed is True
    assert restored_ept.ept_delta_vnd == 2200.0  # EPT 0 -> 2000 VND/L at 10% VAT
    assert restored_ept.vat_delta_vnd == 0.0
    assert restored_ept.adjusted_forecast_vnd == 29700.0


def test_point_in_time_prevents_future_policy_leakage(engine: TaxPolicyEngine) -> None:
    """Before Decision 482 was issued (2026-03-26), as_of_date=2026-03-20 must NOT see Decision 482."""
    snap_early = engine.resolve_snapshot("diesel_005s_ii", target_date="2026-03-27", as_of_date="2026-03-20")
    assert snap_early.ept.effective_cash_amount() == 1000.0
    assert snap_early.vat.effective_cash_rate() == 8.0


def test_what_if_scenario_simulator_is_explicitly_hypothetical(engine: TaxPolicyEngine) -> None:
    scen = engine.simulate_scenario(
        scenario_name="vat_10_ept_restore_4000",
        fuel_type="gasoline_ron95_iii",
        target_date="2026-05-01",
        baseline_forecast_vnd=22000.0,
        hypothetical_vat_rate=10.0,
        hypothetical_ept_amount=4000.0,
    )
    assert scen.is_hypothetical_scenario is True
    assert scen.baseline_forecast_vnd == 22000.0
    assert scen.estimated_incremental_impact_vnd > 2000.0
    assert scen.adjusted_forecast_vnd == round(22000.0 + scen.estimated_incremental_impact_vnd, 2)
    assert scen.verification_status == "conditional_verified_base"


def test_v2_candidate_package_integrity_bog_preservation_and_zero_xgboost() -> None:
    """Verify artifacts/models/petrotwin-v2/ SHA-256, BOG byte-preservation, SARIMAX roundtrip, and zero XGBoost."""
    manifest = json.loads((V2_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["xgboost_present"] is False
    assert manifest["package_status"] == "retrain_candidate"
    assert manifest["approved_for_production_promotion"] is False
    assert manifest["verification"]["roundtrip_verified"] is True

    # Every artifact in manifest must exist, match SHA-256, and never mention xgboost
    for rel_path, meta in manifest["artifacts"].items():
        assert "xgboost" not in rel_path.lower()
        p = V2_DIR / rel_path
        assert p.is_file(), f"Missing artifact: {rel_path}"
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        assert h == meta["sha256"], f"SHA-256 mismatch for {rel_path}"

    # BOG modules must be preserved byte-for-byte from petrotwin-m4-v1
    for bog_file in ("bog_probability.joblib", "bog_scenario.joblib"):
        h_v1 = hashlib.sha256((V1_DIR / bog_file).read_bytes()).hexdigest()
        h_v2 = hashlib.sha256((V2_DIR / "bog" / bog_file).read_bytes()).hexdigest()
        assert h_v1 == h_v2, f"BOG artifact {bog_file} was altered!"

    # All 5 SARIMAX V2 artifacts load and produce positive finite 1-step forecasts
    for prod, pmeta in manifest["models"]["primary"]["products"].items():
        bundle = joblib.load(V2_DIR / pmeta["artifact"])
        assert bundle["model_family"] == "sarimax"
        k = len(bundle["exog_cols"])
        fc = float(bundle["fitted_result"].get_forecast(steps=1, exog=np.zeros((1, k))).predicted_mean[0])
        assert np.isfinite(fc) and fc > 0
