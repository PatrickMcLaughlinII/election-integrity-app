"""Module 2 - Ballot chain of custody.

Every hand-off of a ballot container is appended to a tamper-evident log:

* The log is append-only (SQLite triggers refuse UPDATE / DELETE).
* Each row stores the SHA-256 of the previous row (a "hash chain", like a very
  small blockchain without the hype). Editing or removing any past row breaks
  every hash after it, and verify_chain() will say exactly where.

The audit flags: broken hash chain, gaps in the chain of custody (the person
who hands over is not the person who last received), seal-number mismatches,
time-order violations, long unexplained delays, unsigned transfers and
containers on the manifest with no custody record at all.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta

from ..config import AppConfig
from ..db import transaction
from ..flags import Flag
from ..utils import (ValidationError, fmt_dt, normalize_name, optional_text,
                     parse_dt, require_text, required_datetime)

MODULE = "custody"
GENESIS_HASH = "0" * 64

#: Fields covered by the hash, in a fixed order. Changing this breaks old chains.
HASHED_FIELDS = (
    "container_id", "from_party", "to_party", "event_time", "location",
    "seal_number", "received_seal_number", "seal_replaced", "releaser_signature",
    "receiver_signature", "witness_names", "container_count", "notes", "recorded_at",
)


def compute_entry_hash(prev_hash: str, payload: dict) -> str:
    """SHA-256 over the previous hash plus a canonical JSON form of this entry."""
    body = {name: payload[name] for name in HASHED_FIELDS}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256((prev_hash + "|" + canonical).encode("utf-8")).hexdigest()


def add_event(conn: sqlite3.Connection, *, container_id: str, from_party: str, to_party: str,
              event_time: str, location: str, seal_number: str = "", received_seal_number: str = "",
              seal_replaced: bool = False, releaser_signature: str = "", receiver_signature: str = "",
              witness_names: str = "", container_count: int | str | None = None, notes: str = "",
              recorded_at: str | None = None) -> int:
    """Validate and append one custody transfer. Returns its sequence number.

    Incomplete paperwork (no signature, no seal number) is deliberately *accepted*
    and recorded - the audit then flags it. A log that refuses to record bad
    paperwork would hide exactly what an auditor needs to see.
    """
    count: int | None = None
    if container_count not in (None, ""):
        try:
            count = int(container_count)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ValidationError("'Ballot count' must be a whole number.") from exc
        if count < 0 or count > 1_000_000:
            raise ValidationError("'Ballot count' must be between 0 and 1,000,000.")
    payload = {
        "container_id": require_text(container_id, "Container ID", 100),
        "from_party": require_text(from_party, "Released by (from)", 200),
        "to_party": require_text(to_party, "Received by (to)", 200),
        "event_time": required_datetime(event_time, "Transfer time"),
        "location": require_text(location, "Location", 200),
        "seal_number": optional_text(seal_number, "Seal number", 100),
        "received_seal_number": optional_text(received_seal_number, "Seal number as received", 100),
        "seal_replaced": 1 if seal_replaced else 0,
        "releaser_signature": optional_text(releaser_signature, "Releaser signature", 200),
        "receiver_signature": optional_text(receiver_signature, "Receiver signature", 200),
        "witness_names": optional_text(witness_names, "Witness names", 500),
        "container_count": count,
        "notes": optional_text(notes, "Notes", 2000),
        "recorded_at": recorded_at or fmt_dt(datetime.now()),
    }
    with transaction(conn):  # BEGIN IMMEDIATE: nobody else can append between our read and write
        last = conn.execute("SELECT entry_hash FROM custody_events ORDER BY seq DESC LIMIT 1").fetchone()
        prev_hash = last["entry_hash"] if last else GENESIS_HASH
        entry_hash = compute_entry_hash(prev_hash, payload)
        columns = list(HASHED_FIELDS) + ["prev_hash", "entry_hash"]
        values = [payload[c] for c in HASHED_FIELDS] + [prev_hash, entry_hash]
        cur = conn.execute(
            f"INSERT INTO custody_events ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
            values,
        )
        return int(cur.lastrowid)


def import_events_csv(conn: sqlite3.Connection, rows: list[dict[str, str]]) -> int:
    """Append many events from parsed CSV rows (see sample_data/custody_events.csv)."""
    count = 0
    for row in rows:
        try:
            add_event(
                conn, container_id=row.get("container_id", ""), from_party=row.get("from_party", ""),
                to_party=row.get("to_party", ""), event_time=row.get("event_time", ""),
                location=row.get("location", ""), seal_number=row.get("seal_number", ""),
                received_seal_number=row.get("received_seal_number", ""),
                seal_replaced=row.get("seal_replaced", "").lower() in ("1", "true", "yes", "y"),
                releaser_signature=row.get("releaser_signature", ""),
                receiver_signature=row.get("receiver_signature", ""),
                witness_names=row.get("witness_names", ""),
                container_count=row.get("container_count", ""), notes=row.get("notes", ""),
            )
        except ValidationError as exc:
            raise ValidationError(f"Row {row.get('_row', '?')}: {exc}") from exc
        count += 1
    return count


def verify_chain(conn: sqlite3.Connection) -> list[str]:
    """Re-compute every hash. Returns a list of problems (empty list = chain intact)."""
    problems: list[str] = []
    expected_prev = GENESIS_HASH
    last_seq = 0
    for row in conn.execute("SELECT * FROM custody_events ORDER BY seq"):
        if row["seq"] != last_seq + 1:
            problems.append(f"Entries missing between #{last_seq} and #{row['seq']} (rows were removed).")
        if row["prev_hash"] != expected_prev:
            problems.append(f"Entry #{row['seq']}: link to the previous entry is broken.")
        recomputed = compute_entry_hash(row["prev_hash"], {k: row[k] for k in HASHED_FIELDS})
        if recomputed != row["entry_hash"]:
            problems.append(f"Entry #{row['seq']}: contents do not match their stored hash (edited after recording).")
        expected_prev = row["entry_hash"]
        last_seq = row["seq"]
    return problems


def audit(conn: sqlite3.Connection, cfg: AppConfig) -> list[Flag]:
    """Produce custody flags. Read-only."""
    s = cfg.settings
    flags: list[Flag] = []

    # 1. Tamper evidence ----------------------------------------------------
    for problem in verify_chain(conn):
        flags.append(Flag(MODULE, "critical", "CHAIN_TAMPERED", "Custody log hash chain is broken",
                          problem + " The log may have been altered outside this tool.", "log", ""))

    # 2. Per-container checks ----------------------------------------------
    containers: dict[str, list[sqlite3.Row]] = {}
    for row in conn.execute("SELECT * FROM custody_events ORDER BY seq"):
        containers.setdefault(row["container_id"], []).append(row)

    for cid, events in containers.items():
        prev = None
        for ev in events:
            ref = f"entry #{ev['seq']}"
            when = parse_dt(ev["event_time"])
            if when is None:
                flags.append(Flag(MODULE, "medium", "INVALID_TIME", f"{cid}: unreadable transfer time",
                                  f"{ref} has a transfer time that cannot be read.", "container", cid))
            # unsigned / unwitnessed
            missing = [who for who, sig in (("releasing party", ev["releaser_signature"]),
                                            ("receiving party", ev["receiver_signature"])) if not sig]
            if missing:
                flags.append(Flag(MODULE, "high", "UNSIGNED_TRANSFER", f"{cid}: transfer not signed",
                                  f"{ref} ({ev['from_party']} -> {ev['to_party']}, {ev['event_time']}) "
                                  f"has no signature from the {' and '.join(missing)}.", "container", cid))
            if not ev["witness_names"]:
                flags.append(Flag(MODULE, "low", "NO_WITNESS", f"{cid}: no witness recorded",
                                  f"{ref} ({ev['from_party']} -> {ev['to_party']}) lists no witness.", "container", cid))
            # seal checks
            if not ev["seal_number"] or not ev["received_seal_number"]:
                flags.append(Flag(MODULE, "medium", "SEAL_MISSING", f"{cid}: seal number not recorded",
                                  f"{ref} is missing the seal number as released and/or as received.", "container", cid))
            elif ev["seal_number"].strip().lower() != ev["received_seal_number"].strip().lower():
                flags.append(Flag(MODULE, "high", "SEAL_MISMATCH", f"{cid}: seal number mismatch within a transfer",
                                  f"{ref}: released with seal '{ev['seal_number']}' but received with seal "
                                  f"'{ev['received_seal_number']}'.", "container", cid))
            if ev["seal_replaced"]:
                flags.append(Flag(MODULE, "low", "SEAL_REPLACED", f"{cid}: seal was replaced",
                                  f"{ref} says the seal was replaced. Confirm the replacement is documented.",
                                  "container", cid))
            future = when and parse_dt(ev["recorded_at"]) and when > parse_dt(ev["recorded_at"]) + timedelta(minutes=5)
            if future:
                flags.append(Flag(MODULE, "medium", "FUTURE_DATED", f"{cid}: transfer dated after it was recorded",
                                  f"{ref} has transfer time {ev['event_time']} which is later than when it was "
                                  f"entered ({ev['recorded_at']}).", "container", cid))
            # continuity with the previous transfer
            if prev is not None:
                if normalize_name(ev["from_party"]) != normalize_name(prev["to_party"]):
                    flags.append(Flag(MODULE, "high", "CUSTODY_GAP", f"{cid}: gap in chain of custody",
                                      f"{ref} was released by '{ev['from_party']}', but entry #{prev['seq']} says the "
                                      f"container was last received by '{prev['to_party']}'. Who held it in between?",
                                      "container", cid))
                if (not ev["seal_replaced"] and prev["received_seal_number"] and ev["seal_number"]
                        and prev["received_seal_number"].strip().lower() != ev["seal_number"].strip().lower()):
                    flags.append(Flag(MODULE, "high", "SEAL_CHANGED", f"{cid}: seal differs from previous transfer",
                                      f"{ref} releases with seal '{ev['seal_number']}' but entry #{prev['seq']} "
                                      f"received it with seal '{prev['received_seal_number']}', and no seal "
                                      "replacement is recorded.", "container", cid))
                prev_when = parse_dt(prev["event_time"])
                if when and prev_when:
                    if when < prev_when:
                        flags.append(Flag(MODULE, "high", "TIME_ORDER_VIOLATION", f"{cid}: transfers out of time order",
                                          f"{ref} is dated {ev['event_time']}, which is BEFORE the previous "
                                          f"transfer (entry #{prev['seq']}, {prev['event_time']}).", "container", cid))
                    elif when - prev_when > timedelta(hours=s.max_custody_gap_hours):
                        hours = (when - prev_when).total_seconds() / 3600
                        flags.append(Flag(MODULE, "medium", "CUSTODY_TIME_GAP", f"{cid}: long gap between transfers",
                                          f"{hours:.1f} hours passed between entry #{prev['seq']} and {ref} "
                                          f"(limit {s.max_custody_gap_hours:g} h). Where was the container?",
                                          "container", cid))
            prev = ev

    # 3. Manifest containers with no custody record -------------------------
    for row in conn.execute("SELECT DISTINCT container_id FROM manifest WHERE container_id <> ''"):
        if row["container_id"] not in containers:
            flags.append(Flag(MODULE, "medium", "NO_CUSTODY_RECORD", f"{row['container_id']}: no custody record",
                              "This container is on the manifest but has no custody entries at all.",
                              "container", row["container_id"]))
    return flags
