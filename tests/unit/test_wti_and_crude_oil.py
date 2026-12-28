"""Unit and integration tests for PetroTwin V2 WTI collector, crude oil validation, and alignment."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pytest

from petrotwin.collectors import wti
from petrotwin.crude_oil import (
    CrudeOilValidationError,
    build_crude_oil_datasets,
    compare_two_series,
    validate_crude_series,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_wti_parser_preserves_negative_april_2020_and_skips_holiday_markers() -> None:
    sample = "DATE,DCOILWTICO\n2020-04-17,18.31\n2020-04-20,-36.98\n2020-04-21,.\n2020-04-22,13.64\n"
    raw = wti.parse_fred_csv(sample, start_date=date(2020, 4, 1))
    assert len(raw) == 4
    v2 = wti.build_v2_rows(raw, retrieved_at="2026-12-27T15:46:00Z")
    # Holiday marker '.' is skipped (never interpolated); -36.98 is preserved; OHLC/volume remain blank
    assert [r["date"] for r in v2] == ["2020-04-17", "2020-04-20", "2020-04-22"]
    assert v2[1]["close"] == "-36.98"
    assert v2[1]["symbol"] == "USOIL"
    assert v2[1]["open"] == "" and v2[1]["high"] == "" and v2[1]["low"] == "" and v2[1]["volume"] == ""


def test_wti_incremental_write_is_idempotent(tmp_path: Path) -> None:
    csv_path = tmp_path / "wti_crude_prices.csv"
    rows = wti.build_v2_rows(
        [{"date": "2026-12-21", "raw_value": "84.47"}, {"date": "2026-12-22", "raw_value": "86.64"}],
        retrieved_at="2026-12-27T15:46:00Z",
    )
    assert wti.write_rows_idempotently(csv_path, rows) == 2
    assert wti.write_rows_idempotently(csv_path, rows) == 0


def test_validate_crude_series_checks_duplicates_ohlc_and_negative_rules() -> None:
    base = {"date": "2026-01-02", "symbol": "USOIL", "close": "75.0", "currency": "USD"}
    with pytest.raises(CrudeOilValidationError, match="duplicate date"):
        validate_crude_series([base, dict(base)], expected_symbol="USOIL")

    bad_ohlc = {**base, "open": "74.0", "high": "73.0", "low": "72.0"}
    with pytest.raises(CrudeOilValidationError, match="invalid OHLC"):
        validate_crude_series([bad_ohlc], expected_symbol="USOIL")

    neg_row = {**base, "date": "2020-04-20", "close": "-36.98"}
    with pytest.raises(CrudeOilValidationError, match="non-positive price"):
        validate_crude_series([neg_row], expected_symbol="USOIL", allow_negative_spot=False)
    res = validate_crude_series([neg_row], expected_symbol="USOIL", allow_negative_spot=True)
    assert res["negative_observations"] == [{"date": "2020-04-20", "price": -36.98}]


def test_real_wti_and_crude_datasets_integrity_and_no_future_leakage() -> None:
    wti_path = REPO_ROOT / "data" / "raw" / "wti_crude_prices.csv"
    cycle_path = REPO_ROOT / "data" / "processed" / "crude_oil_fuel_cycle.csv"
    archive_path = REPO_ROOT / "data" / "archive" / "legacy_brent" / "brent_crude_prices_legacy_eia_fred.csv"

    assert wti_path.is_file()
    assert cycle_path.is_file()
    assert archive_path.is_file()

    with wti_path.open("r", encoding="utf-8", newline="") as fh:
        wti_rows = list(csv.DictReader(fh))
    val = validate_crude_series(wti_rows, expected_symbol="USOIL", price_col="close", allow_negative_spot=True)
    assert val["observed_rows"] >= 2000
    assert any(obs["date"] == "2020-04-20" and obs["price"] == -36.98 for obs in val["negative_observations"])

    # Verify strict point-in-time alignment (observation date strictly prior to fuel event date)
    with cycle_path.open("r", encoding="utf-8", newline="") as fh:
        cycle_rows = list(csv.DictReader(fh))
    assert len(cycle_rows) == 1490
    for row in cycle_rows:
        eff_date = row["effective_date"]
        for obs_col, age_col in (
            ("brent_observation_date", "brent_age_days"),
            ("wti_observation_date", "wti_age_days"),
            ("fx_observation_date", "fx_age_days"),
        ):
            if row[obs_col]:
                assert row[obs_col] < eff_date, f"Future leakage detected in {obs_col}: {row[obs_col]} >= {eff_date}"
                assert int(row[age_col]) >= 1


def test_migration_009_defines_wti_seed_and_feature_tables() -> None:
    sql = (REPO_ROOT / "database" / "mysql" / "009_wti_and_crude_oil_tables.sql").read_text(encoding="utf-8")
    assert "wti_cushing_usd_bbl" in sql
    assert "CREATE TABLE IF NOT EXISTS crude_oil_daily_feature" in sql
    assert "CREATE TABLE IF NOT EXISTS crude_oil_fuel_cycle_feature" in sql


def test_compare_two_series_metrics() -> None:
    a = {"2026-01-01": 80.0, "2026-01-02": 82.0}
    b = {"2026-01-01": 75.0, "2026-01-02": 77.0}
    stats = compare_two_series(a, b)
    assert stats["common_dates"] == 2
    assert stats["correlation"] == pytest.approx(1.0)
    assert stats["mae"] == pytest.approx(5.0)
    assert stats["rmse"] == pytest.approx(5.0)
