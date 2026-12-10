import pytest

from eia.audit import run_all_audits
from eia.modules import observers
from eia.utils import ValidationError
from conftest import flag_codes


def test_sample_flags(sample_conn):
    codes = flag_codes(sample_conn, "observers")
    assert {"ACCESS_DENIED", "VIEWING_RESTRICTED", "DENIAL_UNDOCUMENTED", "NO_OBSERVER_PRESENT",
            "ARRIVAL_WITHOUT_DEPARTURE"} <= codes


def test_denial_during_count_is_critical(sample_conn):
    row = sample_conn.execute("SELECT severity FROM flags WHERE code='ACCESS_DENIED'").fetchone()
    assert row["severity"] == "critical"


def test_unobserved_gap_measured_and_no_gap_when_covered(conn, cfg):
    observers.add_count_session(conn, location="Room", start_time="2026-11-03 20:00", end_time="2026-11-03 22:00")
    observers.add_event(conn, event_time="2026-11-03 20:00", observer_name="O", location="Room", event_type="arrival")
    observers.add_event(conn, event_time="2026-11-03 22:00", observer_name="O", location="Room", event_type="departure")
    run_all_audits(conn, cfg)
    assert "NO_OBSERVER_PRESENT" not in flag_codes(conn, "observers")


def test_count_with_no_observers_flagged(conn, cfg):
    observers.add_count_session(conn, location="Room", start_time="2026-11-03 20:00", end_time="2026-11-03 21:00")
    run_all_audits(conn, cfg)
    assert "NO_OBSERVER_PRESENT" in flag_codes(conn, "observers")


def test_log_is_append_only(sample_conn):
    import sqlite3
    with pytest.raises(sqlite3.DatabaseError):
        sample_conn.execute("DELETE FROM observer_events")


def test_validation(conn):
    with pytest.raises(ValidationError):
        observers.add_event(conn, event_time="2026-11-03 20:00", observer_name="O", location="Room", event_type="exploded")
    with pytest.raises(ValidationError):
        observers.add_count_session(conn, location="Room", start_time="2026-11-03 22:00", end_time="2026-11-03 21:00")
