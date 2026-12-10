"""Module 6 - Observer access log.

Records observer arrivals and departures, and every time an observer is denied
access or kept outside viewing distance - with the stated reason, the official
who made the call and a witness. The log is append-only (database triggers).

Count sessions describe when and where ballots were being counted. The audit
flags denials / restrictions (more severely during a count), denials that are
poorly documented, and stretches of a count with no observer present.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime

from ..config import AppConfig
from ..db import transaction
from ..flags import Flag
from ..utils import (ValidationError, fmt_dt, optional_text, parse_dt, read_csv,
                     require_text, required_datetime)

MODULE = "observers"
EVENT_TYPES = {
    "arrival": "Arrival (observer admitted)",
    "departure": "Departure",
    "access_denied": "Access denied (locked out)",
    "restricted_distance": "Kept outside viewing distance",
}


def add_event(conn: sqlite3.Connection, *, event_time: str, observer_name: str, location: str, event_type: str,
              affiliation: str = "", stated_reason: str = "", official_name: str = "",
              witness_name: str = "", notes: str = "") -> int:
    """Append one observer event. Denials with missing reason/official/witness are accepted but get flagged."""
    if event_type not in EVENT_TYPES:
        raise ValidationError("Unknown event type.")
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO observer_events (event_time, observer_name, affiliation, location, event_type,"
            " stated_reason, official_name, witness_name, notes, recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (required_datetime(event_time, "Time"), require_text(observer_name, "Observer name", 200),
             optional_text(affiliation, "Affiliation", 200), require_text(location, "Location", 200), event_type,
             optional_text(stated_reason, "Stated reason", 1000), optional_text(official_name, "Official", 200),
             optional_text(witness_name, "Witness", 200), optional_text(notes, "Notes", 2000), fmt_dt(datetime.now())))
        return int(cur.lastrowid)


def add_count_session(conn: sqlite3.Connection, *, location: str, start_time: str, end_time: str,
                      description: str = "") -> int:
    """Record that ballots were being counted at a location between two times."""
    start, end = required_datetime(start_time, "Count start"), required_datetime(end_time, "Count end")
    if parse_dt(end) <= parse_dt(start):  # type: ignore[operator]
        raise ValidationError("Count end must be after count start.")
    with transaction(conn):
        cur = conn.execute("INSERT INTO count_sessions (location, start_time, end_time, description) VALUES (?,?,?,?)",
                           (require_text(location, "Location", 200), start, end, optional_text(description, "Description", 500)))
        return int(cur.lastrowid)


def import_events_csv(conn: sqlite3.Connection, raw: bytes | str) -> int:
    """Append observer events from CSV (see sample_data/observer_events.csv)."""
    rows = read_csv(raw, ["event_time", "observer_name", "location", "event_type"])
    for r in rows:
        try:
            add_event(conn, event_time=r["event_time"], observer_name=r["observer_name"], location=r["location"],
                      event_type=r["event_type"], affiliation=r.get("affiliation", ""),
                      stated_reason=r.get("stated_reason", ""), official_name=r.get("official_name", ""),
                      witness_name=r.get("witness_name", ""), notes=r.get("notes", ""))
        except ValidationError as exc:
            raise ValidationError(f"Row {r['_row']}: {exc}") from exc
    return len(rows)


def import_sessions_csv(conn: sqlite3.Connection, raw: bytes | str) -> int:
    """Append count sessions from CSV (location, start_time, end_time, description)."""
    rows = read_csv(raw, ["location", "start_time", "end_time"])
    for r in rows:
        try:
            add_count_session(conn, location=r["location"], start_time=r["start_time"], end_time=r["end_time"],
                              description=r.get("description", ""))
        except ValidationError as exc:
            raise ValidationError(f"Row {r['_row']}: {exc}") from exc
    return len(rows)


def _merge(intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    """Merge overlapping intervals."""
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def audit(conn: sqlite3.Connection, cfg: AppConfig) -> list[Flag]:
    """Produce observer-access flags. Read-only."""
    s = cfg.settings
    flags: list[Flag] = []
    events = conn.execute("SELECT * FROM observer_events ORDER BY event_time, id").fetchall()
    sessions = conn.execute("SELECT * FROM count_sessions ORDER BY start_time").fetchall()

    def in_count(location: str, when: datetime | None) -> bool:
        return bool(when) and any(
            ss["location"].strip().lower() == location.strip().lower()
            and parse_dt(ss["start_time"]) <= when <= parse_dt(ss["end_time"])  # type: ignore[operator]
            for ss in sessions)

    # --- denials / restrictions ---------------------------------------------
    for ev in events:
        if ev["event_type"] not in ("access_denied", "restricted_distance"):
            continue
        when = parse_dt(ev["event_time"])
        during = in_count(ev["location"], when)
        denied = ev["event_type"] == "access_denied"
        sev = ("critical" if during else "high") if denied else ("high" if during else "medium")
        verb = "denied access" if denied else "kept outside viewing distance"
        flags.append(Flag(
            MODULE, sev, "ACCESS_DENIED" if denied else "VIEWING_RESTRICTED",
            f"{ev['observer_name']} {verb}" + (" during a count" if during else ""),
            f"{ev['event_time']} at {ev['location']}: {ev['observer_name']}"
            + (f" ({ev['affiliation']})" if ev["affiliation"] else "") + f" was {verb}. "
            f"Stated reason: {ev['stated_reason'] or 'none recorded'}. Decision by: {ev['official_name'] or 'not recorded'}. "
            f"Witness: {ev['witness_name'] or 'none recorded'}.", "observer_event", str(ev["id"])))
        missing = [n for n, v in (("stated reason", ev["stated_reason"]), ("official who made the call", ev["official_name"]),
                                  ("witness", ev["witness_name"])) if not v]
        if missing:
            flags.append(Flag(MODULE, "medium", "DENIAL_UNDOCUMENTED", f"Event #{ev['id']}: documentation incomplete",
                              f"The {'denial' if denied else 'restriction'} of {ev['observer_name']} at {ev['event_time']} "
                              f"is missing: {', '.join(missing)}.", "observer_event", str(ev["id"])))

    # --- unpaired arrivals / departures -------------------------------------
    open_arrivals: dict[tuple[str, str], sqlite3.Row] = {}
    presence: dict[str, list[tuple[datetime, datetime | None]]] = {}
    for ev in events:
        when = parse_dt(ev["event_time"])
        if when is None or ev["event_type"] not in ("arrival", "departure"):
            continue
        key = (ev["observer_name"].strip().lower(), ev["location"].strip().lower())
        if ev["event_type"] == "arrival":
            if key in open_arrivals:  # second arrival without a departure: keep the first
                continue
            open_arrivals[key] = ev
        else:
            start_ev = open_arrivals.pop(key, None)
            if start_ev is None:
                flags.append(Flag(MODULE, "low", "DEPARTURE_WITHOUT_ARRIVAL", f"{ev['observer_name']}: departure with no arrival",
                                  f"Departure at {ev['event_time']} ({ev['location']}) has no matching arrival.",
                                  "observer_event", str(ev["id"])))
            else:
                presence.setdefault(key[1], []).append((parse_dt(start_ev["event_time"]), when))  # type: ignore[arg-type]
    for key, ev in open_arrivals.items():
        presence.setdefault(key[1], []).append((parse_dt(ev["event_time"]), None))  # type: ignore[arg-type]
        flags.append(Flag(MODULE, "low", "ARRIVAL_WITHOUT_DEPARTURE", f"{ev['observer_name']}: no departure recorded",
                          f"Arrival at {ev['event_time']} ({ev['location']}) has no departure; treated as present until the count ended.",
                          "observer_event", str(ev["id"])))

    # --- count periods with nobody observing --------------------------------
    for ss in sessions:
        start, end = parse_dt(ss["start_time"]), parse_dt(ss["end_time"])
        if not start or not end:
            continue
        covered = _merge([(max(a, start), min(b or end, end))
                          for a, b in presence.get(ss["location"].strip().lower(), [])
                          if max(a, start) < min(b or end, end)])
        gaps: list[tuple[datetime, datetime]] = []
        cursor = start
        for a, b in covered:
            if a > cursor:
                gaps.append((cursor, a))
            cursor = max(cursor, b)
        if cursor < end:
            gaps.append((cursor, end))
        for a, b in gaps:
            minutes = int((b - a).total_seconds() // 60)
            if minutes < s.min_unobserved_minutes:
                continue
            sev = "high" if minutes >= s.high_unobserved_minutes else "medium"
            note = " No observer arrival was recorded for this count at all." if not covered else ""
            flags.append(Flag(MODULE, sev, "NO_OBSERVER_PRESENT", f"{ss['location']}: {minutes} min with no observer",
                              f"Count at {ss['location']} ({ss['start_time']} to {ss['end_time']}) had no observer present from "
                              f"{fmt_dt(a)} to {fmt_dt(b)}.{note}", "count_session", str(ss["id"])))
    return flags
