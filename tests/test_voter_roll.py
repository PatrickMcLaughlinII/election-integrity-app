import pytest

from eia.audit import run_all_audits
from eia.modules import voter_roll
from eia.utils import ValidationError
from conftest import flag_codes

HEADER = "voter_id,first_name,last_name,dob,address\n"


def test_sample_flags(sample_conn):
    codes = flag_codes(sample_conn, "voter_roll")
    assert {"DUPLICATE_VOTER_ID", "DUPLICATE_REGISTRATION", "IMPLAUSIBLE_AGE", "MISSING_FIELD", "SHARED_ADDRESS",
            "CHECKIN_NOT_ON_ROLL", "DUPLICATE_CHECKIN", "CHECKIN_INACTIVE_VOTER"} <= codes


def test_flag_text_never_contains_names_or_birthdates(sample_conn):
    text = " ".join(r["title"] + r["detail"] for r in sample_conn.execute("SELECT * FROM flags WHERE module='voter_roll'"))
    assert "Sample Voter" not in text and "1890-01-01" not in text


def test_duplicate_name_dob_different_ids(conn, cfg):
    voter_roll.import_voter_roll(conn, HEADER + "1,Ann,Lee,1990-01-01,1 Main St\n2,ANN,lee,01/01/1990,2 Oak St\n")
    run_all_audits(conn, cfg)
    assert "DUPLICATE_REGISTRATION" in flag_codes(conn, "voter_roll")


def test_address_threshold_is_configurable(conn, cfg):
    rows = "".join(f"{i},A{i},B{i},1980-01-01,5 Big House Road\n" for i in range(7))
    voter_roll.import_voter_roll(conn, HEADER + rows)
    run_all_audits(conn, cfg)
    assert "SHARED_ADDRESS" in flag_codes(conn, "voter_roll")  # 7 > default 6


def test_age_rules(conn, cfg):
    voter_roll.import_voter_roll(conn, HEADER + "1,A,B,2020-01-01,x\n2,C,D,1800-01-01,y\n3,E,F,not-a-date,z\n")
    run_all_audits(conn, cfg)
    titles = [r["title"] for r in conn.execute("SELECT title FROM flags WHERE module='voter_roll'")]
    assert any("under voting age" in t for t in titles) and any("over 110" in t for t in titles)
    assert "UNREADABLE_DOB" in flag_codes(conn, "voter_roll")


def test_bad_files_are_rejected_with_plain_messages(conn):
    with pytest.raises(ValidationError, match="missing required column"):
        voter_roll.import_voter_roll(conn, "name,age\nx,1\n")
    with pytest.raises(ValidationError, match="no data rows"):
        voter_roll.import_voter_roll(conn, HEADER)
    with pytest.raises(ValidationError, match="UTF-8"):
        voter_roll.import_voter_roll(conn, b"\xff\xfe\x00bad")
