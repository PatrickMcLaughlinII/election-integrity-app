"""Load the synthetic sample data from sample_data/ into a database."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .config import BASE_DIR, AppConfig
from .modules import ballots, checklist, custody, observers, voter_roll
from .utils import read_csv

SAMPLE_DIR = BASE_DIR / "sample_data"


def load_sample(conn: sqlite3.Connection, cfg: AppConfig, sample_dir: Path = SAMPLE_DIR) -> dict[str, int]:
    """Import every sample file. Order matters: precincts before checklist completions.

    Voter roll, check-ins, ballots and manifest REPLACE existing data; custody,
    observer and checklist records are APPENDED (they are append-only / unique),
    so load the sample into a fresh database (setup.ps1 / 'load-sample --reset' does that).
    """
    def raw(name: str) -> bytes:
        return (sample_dir / name).read_bytes()

    return {
        "voters": voter_roll.import_voter_roll(conn, raw("voter_roll.csv")),
        "checkins": voter_roll.import_checkins(conn, raw("checkins.csv")),
        "manifest": ballots.import_manifest(conn, raw("manifest.csv")),
        "ballots": ballots.import_ballots(conn, raw("ballots.csv")),
        "custody_events": custody.import_events_csv(conn, read_csv(raw("custody_events.csv"), ["container_id"])),
        "precincts": checklist.import_precincts(conn, raw("precincts.csv")),
        "checklist_completions": checklist.import_completions(conn, cfg, raw("checklist_completions.csv")),
        "count_sessions": observers.import_sessions_csv(conn, raw("count_sessions.csv")),
        "observer_events": observers.import_events_csv(conn, raw("observer_events.csv")),
    }
