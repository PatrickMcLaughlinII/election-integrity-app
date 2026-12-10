"""Jarvis - a status-tracking assistant for the owner.

What it does
------------
* Watches activity across custody, voter roll, ballots (double counts), checklists,
  observers and the flag system, and writes timestamped rows to jarvis_events.
* Raises an "alert" the first time a critical/high flag appears, and logs lower
  flags as "flag" events. Each flag is announced once (fingerprint).
* Answers plain-English questions ("what's wrong in precinct 12?", "summary of today")
  from the stored flags and events using fixed rules and sentence templates.
  It works completely OFFLINE and gives the same answer to the same data.

What it does NOT do
-------------------
* It obeys the owner-only monitoring switch: when monitoring is OFF it logs
  nothing, alerts nothing and does not answer questions.
* It has no hidden, anonymous or shutdown-resistant behaviour. It is ordinary
  code that runs inside the web app while you use it.
* It never sends voter personal data anywhere.

Optional LLM wording (OFF by default)
-------------------------------------
Set BOTH environment variables to let an OpenAI-compatible model re-word the summary:
    EIA_JARVIS_LLM_API_KEY   your API key
    EIA_JARVIS_LLM_MODEL     the model name your account can use
(optionally EIA_JARVIS_LLM_BASE_URL for an OpenAI-compatible server).
Requires the optional package:  pip install openai   (see requirements-optional.txt)
Only AGGREGATE numbers are sent (flag counts per module/severity and flag codes),
never flag text, names, voter IDs or the typed question. See aggregate_payload().
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime

from .auth import monitoring_enabled
from .config import AppConfig
from .flags import MODULES, SEVERITIES, summary_matrix
from .utils import fmt_dt

log = logging.getLogger("eia.jarvis")


# --------------------------------------------------------------------------
# Event logging (respects the monitoring switch)
# --------------------------------------------------------------------------
def record_activity(conn: sqlite3.Connection, cfg: AppConfig, module: str, message: str) -> bool:
    """Log an ordinary activity event ("voter roll imported: 200 rows"). No-op when monitoring is OFF."""
    if not monitoring_enabled(conn, cfg):
        return False
    conn.execute("INSERT INTO jarvis_events (occurred_at, kind, module, severity, message) VALUES (?,?,?,?,?)",
                 (fmt_dt(datetime.now()), "activity", module, "info", message[:500]))
    return True


def _fingerprint(row: sqlite3.Row) -> str:
    key = "|".join((row["module"], row["code"], row["entity_type"], row["entity_id"], row["title"]))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def observe_flags(conn: sqlite3.Connection, cfg: AppConfig) -> int:
    """Turn newly appeared flags into Jarvis events. Returns the number of new events.

    critical/high -> 'alert'; others -> 'flag'. Re-running never repeats an event.
    Does nothing when monitoring is OFF.
    """
    if not monitoring_enabled(conn, cfg):
        return 0
    new = 0
    now = fmt_dt(datetime.now())
    for row in conn.execute("SELECT * FROM flags ORDER BY id").fetchall():
        kind = "alert" if row["severity"] in ("critical", "high") else "flag"
        cur = conn.execute(
            "INSERT OR IGNORE INTO jarvis_events (occurred_at, kind, module, severity, message, fingerprint)"
            " VALUES (?,?,?,?,?,?)",
            (now, kind, row["module"], row["severity"], row["title"], _fingerprint(row)))
        new += cur.rowcount
    if new:
        log.info("Jarvis logged %d new flag event(s)", new)
    return new


def recent_events(conn: sqlite3.Connection, limit: int = 30, today_only: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM jarvis_events"
    params: list[object] = []
    if today_only:
        sql += " WHERE occurred_at >= ?"
        params.append(date.today().isoformat())
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    return conn.execute(sql, params).fetchall()


# --------------------------------------------------------------------------
# Deterministic summaries
# --------------------------------------------------------------------------
def _counts_sentence(counts: dict[str, int]) -> str:
    parts = [f"{counts[s]} {s}" for s in SEVERITIES if counts.get(s)]
    return ", ".join(parts) if parts else "none"


def overview(conn: sqlite3.Connection) -> str:
    """Plain-English overview of every module, worst first."""
    matrix = summary_matrix(conn)
    total = sum(sum(c.values()) for c in matrix.values())
    if total == 0:
        return "No flags are open. Either nothing needs review, or no data has been loaded yet."
    lines = [f"There are {total} open flags for human review."]
    ranked = sorted(matrix.items(), key=lambda kv: tuple(-kv[1][s] for s in SEVERITIES))
    for key, counts in ranked:
        if sum(counts.values()):
            lines.append(f"{MODULES[key]}: {sum(counts.values())} flag(s) ({_counts_sentence(counts)}).")
        else:
            lines.append(f"{MODULES[key]}: nothing flagged.")
    return " ".join(lines)


def _top_flags(rows: list[sqlite3.Row], limit: int = 5) -> str:
    if not rows:
        return ""
    return " Most urgent: " + "; ".join(f"[{r['severity']}] {r['title']}" for r in rows[:limit]) + "."


@dataclass
class Answer:
    """What Jarvis says, plus the structured facts behind it."""
    text: str
    intent: str
    flag_ids: list[int] = field(default_factory=list)


_MODULE_WORDS = {
    "custody": ("custody", "seal", "chain"),
    "voter_roll": ("voter", "roll", "registration", "check-in", "checkin"),
    "ballots": ("ballot", "double", "duplicate", "batch", "scan", "tabulat"),
    "checklist": ("checklist", "worker", "poll worker", "opening", "closing"),
    "observers": ("observer", "denied", "locked out", "access"),
}


def _precinct_pattern(question: str) -> tuple[str, re.Pattern[str]] | None:
    """Find 'precinct 12' / 'P-12' / 'p12' in the question and build a matching regex."""
    m = re.search(r"\bprecinct\s*#?\s*([A-Za-z0-9-]{1,20})\b", question, re.I) or re.search(r"\bP-?(\d{1,4})\b", question, re.I)
    if not m:
        return None
    ident = m.group(1).upper().removeprefix("P-").removeprefix("P")
    if not ident:
        return None
    if ident.isdigit():
        number = ident.lstrip("0") or "0"
        pat = re.compile(rf"(\bP-?0*{number}\b|precinct\s*0*{number}\b)", re.I)
    else:
        pat = re.compile(rf"(\bP-?{re.escape(ident)}\b|precinct\s*{re.escape(ident)}\b)", re.I)
    return ident, pat


def answer(conn: sqlite3.Connection, cfg: AppConfig, question: str) -> Answer:
    """Answer a question using rules and templates only (deterministic, offline)."""
    q = (question or "").strip()[:300]
    if not monitoring_enabled(conn, cfg):
        return Answer("Jarvis is disabled because monitoring is OFF. Ask the owner to switch it on.", "disabled")
    if not q:
        return Answer("Ask me something like \"what's wrong in precinct 12?\" or \"summary of today\".", "empty")
    low = q.lower()
    module = next((m for m, words in _MODULE_WORDS.items() if any(w in low for w in words)), "")
    rows = conn.execute("SELECT * FROM flags ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 "
                        "WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END, id").fetchall()

    precinct = _precinct_pattern(q)
    if precinct:
        ident, pat = precinct
        hits = [r for r in rows if pat.search(" ".join((r["title"], r["detail"], r["entity_id"])))]
        if module:
            hits = [r for r in hits if r["module"] == module]
        if not hits:
            return Answer(f"I found no open flags that mention precinct {ident}. That is not proof everything is fine - "
                          "it only means no detector has tied a flag to that precinct.", "precinct")
        by_mod: dict[str, int] = {}
        for r in hits:
            by_mod[r["module"]] = by_mod.get(r["module"], 0) + 1
        breakdown = ", ".join(f"{MODULES[m]} {n}" for m, n in by_mod.items())
        return Answer(f"Precinct {ident} has {len(hits)} open flag(s): {breakdown}." + _top_flags(hits)
                      + " These are items to review against source records, not findings of wrongdoing.",
                      "precinct", [r["id"] for r in hits])

    if any(w in low for w in ("today", "tonight", "this morning", "recent", "latest", "what changed", "new ")):
        events = recent_events(conn, 200, today_only=("today" in low or "tonight" in low or "morning" in low))
        alerts = [e for e in events if e["kind"] == "alert"]
        activity = [e for e in events if e["kind"] == "activity"]
        if not events:
            return Answer("Nothing has been logged today. " + overview(conn), "today")
        text = (f"{len(events)} event(s) logged: {len(alerts)} alert(s), {len(activity)} activity record(s), "
                f"{len(events) - len(alerts) - len(activity)} lower-severity flag(s). ")
        if alerts:
            text += "Latest alerts: " + "; ".join(f"[{e['severity']}] {e['message']}" for e in alerts[:5]) + ". "
        if activity:
            text += "Latest activity: " + "; ".join(e["message"] for e in activity[:3]) + ". "
        return Answer(text + overview(conn), "today")

    if any(w in low for w in ("critical", "urgent", "worst", "serious", "most important", "priority")):
        top = [r for r in rows if r["severity"] in ("critical", "high")]
        if not top:
            return Answer("There are no critical or high-severity flags right now. " + overview(conn), "urgent")
        return Answer(f"{len(top)} critical/high flag(s) need attention first." + _top_flags(top, 8), "urgent", [r["id"] for r in top])

    if module:
        hits = [r for r in rows if r["module"] == module]
        if not hits:
            return Answer(f"{MODULES[module]}: nothing flagged.", "module")
        counts = {s: sum(1 for r in hits if r["severity"] == s) for s in SEVERITIES}
        return Answer(f"{MODULES[module]}: {len(hits)} flag(s) ({_counts_sentence(counts)})." + _top_flags(hits), "module",
                      [r["id"] for r in hits])

    return Answer(overview(conn) + _top_flags([r for r in rows if r["severity"] in ("critical", "high")]), "overview",
                  [r["id"] for r in rows])


# --------------------------------------------------------------------------
# Optional LLM re-wording (OFF unless the owner configures it)
# --------------------------------------------------------------------------
def llm_enabled() -> bool:
    """True only when the owner has set the API-key AND model environment variables."""
    return bool(os.environ.get("EIA_JARVIS_LLM_API_KEY")) and bool(os.environ.get("EIA_JARVIS_LLM_MODEL"))


def aggregate_payload(conn: sqlite3.Connection) -> dict:
    """The ONLY data ever given to an LLM: counts per module/severity and counts per flag code.

    No titles, details, names, voter IDs, addresses, dates of birth or typed questions.
    """
    codes: dict[str, int] = {}
    for row in conn.execute("SELECT module, code, COUNT(*) AS n FROM flags GROUP BY module, code"):
        codes[f"{row['module']}:{row['code']}"] = row["n"]
    return {"flags_by_module_and_severity": summary_matrix(conn), "flags_by_code": codes}


def llm_rephrase(conn: sqlite3.Connection, deterministic_text: str) -> str | None:
    """Ask the configured model to explain the aggregate payload in friendly words.

    Returns None when disabled, when the 'openai' package is missing, or on any error
    (Jarvis then simply shows the deterministic text).
    """
    if not llm_enabled():
        return None
    try:
        from openai import OpenAI  # optional dependency: pip install openai
    except ImportError:
        log.warning("EIA_JARVIS_LLM_* is set but the 'openai' package is not installed")
        return None
    try:
        client = OpenAI(api_key=os.environ["EIA_JARVIS_LLM_API_KEY"],
                        base_url=os.environ.get("EIA_JARVIS_LLM_BASE_URL") or None)
        reply = client.chat.completions.create(
            model=os.environ["EIA_JARVIS_LLM_MODEL"],
            messages=[
                {"role": "system", "content": "You help an election auditor read aggregate audit flag counts. "
                 "Flags are discrepancies for human review, never proof of fraud. Be brief and neutral."},
                {"role": "user", "content": "Explain these aggregate counts in 3 sentences: " + repr(aggregate_payload(conn))},
            ],
            max_tokens=250,
        )
        return (reply.choices[0].message.content or "").strip() or None
    except Exception as exc:  # noqa: BLE001 - network/auth errors must never break the page
        log.warning("LLM wording failed (%s); using the offline summary", type(exc).__name__)
        return None
