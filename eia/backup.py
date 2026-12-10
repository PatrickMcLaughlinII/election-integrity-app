"""Database backups using SQLite's online backup API (sqlite3.Connection.backup).

The backup API copies a *consistent snapshot* even while the app is running,
which a plain file copy of a WAL-mode database cannot guarantee.

* create_backup()  -> eia-YYYYmmdd-HHMMSS.sqlite3 in the backup folder, then rotation
* rotate_backups() -> keep only the newest N files
* restore_backup() -> verify the chosen backup, save the current database aside, then replace it
"""
from __future__ import annotations

import logging
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from .utils import ValidationError

log = logging.getLogger("eia.backup")
PREFIX = "eia-"
SUFFIX = ".sqlite3"


def list_backups(backup_dir: Path) -> list[Path]:
    """Backup files, newest first (the timestamp in the name sorts correctly)."""
    if not backup_dir.is_dir():
        return []
    return sorted(backup_dir.glob(f"{PREFIX}*{SUFFIX}"), reverse=True)


def integrity_ok(path: Path) -> bool:
    """True if SQLite's own integrity check passes for the file."""
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            return conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def rotate_backups(backup_dir: Path, keep: int) -> list[Path]:
    """Delete all but the newest 'keep' backups. Returns the deleted paths."""
    if keep < 1:
        raise ValidationError("Number of backups to keep must be at least 1.")
    removed = []
    for old in list_backups(backup_dir)[keep:]:
        old.unlink()
        removed.append(old)
        log.info("Deleted old backup %s", old.name)
    return removed


def create_backup(db_path: Path, backup_dir: Path, keep: int) -> Path:
    """Snapshot the live database into backup_dir and rotate. Returns the new file."""
    if not db_path.exists():
        raise ValidationError(f"Database not found: {db_path}. Run setup first.")
    backup_dir.mkdir(parents=True, exist_ok=True)
    # Microseconds keep names unique AND correctly sorted even for two backups in one second.
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = backup_dir / f"{PREFIX}{stamp}{SUFFIX}"
    source = sqlite3.connect(db_path)
    dest = sqlite3.connect(target)
    try:
        source.backup(dest)  # the sqlite3 online-backup API
    except sqlite3.Error as exc:
        dest.close()
        target.unlink(missing_ok=True)
        raise ValidationError(f"Backup failed: {exc}") from exc
    finally:
        source.close()
        dest.close()
    if not integrity_ok(target):
        target.unlink(missing_ok=True)
        raise ValidationError("The new backup failed its integrity check and was discarded.")
    rotate_backups(backup_dir, keep)
    log.info("Backup written: %s", target)
    return target


def restore_backup(backup_file: Path, db_path: Path) -> Path | None:
    """Replace the live database with a backup.

    Safety steps: (1) the backup must pass an integrity check; (2) the current
    database is copied to '<name>.before-restore-<timestamp>' first, so a wrong
    restore can itself be undone. STOP THE APP BEFORE RESTORING (restore.ps1 does).
    Returns the path of the saved-aside copy (None if there was no database).
    """
    if not backup_file.is_file():
        raise ValidationError(f"Backup file not found: {backup_file}")
    if not integrity_ok(backup_file):
        raise ValidationError("That backup file is damaged (integrity check failed). Nothing was changed.")
    saved: Path | None = None
    if db_path.exists():
        saved = db_path.with_name(db_path.name + ".before-restore-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
        source = sqlite3.connect(db_path)
        dest = sqlite3.connect(saved)
        try:
            source.backup(dest)
        finally:
            source.close()
            dest.close()
    for suffix in ("-wal", "-shm"):  # stale side files must not be replayed onto the restored file
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(backup_file, db_path)
    log.warning("Database restored from %s (previous copy: %s)", backup_file.name, saved.name if saved else "none")
    return saved
