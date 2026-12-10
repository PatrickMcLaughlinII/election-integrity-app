import pytest
import sqlite3

from eia.modules import custody
from eia.utils import ValidationError
from conftest import flag_codes


def _add(conn, **kw):
    base = dict(container_id="C-X", from_party="A", to_party="B", event_time="2026-11-03 20:00", location="Loc",
                seal_number="S1", received_seal_number="S1", releaser_signature="A", receiver_signature="B",
                witness_names="W")
    base.update(kw)
    return custody.add_event(conn, **base)


def test_sample_flags_cover_every_custody_check(sample_conn):
    codes = flag_codes(sample_conn, "custody")
    assert {"CUSTODY_GAP", "SEAL_MISMATCH", "TIME_ORDER_VIOLATION", "UNSIGNED_TRANSFER",
            "CUSTODY_TIME_GAP", "NO_CUSTODY_RECORD"} <= codes
    assert "CHAIN_TAMPERED" not in codes


def test_hash_chain_links_each_entry_to_previous(conn):
    _add(conn)
    _add(conn, from_party="B", to_party="C", event_time="2026-11-03 21:00")
    rows = conn.execute("SELECT * FROM custody_events ORDER BY seq").fetchall()
    assert rows[0]["prev_hash"] == "0" * 64
    assert rows[1]["prev_hash"] == rows[0]["entry_hash"]
    assert custody.verify_chain(conn) == []


def test_log_is_append_only(conn):
    _add(conn)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE custody_events SET to_party = 'Eve'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM custody_events")


def test_tampering_is_detected_even_if_triggers_are_bypassed(conn, cfg):
    _add(conn)
    _add(conn, from_party="B", to_party="C", event_time="2026-11-03 21:00")
    conn.execute("DROP TRIGGER custody_no_update")  # an attacker with file access could do this
    conn.execute("UPDATE custody_events SET to_party = 'Mallory' WHERE seq = 1")
    problems = custody.verify_chain(conn)
    assert problems and "edited" in problems[0]
    assert "CHAIN_TAMPERED" in {f.code for f in custody.audit(conn, cfg)}


def test_deleted_entry_is_detected(conn):
    for i in range(3):
        _add(conn, event_time=f"2026-11-03 2{i}:00", from_party=f"P{i}", to_party=f"P{i + 1}")
    conn.execute("DROP TRIGGER custody_no_delete")
    conn.execute("DELETE FROM custody_events WHERE seq = 2")
    assert any("missing" in p.lower() or "broken" in p.lower() for p in custody.verify_chain(conn))


def test_unsigned_and_seal_and_order_rules(conn, cfg):
    _add(conn, receiver_signature="")
    _add(conn, from_party="B", to_party="C", event_time="2026-11-03 19:00", seal_number="S2", received_seal_number="S9")
    codes = {f.code for f in custody.audit(conn, cfg)}
    assert {"UNSIGNED_TRANSFER", "TIME_ORDER_VIOLATION", "SEAL_MISMATCH", "SEAL_CHANGED"} <= codes


def test_validation(conn):
    with pytest.raises(ValidationError):
        _add(conn, container_id="  ")
    with pytest.raises(ValidationError):
        _add(conn, event_time="yesterday")
    with pytest.raises(ValidationError):
        _add(conn, container_count="abc")
    assert conn.execute("SELECT COUNT(*) FROM custody_events").fetchone()[0] == 0
