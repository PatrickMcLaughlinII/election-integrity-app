"""Run every audit module and store the resulting flags - unless monitoring is switched off."""
from __future__ import annotations

import sqlite3

from .auth import monitoring_enabled
from .config import AppConfig
from . import jarvis
from .flags import Flag, store_flags
from .modules import ballots, checklist, custody, observers, voter_roll

#: module key -> audit function
AUDITS = {
    "custody": custody.audit,
    "voter_roll": voter_roll.audit,
    "ballots": ballots.audit,
    "checklist": checklist.audit,
    "observers": observers.audit,
}


def run_all_audits(conn: sqlite3.Connection, cfg: AppConfig) -> dict[str, int] | None:
    """Run each audit and replace its stored flags. Returns {module: flag count}.

    MONITORING SWITCH: when the owner has switched monitoring OFF this function
    returns None immediately - no detector runs and no flag is created or
    changed. Data imports and records are still stored by the callers; only
    flagging is paused. (Existing flags are left as they were.)

    If one module fails (for example a typo in checklists.json) the others still
    run, and the first error is re-raised afterwards.
    """
    if not monitoring_enabled(conn, cfg):
        return None
    counts: dict[str, int] = {}
    first_error: Exception | None = None
    for key, func in AUDITS.items():
        try:
            flags: list[Flag] = func(conn, cfg)
        except Exception as exc:  # noqa: BLE001 - re-raised below
            counts[key] = -1
            first_error = first_error or exc
            continue
        store_flags(conn, key, flags)
        counts[key] = len(flags)
    jarvis.observe_flags(conn, cfg)  # Jarvis announces newly appeared flags (no-op if monitoring is OFF)
    if first_error is not None:
        raise first_error
    return counts
