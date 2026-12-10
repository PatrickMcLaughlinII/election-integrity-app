"""Module 4 - Double-counted ballot detection.

Import tabulated ballot records (and optionally a manifest of expected batch
counts) and flag: duplicate ballot IDs, duplicate scanned-image hashes, batches
scanned more than once, batch totals that do not match the manifest, and
ballot counts recorded during custody that disagree with the manifest or change
between transfers.

A duplicate is a *prompt to look*, e.g. a deliberate rescan of a damaged ballot
should replace the first scan, not add to the total.
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import timedelta

from ..config import AppConfig
from ..db import transaction
from ..flags import Flag
from ..utils import ValidationError, parse_dt, read_csv

MODULE = "ballots"
BALLOT_REQUIRED_COLUMNS = ["ballot_id", "batch_id"]
MANIFEST_REQUIRED_COLUMNS = ["batch_id", "expected_count"]


def import_ballots(conn: sqlite3.Connection, raw: bytes | str) -> int:
    """Replace stored tabulated ballot records. Optional columns: scan_time, image_hash, scanner_id, scan_session."""
    rows = read_csv(raw, BALLOT_REQUIRED_COLUMNS)
    with transaction(conn):
        conn.execute("DELETE FROM ballots")
        conn.executemany(
            "INSERT INTO ballots (source_row, ballot_id, batch_id, scan_time, image_hash, scanner_id, scan_session)"
            " VALUES (?,?,?,?,?,?,?)",
            [(int(r["_row"]), r["ballot_id"], r["batch_id"], r.get("scan_time", ""),
              r.get("image_hash", "").lower(), r.get("scanner_id", ""), r.get("scan_session", "")) for r in rows],
        )
    return len(rows)


def import_manifest(conn: sqlite3.Connection, raw: bytes | str) -> int:
    """Replace the manifest (expected ballots per batch). Columns: batch_id, expected_count, container_id, precinct_id."""
    rows = read_csv(raw, MANIFEST_REQUIRED_COLUMNS)
    parsed = []
    seen: set[str] = set()
    for r in rows:
        if not r["batch_id"]:
            raise ValidationError(f"Manifest row {r['_row']}: batch_id is blank.")
        if r["batch_id"] in seen:
            raise ValidationError(f"Manifest row {r['_row']}: batch '{r['batch_id']}' is listed twice.")
        seen.add(r["batch_id"])
        try:
            expected = int(r["expected_count"])
        except ValueError as exc:
            raise ValidationError(f"Manifest row {r['_row']}: expected_count must be a whole number.") from exc
        if expected < 0:
            raise ValidationError(f"Manifest row {r['_row']}: expected_count cannot be negative.")
        parsed.append((r["batch_id"], r.get("container_id", ""), r.get("precinct_id", ""), expected))
    with transaction(conn):
        conn.execute("DELETE FROM manifest")
        conn.executemany("INSERT INTO manifest (batch_id, container_id, precinct_id, expected_count) VALUES (?,?,?,?)", parsed)
    return len(parsed)


def _sessions(rows: list[sqlite3.Row], gap_minutes: int) -> int:
    """Number of distinct scan sessions in one batch.

    If any row carries an explicit scan_session value, count the distinct values.
    Otherwise infer sessions: a silence longer than gap_minutes between scans starts a new one.
    """
    explicit = {r["scan_session"] for r in rows if r["scan_session"]}
    if explicit:
        return len(explicit)
    times = sorted(t for t in (parse_dt(r["scan_time"]) for r in rows) if t)
    if not times:
        return 1 if rows else 0
    sessions = 1
    for earlier, later in zip(times, times[1:]):
        if later - earlier > timedelta(minutes=gap_minutes):
            sessions += 1
    return sessions


def batch_summary(conn: sqlite3.Connection, cfg: AppConfig) -> list[dict]:
    """Per-batch table for the dashboard: expected vs tabulated rows vs distinct IDs vs sessions."""
    by_batch: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for r in conn.execute("SELECT * FROM ballots"):
        by_batch[r["batch_id"]].append(r)
    expected = {r["batch_id"]: r["expected_count"] for r in conn.execute("SELECT * FROM manifest")}
    out = []
    for batch in sorted(set(by_batch) | set(expected)):
        rows = by_batch.get(batch, [])
        out.append({"batch_id": batch, "expected": expected.get(batch), "rows": len(rows),
                    "distinct": len({r["ballot_id"] for r in rows}),
                    "sessions": _sessions(rows, cfg.settings.rescan_gap_minutes)})
    return out


def audit(conn: sqlite3.Connection, cfg: AppConfig) -> list[Flag]:
    """Produce ballot-tabulation flags. Read-only."""
    s = cfg.settings
    flags: list[Flag] = []
    ballots = conn.execute("SELECT * FROM ballots ORDER BY source_row").fetchall()

    # --- duplicate ballot IDs --------------------------------------------
    by_id: dict[str, list[sqlite3.Row]] = defaultdict(list)
    by_hash: dict[str, list[sqlite3.Row]] = defaultdict(list)
    by_batch: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for b in ballots:
        by_id[b["ballot_id"]].append(b)
        by_batch[b["batch_id"]].append(b)
        if b["image_hash"]:
            by_hash[b["image_hash"]].append(b)
        if not b["ballot_id"]:
            flags.append(Flag(MODULE, "medium", "MISSING_BALLOT_ID", "Ballot record without an ID",
                              f"Row {b['source_row']} has a blank ballot ID.", "row", str(b["source_row"])))
    for bid, rows in by_id.items():
        if bid and len(rows) > 1:
            where = ", ".join(f"batch {r['batch_id']} row {r['source_row']}" for r in rows)
            flags.append(Flag(MODULE, "high", "DUPLICATE_BALLOT_ID", f"{bid}: counted {len(rows)} times",
                              f"The same ballot ID appears {len(rows)} times ({where}).", "ballot", bid))

    # --- duplicate image hashes (different IDs, identical picture) -------
    for digest, rows in by_hash.items():
        ids = {r["ballot_id"] for r in rows}
        if len(rows) > 1 and len(ids) > 1:
            flags.append(Flag(MODULE, "high", "DUPLICATE_IMAGE_HASH", f"Identical ballot image under {len(ids)} IDs",
                              f"Image hash {digest[:16]}... is shared by ballot IDs {', '.join(sorted(ids))}. "
                              "Two different ballots should not produce byte-identical scans.", "ballot", sorted(ids)[0]))

    # --- batches scanned more than once ------------------------------------
    for batch, rows in by_batch.items():
        n = _sessions(rows, s.rescan_gap_minutes)
        if n > 1:
            flags.append(Flag(MODULE, "high", "BATCH_RESCANNED", f"Batch {batch} scanned {n} times",
                              f"Batch {batch} has {n} separate scan sessions. If a rescan was intended, the first "
                              "scan's records should have been removed from the total.", "batch", batch))
        if any(r["scan_time"] and parse_dt(r["scan_time"]) is None for r in rows):
            flags.append(Flag(MODULE, "low", "UNREADABLE_SCAN_TIME", f"Batch {batch}: unreadable scan time(s)",
                              "Some scan times are not valid local date-times, so session checks are less reliable.",
                              "batch", batch))

    # --- manifest comparison -----------------------------------------------
    manifest = conn.execute("SELECT * FROM manifest ORDER BY batch_id").fetchall()
    if not manifest and ballots:
        flags.append(Flag(MODULE, "info", "NO_MANIFEST", "No manifest loaded",
                          "Batch totals could not be compared with expected counts because no manifest has been imported.",
                          "manifest", ""))
    for m in manifest:
        rows = by_batch.get(m["batch_id"], [])
        distinct = len({r["ballot_id"] for r in rows})
        if not rows:
            flags.append(Flag(MODULE, "medium", "BATCH_NOT_TABULATED", f"Batch {m['batch_id']}: no tabulated ballots",
                              f"The manifest expects {m['expected_count']} ballots but none were tabulated.", "batch", m["batch_id"]))
        elif len(rows) != m["expected_count"]:
            diff = len(rows) - m["expected_count"]
            flags.append(Flag(MODULE, "high", "COUNT_MISMATCH_MANIFEST", f"Batch {m['batch_id']}: {diff:+d} vs manifest",
                              f"Manifest expects {m['expected_count']}; tabulation has {len(rows)} records "
                              f"({distinct} distinct ballot IDs).", "batch", m["batch_id"]))
    if manifest:
        listed = {m["batch_id"] for m in manifest}
        for batch, rows in by_batch.items():
            if batch not in listed:
                flags.append(Flag(MODULE, "medium", "BATCH_NOT_IN_MANIFEST", f"Batch {batch}: not on the manifest",
                                  f"{len(rows)} ballot records belong to a batch that is not on the manifest.", "batch", batch))

    # --- custody-recorded counts vs manifest -------------------------------
    counts: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for e in conn.execute("SELECT seq, container_id, container_count FROM custody_events "
                          "WHERE container_count IS NOT NULL ORDER BY seq"):
        counts[e["container_id"]].append((e["seq"], e["container_count"]))
    expected_by_container: dict[str, int] = {}
    for m in manifest:
        if m["container_id"]:
            expected_by_container[m["container_id"]] = expected_by_container.get(m["container_id"], 0) + m["expected_count"]
    for cid, series in counts.items():
        values = [v for _, v in series]
        if len(set(values)) > 1:
            trail = "; ".join(f"entry #{seq}: {v}" for seq, v in series)
            flags.append(Flag(MODULE, "high", "COUNT_CHANGED_IN_CUSTODY", f"{cid}: ballot count changed during custody",
                              f"Counts recorded at transfers differ ({trail}).", "container", cid))
        if cid in expected_by_container and values[-1] != expected_by_container[cid]:
            flags.append(Flag(MODULE, "high", "CUSTODY_COUNT_VS_MANIFEST", f"{cid}: custody count differs from manifest",
                              f"Last custody count is {values[-1]} but the manifest expects {expected_by_container[cid]}.",
                              "container", cid))
    return flags
