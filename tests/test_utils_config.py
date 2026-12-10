import pytest

from eia.config import Settings
from eia.utils import (ValidationError, age_on, normalize_address, normalize_name, parse_date, parse_dt, read_csv)
from datetime import date


def test_normalizers():
    assert normalize_name("  Mary-Ann  O'Neil ") == "mary ann o neil"
    assert normalize_address("12 Main Street, Apt. 4") == normalize_address("12 main st apt 4")


def test_parsers():
    assert parse_dt("2026-11-03 20:15").hour == 20
    assert parse_dt("2026-11-03T20:15:00+02:00") is None   # offsets are refused on purpose
    assert parse_dt("garbage") is None
    assert parse_date("11/03/2026") == date(2026, 11, 3)
    assert age_on(date(2000, 11, 4), date(2026, 11, 3)) == 25


def test_read_csv_handles_bom_case_and_blank_cells():
    rows = read_csv("\ufeffID, Name \n1,\n", ["id", "name"])
    assert rows[0]["id"] == "1" and rows[0]["name"] == ""


def test_settings_validation():
    assert Settings.from_dict({"max_voters_per_address": 3}).max_voters_per_address == 3
    with pytest.raises(ValidationError):
        Settings.from_dict({"typo_setting": 1})
    with pytest.raises(ValidationError):
        Settings.from_dict({"max_voters_per_address": -1})
    with pytest.raises(ValidationError):
        Settings.from_dict({"monitoring_enabled": "yes"})
    assert Settings.from_dict({"monitoring_enabled": False}).monitoring_enabled is False
