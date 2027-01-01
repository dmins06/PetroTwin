"""Comprehensive unit and integration tests for PetroTwin V2 Historical Tax Data."""

from __future__ import annotations

import copy
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from petrotwin.taxes import (
    TaxPolicyRepository,
    TaxValidationError,
    get_tax_policy,
    run_tax_pipeline,
    validate_policies,
)
from petrotwin.taxes.collector import parse_vanban_html
from petrotwin.taxes.normalizer import merge_incremental_policies
from petrotwin.taxes.pipeline import load_taxes_to_tidb

REPO_ROOT = Path(__file__).resolve().parents[2]
RAW_TAX_DIR = REPO_ROOT / "data" / "raw" / "taxes"


def _sample_policy(**overrides) -> dict[str, str]:
    base = {
        "policy_id": "VAT_gasoline_e10_ron95_iii_test",
        "fuel_type": "gasoline_e10_ron95_iii",
        "tax_type": "VAT",
        "tax_rate": "8",
        "tax_amount": "",
        "tax_unit": "%",
        "tax_status": "taxable_positive",
        "hs_code": "2710.12.25",
        "import_tax_regime": "N/A",
        "country_of_origin": "ALL",
        "issued_date": "2025-06-17",
        "published_date": "2025-06-30",
        "effective_from": "2025-07-01",
        "effective_to": "2026-12-31",
        "document_number": "204/2025/QH15",
        "source_url": "https://vanban.chinhphu.vn/?docid=214209&pageid=27160",
        "source_section": "Điều 1",
        "retrieved_at": "2026-12-27T15:35:00Z",
        "verification_status": "verified",
        "notes": "test",
    }
    base.update(overrides)
    return base


# 1-5 & 11-12: Validator & Tax Semantics
def test_validator_rejects_duplicate_policy_id() -> None:
    p = _sample_policy()
    with pytest.raises(TaxValidationError, match="duplicate policy_id"):
        validate_policies([p, copy.deepcopy(p)])


def test_validator_rejects_missing_required_fields() -> None:
    with pytest.raises(TaxValidationError, match="required date field 'effective_from'"):
        validate_policies([_sample_policy(effective_from="")])


@pytest.mark.parametrize("bad_rate,err_match", [
    ("-5", "taxable_positive must have tax_rate > 0"),
    ("0", "taxable_positive must have tax_rate > 0"),
    ("150", "outside"),
    ("0.08", "decimal fraction"),
])
def test_validator_rejects_invalid_tax_rates(bad_rate: str, err_match: str) -> None:
    with pytest.raises(TaxValidationError, match=err_match):
        validate_policies([_sample_policy(tax_rate=bad_rate)])


def test_validator_enforces_tax_semantics_separation() -> None:
    # no_declaration_payment_required and not_taxable must leave tax_rate blank (not conflated with 0)
    with pytest.raises(TaxValidationError, match="must leave tax_rate blank"):
        validate_policies([_sample_policy(tax_status="no_declaration_payment_required", tax_rate="0")])
    with pytest.raises(TaxValidationError, match="must leave tax_rate blank"):
        validate_policies([_sample_policy(tax_status="not_taxable", tax_rate="0")])
    # zero_rated must be exactly 0
    with pytest.raises(TaxValidationError, match="zero_rated must have tax_rate=0"):
        validate_policies([_sample_policy(tax_status="zero_rated", tax_rate="5")])


def test_validator_rejects_incorrect_tax_units_and_mixed_columns() -> None:
    with pytest.raises(TaxValidationError, match="invalid tax_unit"):
        validate_policies([_sample_policy(tax_type="VAT", tax_unit="VND/liter")])
    with pytest.raises(TaxValidationError, match="must not populate tax_amount"):
        validate_policies([_sample_policy(tax_type="VAT", tax_unit="%", tax_rate="8", tax_amount="1000")])
    with pytest.raises(TaxValidationError, match="must not populate tax_rate"):
        validate_policies([_sample_policy(tax_type="EPT", tax_unit="VND/liter", tax_rate="8", tax_amount="2000")])


def test_validator_rejects_ambiguous_overlapping_periods() -> None:
    # Same issued_date overlapping periods are ambiguous conflicts -> rejected
    p1 = _sample_policy(policy_id="P1", issued_date="2025-06-17", effective_from="2025-01-01", effective_to="2025-12-31")
    p2 = _sample_policy(policy_id="P2", issued_date="2025-06-17", effective_from="2025-07-01", effective_to="2026-06-30")
    with pytest.raises(TaxValidationError, match="conflicting overlapping policy periods"):
        validate_policies([p1, p2])


def test_validator_rejects_unknown_fuel_and_missing_source_traceability() -> None:
    with pytest.raises(TaxValidationError, match="invalid fuel_type"):
        validate_policies([_sample_policy(fuel_type="jet_a1_unknown")])
    with pytest.raises(TaxValidationError, match="missing from sources.csv"):
        validate_policies([_sample_policy(document_number="999/2099/FAKE")], known_source_docs={"204/2025/QH15"})


# 6-8: All 12 Mandatory Transition Dates (2026-03-26 through 2027-04-01)
def test_qd482_boundary_and_kerosene_fuel_oil_exclusion() -> None:
    """Decision 482/QD-TTg: effective 24:00 2026-03-26 (= 2026-03-27) to 2026-04-15,
    applies ONLY to gasoline and diesel — NEVER kerosene or fuel oil."""
    as_of = "2026-12-27"

    # 2026-03-26 (before 24:00): old policies still active for ALL fuels
    assert get_tax_policy("gasoline_e10_ron95_iii", "VAT", "2026-03-26", as_of).tax_rate == 8.0
    assert get_tax_policy("gasoline_e10_ron95_iii", "EPT", "2026-03-26", as_of).tax_amount == 2000.0
    assert get_tax_policy("gasoline_e10_ron95_iii", "SCT", "2026-03-26", as_of).tax_rate == 7.0
    assert get_tax_policy("diesel_005s_ii", "EPT", "2026-03-26", as_of).tax_amount == 1000.0

    # 2026-03-27 and 2026-04-15: 482/QD-TTg active for gasoline & diesel ONLY
    for d in ("2026-03-27", "2026-04-15"):
        g_vat = get_tax_policy("gasoline_e10_ron95_iii", "VAT", d, as_of)
        g_ept = get_tax_policy("gasoline_e10_ron95_iii", "EPT", d, as_of)
        g_sct = get_tax_policy("gasoline_e10_ron95_iii", "SCT", d, as_of)
        d_vat = get_tax_policy("diesel_005s_ii", "VAT", d, as_of)
        d_ept = get_tax_policy("diesel_005s_ii", "EPT", d, as_of)
        assert (g_vat.document_number, g_vat.tax_status, g_vat.tax_rate) == ("482/QĐ-TTg", "no_declaration_payment_required", None)
        assert (g_ept.document_number, g_ept.tax_status, g_ept.tax_amount) == ("482/QĐ-TTg", "zero_rated", 0.0)
        assert (g_sct.document_number, g_sct.tax_status, g_sct.tax_rate) == ("482/QĐ-TTg", "zero_rated", 0.0)
        assert (d_vat.document_number, d_vat.tax_status) == ("482/QĐ-TTg", "no_declaration_payment_required")
        assert (d_ept.document_number, d_ept.tax_amount) == ("482/QĐ-TTg", 0.0)

        # Kerosene & Fuel Oil MUST NOT be affected by 482/QD-TTg!
        ko_vat = get_tax_policy("kerosene_ko", "VAT", d, as_of)
        ko_ept = get_tax_policy("kerosene_ko", "EPT", d, as_of)
        fo_vat = get_tax_policy("fuel_oil_35s", "VAT", d, as_of)
        fo_ept = get_tax_policy("fuel_oil_35s", "EPT", d, as_of)
        assert (ko_vat.document_number, ko_vat.tax_rate) == ("204/2025/QH15", 8.0)
        assert (ko_ept.document_number, ko_ept.tax_amount) == ("109/2025/UBTVQH15", 600.0)
        assert (fo_vat.document_number, fo_vat.tax_rate) == ("204/2025/QH15", 8.0)
        assert (fo_ept.document_number, fo_ept.tax_amount) == ("109/2025/UBTVQH15", 1000.0)

    # 2026-04-16: 19/2026/QH16 expands relief to ALL fuels including kerosene & fuel oil
    ko_19_vat = get_tax_policy("kerosene_ko", "VAT", "2026-04-16", as_of)
    ko_19_ept = get_tax_policy("kerosene_ko", "EPT", "2026-04-16", as_of)
    fo_19_ept = get_tax_policy("fuel_oil_35s", "EPT", "2026-04-16", as_of)
    assert (ko_19_vat.document_number, ko_19_vat.tax_status) == ("19/2026/QH16", "no_declaration_payment_required")
    assert (ko_19_ept.document_number, ko_19_ept.tax_amount) == ("19/2026/QH16", 0.0)
    assert (fo_19_ept.document_number, fo_19_ept.tax_amount) == ("19/2026/QH16", 0.0)


def test_2026_to_2027_sct_restoration_and_expiry_transitions() -> None:
    """Validate 2026-06-30, 2026-07-01, 2026-10-31, 2026-11-01, 2026-12-31, 2027-01-01, 2027-03-31, 2027-04-01."""
    as_of = "2026-12-27"

    # 2026-06-30 -> 2026-07-01: SCT restores from 0% (19/2026/QH16) back to 66/2025/QH15 (10% / 8% / 7%)
    assert get_tax_policy("gasoline_e10_ron95_iii", "SCT", "2026-06-30", as_of).tax_rate == 0.0
    assert get_tax_policy("gasoline_e10_ron95_iii", "SCT", "2026-07-01", as_of).tax_rate == 7.0
    assert get_tax_policy("gasoline_e5_ron92_ii", "SCT", "2026-07-01", as_of).tax_rate == 8.0
    assert get_tax_policy("gasoline_ron95_iii", "SCT", "2026-07-01", as_of).tax_rate == 10.0

    # 2026-10-31 -> 2026-11-01: 45/2026/NQ-CP sets gasoline SCT to 0%
    assert get_tax_policy("gasoline_e10_ron95_iii", "SCT", "2026-10-31", as_of).tax_rate == 7.0
    sct_nov = get_tax_policy("gasoline_e10_ron95_iii", "SCT", "2026-11-01", as_of)
    assert (sct_nov.document_number, sct_nov.tax_rate, sct_nov.tax_status) == ("45/2026/NQ-CP", 0.0, "zero_rated")

    # 2026-12-31 -> 2027-01-01: 43/2026/NQ-CP expires; base laws restore VAT=10%, EPT=4000/2000, MFN=10%/7%,
    # while SCT stays 0% under 45/2026/NQ-CP through 2027-03-31
    assert get_tax_policy("gasoline_e10_ron95_iii", "VAT", "2026-12-31", as_of).tax_status == "no_declaration_payment_required"
    vat_2027 = get_tax_policy("gasoline_e10_ron95_iii", "VAT", "2027-01-01", as_of)
    ept_2027 = get_tax_policy("gasoline_e10_ron95_iii", "EPT", "2027-01-01", as_of)
    mfn_2027 = get_tax_policy("gasoline_e10_ron95_iii", "IMPORT_DUTY", "2027-01-01", as_of, import_tax_regime="MFN")
    sct_2027_jan = get_tax_policy("gasoline_e10_ron95_iii", "SCT", "2027-01-01", as_of)
    assert (vat_2027.document_number, vat_2027.tax_rate) == ("48/2024/QH15", 10.0)
    assert (ept_2027.document_number, ept_2027.tax_amount) == ("579/2018/UBTVQH14", 4000.0)
    assert (mfn_2027.document_number, mfn_2027.tax_rate) == ("26/2023/NĐ-CP", 10.0)
    assert (sct_2027_jan.document_number, sct_2027_jan.tax_rate) == ("45/2026/NQ-CP", 0.0)

    # 2027-03-31 -> 2027-04-01: 45/2026/NQ-CP expires; SCT restores to 66/2025/QH15
    assert get_tax_policy("gasoline_e10_ron95_iii", "SCT", "2027-03-31", as_of).tax_rate == 0.0
    sct_apr = get_tax_policy("gasoline_e10_ron95_iii", "SCT", "2027-04-01", as_of)
    assert (sct_apr.document_number, sct_apr.tax_rate) == ("66/2025/QH15", 7.0)

    # Once 54/2026/NQ-CP is issued/published on 2026-12-31: EPT stays 0 VND/L and MFN stays 0%
    # through 2027-03-31 for all fuel types, then restore to base laws on 2027-04-01
    as_of_dec31 = "2026-12-31"
    for fuel in ("gasoline_e10_ron95_iii", "gasoline_ron95_iii", "diesel_005s_ii", "kerosene_ko", "fuel_oil_35s"):
        for d in ("2027-01-01", "2027-03-31"):
            ept_q1 = get_tax_policy(fuel, "EPT", d, as_of_dec31)
            mfn_q1 = get_tax_policy(fuel, "IMPORT_DUTY", d, as_of_dec31, import_tax_regime="MFN")
            assert (ept_q1.document_number, ept_q1.tax_status, ept_q1.tax_amount) == ("54/2026/NQ-CP", "zero_rated", 0.0)
            assert (mfn_q1.document_number, mfn_q1.tax_status, mfn_q1.tax_rate) == ("54/2026/NQ-CP", "zero_rated", 0.0)
    ept_apr_gas = get_tax_policy("gasoline_e10_ron95_iii", "EPT", "2027-04-01", as_of_dec31)
    ept_apr_diesel = get_tax_policy("diesel_005s_ii", "EPT", "2027-04-01", as_of_dec31)
    mfn_apr_gas = get_tax_policy("gasoline_e10_ron95_iii", "IMPORT_DUTY", "2027-04-01", as_of_dec31, import_tax_regime="MFN")
    mfn_apr_diesel = get_tax_policy("diesel_005s_ii", "IMPORT_DUTY", "2027-04-01", as_of_dec31, import_tax_regime="MFN")
    assert (ept_apr_gas.document_number, ept_apr_gas.tax_amount) == ("579/2018/UBTVQH14", 4000.0)
    assert (ept_apr_diesel.document_number, ept_apr_diesel.tax_amount) == ("579/2018/UBTVQH14", 2000.0)
    assert (mfn_apr_gas.document_number, mfn_apr_gas.tax_rate) == ("26/2023/NĐ-CP", 10.0)
    assert (mfn_apr_diesel.document_number, mfn_apr_diesel.tax_rate) == ("26/2023/NĐ-CP", 7.0)


def test_point_in_time_backtest_anti_leakage_on_superseding_decree() -> None:
    """Backtesting on 2026-03-20 for target_date=2026-04-01 must see 204/2025/QH15 (8% VAT),
    NOT 482/QD-TTg (which was only issued on 2026-03-26 and published 2026-03-27)."""
    past_view = get_tax_policy("gasoline_e10_ron95_iii", "VAT", "2026-04-01", as_of_date="2026-03-20")
    assert (past_view.found, past_view.document_number, past_view.tax_rate) == (True, "204/2025/QH15", 8.0)

    # Once published on 2026-03-27, the same target_date resolves to 482/QD-TTg
    post_pub_view = get_tax_policy("gasoline_e10_ron95_iii", "VAT", "2026-04-01", as_of_date="2026-03-27")
    assert (post_pub_view.found, post_pub_view.document_number, post_pub_view.tax_status) == (
        True, "482/QĐ-TTg", "no_declaration_payment_required"
    )


def test_expired_standalone_policy_not_silently_extended() -> None:
    """A policy without a permanent base statute must NOT be silently extended past effective_to."""
    repo = TaxPolicyRepository([_sample_policy(effective_from="2025-07-01", effective_to="2026-12-31")])
    strict = repo.get_tax_policy("gasoline_e10_ron95_iii", "VAT", "2027-01-15", as_of_date="2026-12-27")
    assert strict.found is False
    assert strict.tax_status == "unverified"

    assumed = repo.get_tax_policy(
        "gasoline_e10_ron95_iii", "VAT", "2027-01-15", as_of_date="2026-12-27",
        allow_carry_forward_assumption=True,
    )
    assert assumed.found is True
    assert assumed.assumption_applied is True


def test_incremental_merge_never_downgrades_verified() -> None:
    verified = _sample_policy(policy_id="P_VER", verification_status="verified", tax_rate="8")
    downgrade = _sample_policy(
        policy_id="P_VER", verification_status="unverified",
        tax_rate="", tax_status="unverified", issued_date="",
    )
    merged = merge_incremental_policies([verified], [downgrade])
    assert len(merged) == 1
    assert (merged[0]["verification_status"], merged[0]["tax_rate"]) == ("verified", "8")


def test_vanban_html_parser_extracts_metadata_and_pdf() -> None:
    html = """
    <html><body>
      <div>Số ký hiệu: 482/QĐ-TTg</div>
      <div>Ngày ban hành: 26-03-2026</div>
      <div>Ngày có hiệu lực: 27-03-2026</div>
      <div>Trích yếu: Quyết định áp dụng mức thuế xăng dầu Tài liệu đính kèm</div>
      <a href="/cpp/files/482-ttg.signed.pdf">482.pdf</a>
    </body></html>
    """
    parsed = parse_vanban_html(html, "https://vanban.chinhphu.vn/?docid=217316&pageid=27160")
    assert parsed["document_number"] == "482/QĐ-TTg"
    assert parsed["issued_date"] == "2026-03-26"
    assert parsed["attachment_urls"] == ["https://vanban.chinhphu.vn/cpp/files/482-ttg.signed.pdf"]


def test_full_tax_etl_pipeline_and_tidb_migration_contract(tmp_path: Path, monkeypatch) -> None:
    report = run_tax_pipeline(
        raw_tax_dir=RAW_TAX_DIR,
        raw_fuel_dir=REPO_ROOT / "data" / "raw",
        processed_tax_dir=tmp_path,
        start_date=date(2026, 3, 26),
        end_date=date(2026, 3, 28),
    )
    assert report["policy_conflicts"] == 0
    assert report["total_documents_collected"] == 30
    assert report["daily_verified_coverage_pct"] == 80.0
    assert report["coverage_by_tax_and_regime"]["IMPORT_DUTY:weighted_average_actual"]["verified_coverage_pct"] == 0.0

    mig_sql = (REPO_ROOT / "database" / "mysql" / "008_tax_policy_tables.sql").read_text(encoding="utf-8")
    for tbl in ("tax_policy_source", "tax_policy_history", "daily_tax_rate", "fuel_cycle_tax_rate"):
        assert f"CREATE TABLE IF NOT EXISTS {tbl}" in mig_sql

    import pymysql
    fake_cur = MagicMock()
    fake_conn = MagicMock()
    fake_conn.cursor.return_value.__enter__.return_value = fake_cur
    monkeypatch.setenv("PETROTWIN_DB_PASSWORD", "test_only_not_real")
    monkeypatch.setenv("PETROTWIN_DB_SSL", "false")
    monkeypatch.setattr(pymysql, "connect", lambda **kwargs: fake_conn)

    counts = load_taxes_to_tidb(tmp_path, RAW_TAX_DIR)
    assert counts["sources"] == 30
    assert counts["policies"] == 336
    assert fake_conn.commit.call_count == 1
    assert fake_conn.rollback.call_count == 0
