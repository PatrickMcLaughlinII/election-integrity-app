"""Module 3 - Voter roll auditing.

Import a voter roll CSV (and optionally a check-in / ballot-return file) and flag:
missing required fields, repeated voter IDs, possible duplicate registrations
(same normalised name + date of birth under different IDs), implausible ages,
addresses shared by unusually many registrants, check-ins that are not on the
roll, check-ins of inactive voters, and people checked in more than once.

Every one of these has innocent explanations (typos, twins, nursing homes...).
They are review prompts only.
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict

from ..config import AppConfig
from ..db import transaction
from ..flags import Flag
from ..utils import age_on, normalize_address, normalize_name, parse_date, read_csv

MODULE = "voter_roll"
ROLL_REQUIRED_COLUMNS = ["voter_id", "first_name", "last_name", "dob", "address"]
ROLL_OPTIONAL = ["middle_name", "city", "zip", "status", "registration_date"]
CHECKIN_REQUIRED_COLUMNS = ["voter_id", "first_name", "last_name"]
#: fields that must be filled in on every roll row
MUST_HAVE = ("voter_id", "first_name", "last_name", "dob", "address")


def import_voter_roll(conn: sqlite3.Connection, raw: bytes | str) -> int:
    """Replace the stored voter roll with the CSV content. Returns rows imported."""
    rows = read_csv(raw, ROLL_REQUIRED_COLUMNS)
    with transaction(conn):
        conn.execute("DELETE FROM voters")
        conn.executemany(
            "INSERT INTO voters (source_row, voter_id, first_name, middle_name, last_name, dob, address,"
            " city, zip, status, registration_date) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(int(r["_row"]), r["voter_id"], r["first_name"], r.get("middle_name", ""), r["last_name"],
              r["dob"], r["address"], r.get("city", ""), r.get("zip", ""), r.get("status", ""),
              r.get("registration_date", "")) for r in rows],
        )
    return len(rows)


def import_checkins(conn: sqlite3.Connection, raw: bytes | str) -> int:
    """Replace the stored check-in / ballot-return list with the CSV content."""
    rows = read_csv(raw, CHECKIN_REQUIRED_COLUMNS)
    with transaction(conn):
        conn.execute("DELETE FROM checkins")
        conn.executemany(
            "INSERT INTO checkins (source_row, voter_id, first_name, last_name, dob, checkin_time,"
            " precinct_id, method) VALUES (?,?,?,?,?,?,?,?)",
            [(int(r["_row"]), r["voter_id"], r["first_name"], r["last_name"], r.get("dob", ""),
              r.get("checkin_time", ""), r.get("precinct_id", ""), r.get("method", "")) for r in rows],
        )
    return len(rows)


def _namekey(first: str, last: str, dob_text: str) -> tuple[str, str, str] | None:
    """(first, last, ISO dob) key, or None if any part is missing/unreadable."""
    dob = parse_date(dob_text)
    f, l = normalize_name(first), normalize_name(last)
    if not (f and l and dob):
        return None
    return (f, l, dob.isoformat())


def audit(conn: sqlite3.Connection, cfg: AppConfig) -> list[Flag]:
    """Produce voter-roll flags. Read-only. Personal data is kept out of flag text
    (voter IDs and row numbers only) so exported flag files carry less sensitive data."""
    s = cfg.settings
    flags: list[Flag] = []
    voters = conn.execute("SELECT * FROM voters ORDER BY source_row").fetchall()

    # --- missing required fields + age plausibility (row by row) ----------
    for v in voters:
        missing = [f for f in MUST_HAVE if not v[f]]
        ref = v["voter_id"] or f"row {v['source_row']}"
        if missing:
            flags.append(Flag(MODULE, "medium", "MISSING_FIELD", f"{ref}: missing required field(s)",
                              f"Roll row {v['source_row']} is missing: {', '.join(missing)}.", "voter", ref))
        if v["dob"]:
            dob = parse_date(v["dob"])
            if dob is None:
                flags.append(Flag(MODULE, "medium", "UNREADABLE_DOB", f"{ref}: date of birth unreadable",
                                  f"Roll row {v['source_row']} has a date of birth that is not YYYY-MM-DD or MM/DD/YYYY.",
                                  "voter", ref))
            else:
                age = age_on(dob, s.election_date)
                if age < 0:
                    flags.append(Flag(MODULE, "high", "IMPLAUSIBLE_AGE", f"{ref}: date of birth in the future",
                                      f"Roll row {v['source_row']} has a birth date after the election date.", "voter", ref))
                elif age < s.min_voting_age:
                    flags.append(Flag(MODULE, "high", "IMPLAUSIBLE_AGE", f"{ref}: under voting age on election day",
                                      f"Roll row {v['source_row']}: age {age} on {s.election_date} (minimum {s.min_voting_age}). "
                                      "Some states allow 17-year-olds in primaries - check the rules.", "voter", ref))
                elif age > s.max_plausible_age:
                    flags.append(Flag(MODULE, "medium", "IMPLAUSIBLE_AGE", f"{ref}: age over {s.max_plausible_age}",
                                      f"Roll row {v['source_row']}: age {age} on {s.election_date}.", "voter", ref))

    # --- repeated voter IDs ----------------------------------------------
    by_id: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for v in voters:
        if v["voter_id"]:
            by_id[v["voter_id"]].append(v)
    for vid, rows in by_id.items():
        if len(rows) > 1:
            flags.append(Flag(MODULE, "high", "DUPLICATE_VOTER_ID", f"{vid}: voter ID appears {len(rows)} times",
                              "Roll rows " + ", ".join(str(r["source_row"]) for r in rows)
                              + " share one voter ID.", "voter", vid))

    # --- same normalised name + DOB under different IDs --------------------
    by_key: dict[tuple, list[sqlite3.Row]] = defaultdict(list)
    for v in voters:
        key = _namekey(v["first_name"], v["last_name"], v["dob"])
        if key:
            by_key[key].append(v)
    for rows in by_key.values():
        ids = {r["voter_id"] or f"row {r['source_row']}" for r in rows}
        if len(ids) > 1:
            middles = {normalize_name(r["middle_name"]) for r in rows if r["middle_name"]}
            conflicting = len(middles) > 1
            label = ", ".join(sorted(ids))
            flags.append(Flag(
                MODULE, "medium" if conflicting else "high", "DUPLICATE_REGISTRATION",
                f"Possible duplicate registration ({len(ids)} IDs)",
                f"Same normalised name and date of birth under different voter IDs: {label}."
                + (" Middle names differ, so these may be different people." if conflicting else ""),
                "voter", sorted(ids)[0]))

    # --- addresses shared by many registrants ------------------------------
    by_addr: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for v in voters:
        if v["address"]:
            by_addr[normalize_address(" ".join([v["address"], v["city"], v["zip"]]))].append(v)
    for rows in by_addr.values():
        if len(rows) > s.max_voters_per_address:
            sev = "high" if len(rows) >= 2 * s.max_voters_per_address else "medium"
            flags.append(Flag(
                MODULE, sev, "SHARED_ADDRESS", f"{len(rows)} registrants at one address",
                f"{len(rows)} roll rows share the address '{rows[0]['address']}' (threshold {s.max_voters_per_address}). "
                "Care homes, dormitories and shelters are legitimate explanations - confirm which applies.",
                "address", rows[0]["address"]))

    # --- check-ins against the roll ----------------------------------------
    roll_by_id = {vid: rows[0] for vid, rows in by_id.items()}
    roll_by_key = {k: rows for k, rows in by_key.items()}
    seen: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for c in conn.execute("SELECT * FROM checkins ORDER BY source_row"):
        match = roll_by_id.get(c["voter_id"]) if c["voter_id"] else None
        if match is None and not c["voter_id"]:
            key = _namekey(c["first_name"], c["last_name"], c["dob"])
            if key and key in roll_by_key:
                match = roll_by_key[key][0]
        ref = c["voter_id"] or f"check-in row {c['source_row']}"
        if match is None:
            flags.append(Flag(MODULE, "high", "CHECKIN_NOT_ON_ROLL", f"{ref}: checked in but not on the roll",
                              f"Check-in row {c['source_row']} (precinct {c['precinct_id'] or 'unknown'}, "
                              f"{c['checkin_time'] or 'time unknown'}) matches no voter on the roll.", "checkin", ref))
            continue
        seen[match["voter_id"] or ref].append(c)
        if match["status"].strip().lower() in s.inactive_statuses:
            flags.append(Flag(MODULE, "medium", "CHECKIN_INACTIVE_VOTER", f"{ref}: checked in with status '{match['status']}'",
                              f"Check-in row {c['source_row']} matches roll row {match['source_row']} whose status is "
                              f"'{match['status']}'. A provisional ballot or reinstatement may explain this.", "checkin", ref))
    for vid, rows in seen.items():
        if len(rows) > 1:
            when = ", ".join(r["checkin_time"] or "time unknown" for r in rows)
            flags.append(Flag(MODULE, "high", "DUPLICATE_CHECKIN", f"{vid}: checked in {len(rows)} times",
                              f"Check-in rows {', '.join(str(r['source_row']) for r in rows)} ({when}) are the same voter.",
                              "checkin", vid))
    return flags
