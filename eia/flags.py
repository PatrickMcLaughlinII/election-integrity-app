"""The Flag model, flag storage, querying and CSV export."""
from __future__ import annotations

import csv
import io
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from .db import transaction
from .utils import ValidationError, csv_safe

SEVERITIES = ("critical", "high", "medium", "low", "info")

#: module key -> human title
MODULES = {
    "custody": "Chain of Custody",
    "voter_roll": "Voter Roll",
    "ballots": "Ballot Tabulation",
    "checklist": "Poll-Worker Checklists",
    "observers": "Observer Access",
}


@dataclass(frozen=True)
class Flag:
    """One discrepancy found by an audit. A prompt for human review, not a finding of fault."""

    module: str
    severity: str
    code: str          # stable machine-readable id, e.g. SEAL_MISMATCH
    title: str         # one-line summary
    detail: str        # plain-English explanation including the records involved
    entity_type: str = ""
    entity_id: str = ""

    def __post_init__(self) -> None:
        if self.module not in MODULES:
            raise ValueError(f"unknown module {self.module!r}")
        if self.severity not in SEVERITIES:
            raise ValueError(f"unknown severity {self.severity!r}")


def store_flags(conn: sqlite3.Connection, module: str, flags: list[Flag]) -> None:
    """Replace all stored flags for one module with a fresh list (atomic)."""
    now = datetime.now().replace(microsecond=0).isoformat()
    with transaction(conn):
        conn.execute("DELETE FROM flags WHERE module = ?", (module,))
        conn.executemany(
            "INSERT INTO flags (module, severity, code, title, detail, entity_type, entity_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(f.module, f.severity, f.code, f.title, f.detail, f.entity_type, f.entity_id, now) for f in flags],
        )


def _like(text: str) -> str:
    """Escape LIKE wildcards in user search text."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def query_flags(conn: sqlite3.Connection, module: str = "", severity: str = "",
                search: str = "", limit: int | None = None) -> list[sqlite3.Row]:
    """Return flags, most severe first, optionally filtered."""
    if module and module not in MODULES:
        raise ValidationError(f"Unknown module '{module}'.")
    if severity and severity not in SEVERITIES:
        raise ValidationError(f"Unknown severity '{severity}'.")
    sql = "SELECT * FROM flags WHERE 1=1"
    params: list[object] = []
    if module:
        sql += " AND module = ?"
        params.append(module)
    if severity:
        sql += " AND severity = ?"
        params.append(severity)
    if search.strip():
        pattern = _like(search.strip()[:100])
        sql += (" AND (title LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\'"
                " OR entity_id LIKE ? ESCAPE '\\' OR code LIKE ? ESCAPE '\\')")
        params += [pattern] * 4
    sql += (" ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2"
            " WHEN 'low' THEN 3 ELSE 4 END, module, id")
    if limit:
        sql += " LIMIT ?"
        params.append(int(limit))
    return conn.execute(sql, params).fetchall()


def summary_matrix(conn: sqlite3.Connection) -> dict[str, dict[str, int]]:
    """Counts of flags per module and severity (every cell present, zero if none)."""
    matrix = {m: {s: 0 for s in SEVERITIES} for m in MODULES}
    for row in conn.execute("SELECT module, severity, COUNT(*) AS n FROM flags GROUP BY module, severity"):
        if row["module"] in matrix:
            matrix[row["module"]][row["severity"]] = row["n"]
    return matrix


CSV_COLUMNS = ("module", "severity", "code", "title", "detail", "entity_type", "entity_id", "created_at")


def flags_to_csv(rows: list[sqlite3.Row]) -> str:
    """Render flags as CSV text (formula-injection safe) for download or the R report."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        writer.writerow([csv_safe(row[c]) for c in CSV_COLUMNS])
    return buf.getvalue()
