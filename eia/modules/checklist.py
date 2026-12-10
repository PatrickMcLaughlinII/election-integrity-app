"""Module 5 - Poll-worker checklists.

Checklist definitions live in config/checklists.json (opening / during-day /
closing). Workers' completions are recorded per precinct and item with a
timestamp. The audit flags required items never completed, items completed
after their due time (plus a grace period), and checklists never started.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, time, timedelta
from pathlib import Path

from ..config import AppConfig
from ..db import transaction
from ..flags import Flag
from ..utils import (ValidationError, fmt_dt, optional_text, parse_dt, read_csv,
                     require_text, required_datetime)

MODULE = "checklist"
PRECINCT_REQUIRED_COLUMNS = ["precinct_id"]


def load_checklists(path: Path) -> list[dict]:
    """Load and validate the checklist definition file. Raises ValidationError with a plain message."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValidationError(f"Checklist file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Checklist file is not valid JSON ({exc}). Check commas and quotes.") from exc
    lists = data.get("checklists") if isinstance(data, dict) else None
    if not isinstance(lists, list) or not lists:
        raise ValidationError("Checklist file must contain a non-empty 'checklists' list.")
    seen_lists: set[str] = set()
    seen_items: set[str] = set()
    for cl in lists:
        cid = str(cl.get("id", "")).strip()
        if not cid or cid in seen_lists:
            raise ValidationError(f"Checklist id '{cid}' is blank or repeated.")
        seen_lists.add(cid)
        if not cl.get("items"):
            raise ValidationError(f"Checklist '{cid}' has no items.")
        for item in cl["items"]:
            iid = str(item.get("id", "")).strip()
            if not iid or iid in seen_items:
                raise ValidationError(f"Item id '{iid}' in checklist '{cid}' is blank or repeated.")
            seen_items.add(iid)
            if not str(item.get("text", "")).strip():
                raise ValidationError(f"Item '{iid}' has no text.")
            try:
                datetime.strptime(str(item.get("due", "")), "%H:%M")
            except ValueError as exc:
                raise ValidationError(f"Item '{iid}': 'due' must be a 24-hour time like 06:30.") from exc
            item.setdefault("required", True)
    return lists


def import_precincts(conn: sqlite3.Connection, raw: bytes | str) -> int:
    """Add or update precincts from CSV (columns: precinct_id, optional name)."""
    rows = read_csv(raw, PRECINCT_REQUIRED_COLUMNS)
    cleaned = []
    for r in rows:
        if not r["precinct_id"]:
            raise ValidationError(f"Precinct row {r['_row']}: precinct_id is blank.")
        cleaned.append((r["precinct_id"], r.get("name", "")))
    with transaction(conn):
        conn.executemany("INSERT INTO precincts (precinct_id, name) VALUES (?, ?) "
                         "ON CONFLICT(precinct_id) DO UPDATE SET name = excluded.name", cleaned)
    return len(cleaned)


def add_completion(conn: sqlite3.Connection, cfg: AppConfig, *, precinct_id: str, item_id: str,
                   worker_name: str, completed_at: str, notes: str = "") -> int:
    """Record that a worker completed one checklist item. Validates against the checklist file."""
    lists = load_checklists(cfg.checklists_path)
    owner = {item["id"]: cl["id"] for cl in lists for item in cl["items"]}
    item_id = require_text(item_id, "Checklist item", 100)
    if item_id not in owner:
        raise ValidationError(f"Unknown checklist item '{item_id}'.")
    precinct_id = require_text(precinct_id, "Precinct", 100)
    if not conn.execute("SELECT 1 FROM precincts WHERE precinct_id = ?", (precinct_id,)).fetchone():
        raise ValidationError(f"Unknown precinct '{precinct_id}'. Add it first (CSV upload on this page).")
    try:
        with transaction(conn):
            cur = conn.execute(
                "INSERT INTO checklist_completions (precinct_id, checklist_id, item_id, worker_name, completed_at,"
                " notes, recorded_at) VALUES (?,?,?,?,?,?,?)",
                (precinct_id, owner[item_id], item_id, require_text(worker_name, "Worker name", 200),
                 required_datetime(completed_at, "Completed at"), optional_text(notes, "Notes", 1000),
                 fmt_dt(datetime.now())))
            return int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise ValidationError(f"Item '{item_id}' was already recorded for precinct '{precinct_id}'.") from exc


def import_completions(conn: sqlite3.Connection, cfg: AppConfig, raw: bytes | str) -> int:
    """Bulk-record completions from CSV: precinct_id,item_id,worker_name,completed_at[,notes]."""
    rows = read_csv(raw, ["precinct_id", "item_id", "worker_name", "completed_at"])
    for r in rows:
        try:
            add_completion(conn, cfg, precinct_id=r["precinct_id"], item_id=r["item_id"],
                           worker_name=r["worker_name"], completed_at=r["completed_at"], notes=r.get("notes", ""))
        except ValidationError as exc:
            raise ValidationError(f"Row {r['_row']}: {exc}") from exc
    return len(rows)


def audit(conn: sqlite3.Connection, cfg: AppConfig) -> list[Flag]:
    """Produce checklist flags. Read-only."""
    s = cfg.settings
    lists = load_checklists(cfg.checklists_path)
    flags: list[Flag] = []
    done: dict[tuple[str, str], sqlite3.Row] = {
        (r["precinct_id"], r["item_id"]): r for r in conn.execute("SELECT * FROM checklist_completions")
    }
    for p in conn.execute("SELECT precinct_id FROM precincts ORDER BY precinct_id"):
        pid = p["precinct_id"]
        for cl in lists:
            started = any((pid, item["id"]) in done for item in cl["items"])
            if not started:
                req = [i for i in cl["items"] if i["required"]]
                flags.append(Flag(MODULE, "high" if req else "low", "CHECKLIST_NOT_STARTED",
                                  f"{pid}: '{cl['title']}' not started",
                                  f"No item of the '{cl['title']}' checklist has been recorded for precinct {pid}.",
                                  "precinct", pid))
                continue
            for item in cl["items"]:
                rec = done.get((pid, item["id"]))
                if rec is None:
                    sev = "high" if item["required"] else "low"
                    flags.append(Flag(MODULE, sev, "ITEM_INCOMPLETE", f"{pid}: item not completed - {item['id']}",
                                      f"{'Required' if item['required'] else 'Optional'} item '{item['text']}' "
                                      f"({cl['title']}, due {item['due']}) was never recorded.", "precinct", pid))
                    continue
                done_at = parse_dt(rec["completed_at"])
                hh, mm = (int(x) for x in item["due"].split(":"))
                due = datetime.combine(s.election_date, time(hh, mm))
                if done_at and done_at > due + timedelta(minutes=s.checklist_grace_minutes):
                    late = int((done_at - due).total_seconds() // 60)
                    flags.append(Flag(MODULE, "medium" if item["required"] else "low", "ITEM_LATE",
                                      f"{pid}: item completed late - {item['id']}",
                                      f"'{item['text']}' was due {item['due']} and completed {rec['completed_at']} "
                                      f"by {rec['worker_name']} ({late} min after the due time; grace {s.checklist_grace_minutes} min).",
                                      "precinct", pid))
    return flags
