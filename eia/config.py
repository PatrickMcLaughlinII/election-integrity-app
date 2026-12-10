"""Configuration: file locations, audit thresholds and the checklist file path.

Thresholds live in config/settings.json so a non-programmer can tune them
without touching code. Environment variables can relocate files:

    EIA_DB          path of the SQLite database  (default instance/eia.sqlite3)
    EIA_SETTINGS    path of settings.json        (default config/settings.json)
    EIA_CHECKLISTS  path of checklists.json      (default config/checklists.json)
    EIA_BACKUP_DIR  folder for database backups  (default backups/)
    EIA_LOG_DIR     folder for log files         (default logs/)
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, fields
from datetime import date
from pathlib import Path

from .utils import ValidationError, parse_date

BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    """Tunable audit thresholds. Defaults are conservative starting points."""

    election_date: date = date(2026, 11, 3)
    min_voting_age: int = 18
    max_plausible_age: int = 110
    #: addresses with MORE registrants than this are flagged (households are normal; large groups are worth a look)
    max_voters_per_address: int = 6
    inactive_statuses: tuple[str, ...] = ("inactive", "cancelled", "canceled", "purged", "deceased")
    #: custody: hours between consecutive transfers before a "gap" flag
    max_custody_gap_hours: float = 6.0
    #: ballots: minutes of silence in scan times that start a new "scan session"
    rescan_gap_minutes: int = 120
    #: checklist: minutes of grace after an item's due time
    checklist_grace_minutes: int = 10
    #: observers: minutes with nobody observing a count before flagging
    min_unobserved_minutes: int = 15
    #: observers: unobserved minutes at which severity rises to "high"
    high_unobserved_minutes: int = 60
    #: default state of the owner-only monitoring switch (the live value is stored in the database)
    monitoring_enabled: bool = True
    #: how many timestamped database backups to keep (older ones are deleted)
    backup_keep: int = 14

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        """Build Settings from parsed JSON, validating names and values."""
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValidationError("Unknown setting(s) in settings.json: " + ", ".join(sorted(unknown)))
        values = dict(data)
        if "election_date" in values:
            parsed = parse_date(values["election_date"])
            if parsed is None:
                raise ValidationError("settings.json: election_date must look like 2026-11-03.")
            values["election_date"] = parsed
        if "inactive_statuses" in values:
            values["inactive_statuses"] = tuple(str(s).strip().lower() for s in values["inactive_statuses"])
        if "monitoring_enabled" in values and not isinstance(values["monitoring_enabled"], bool):
            raise ValidationError("settings.json: monitoring_enabled must be true or false.")
        settings = cls(**values)
        for name in ("min_voting_age", "max_plausible_age", "max_voters_per_address",
                     "max_custody_gap_hours", "rescan_gap_minutes", "checklist_grace_minutes",
                     "min_unobserved_minutes", "high_unobserved_minutes", "backup_keep"):
            value = getattr(settings, name)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
                raise ValidationError(f"settings.json: {name} must be a positive number.")
        return settings


@dataclass(frozen=True)
class AppConfig:
    """Everything the app needs to know about where things are and how to audit."""

    db_path: Path
    checklists_path: Path
    backup_dir: Path = BASE_DIR / "backups"
    log_dir: Path = BASE_DIR / "logs"
    #: where the owner's login is mirrored (git-ignored). Rewritten when the owner changes their password.
    owner_password_file: Path = BASE_DIR / "owner-password.txt"
    copy_password_to_clipboard: bool = True   # Change password copies the new one to the local Windows clipboard
    settings: Settings = field(default_factory=Settings)

    @classmethod
    def load(cls) -> "AppConfig":
        """Create the configuration from environment variables and settings.json."""
        settings_path = Path(os.environ.get("EIA_SETTINGS", BASE_DIR / "config" / "settings.json"))
        settings = Settings()
        if settings_path.exists():
            try:
                settings = Settings.from_dict(json.loads(settings_path.read_text(encoding="utf-8")))
            except json.JSONDecodeError as exc:
                raise ValidationError(f"{settings_path} is not valid JSON: {exc}") from exc
        return cls(
            db_path=Path(os.environ.get("EIA_DB", BASE_DIR / "instance" / "eia.sqlite3")),
            checklists_path=Path(os.environ.get("EIA_CHECKLISTS", BASE_DIR / "config" / "checklists.json")),
            backup_dir=Path(os.environ.get("EIA_BACKUP_DIR", BASE_DIR / "backups")),
            log_dir=Path(os.environ.get("EIA_LOG_DIR", BASE_DIR / "logs")),
            owner_password_file=Path(os.environ.get("EIA_OWNER_PASSWORD_FILE", BASE_DIR / "owner-password.txt")),
            copy_password_to_clipboard=os.environ.get("EIA_COPY_PASSWORD_TO_CLIPBOARD", "1").lower() not in ("0", "false", "no"),
            settings=settings,
        )
