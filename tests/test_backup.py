"""Backup (sqlite3 backup API), rotation and restore."""
import time

import pytest

from eia import backup
from eia.modules import custody
from eia.utils import ValidationError


def _count(path):
    import sqlite3
    c = sqlite3.connect(path)
    try:
        return c.execute("SELECT COUNT(*) FROM custody_events").fetchone()[0]
    finally:
        c.close()


def test_backup_then_restore_roundtrip(sample_conn, cfg):
    original = custody.verify_chain(sample_conn)
    n = _count(cfg.db_path)
    snap = backup.create_backup(cfg.db_path, cfg.backup_dir, keep=5)
    assert snap.exists() and backup.integrity_ok(snap) and _count(snap) == n
    # damage the live database after the backup was taken
    custody.add_event(sample_conn, container_id="C-LATE", from_party="A", to_party="B", event_time="2026-11-04 08:00", location="x")
    sample_conn.close()
    assert _count(cfg.db_path) == n + 1
    saved = backup.restore_backup(snap, cfg.db_path)
    assert _count(cfg.db_path) == n                                # back to the snapshot
    assert saved is not None and _count(saved) == n + 1            # the pre-restore copy was kept
    from eia.db import connect
    c = connect(cfg.db_path)
    assert custody.verify_chain(c) == original == []               # hash chain still verifies after restore
    c.close()


def test_rotation_keeps_newest_n(sample_conn, cfg):
    made = []
    for i in range(5):
        made.append(backup.create_backup(cfg.db_path, cfg.backup_dir, keep=3))
        time.sleep(0.01)
    kept = backup.list_backups(cfg.backup_dir)
    assert len(kept) == 3 and kept[0] == made[-1] and made[0] not in kept


def test_restore_refuses_damaged_or_missing_file(conn, cfg, tmp_path):
    bad = tmp_path / "eia-bad.sqlite3"
    bad.write_bytes(b"this is not a database" * 100)
    with pytest.raises(ValidationError, match="damaged"):
        backup.restore_backup(bad, cfg.db_path)
    with pytest.raises(ValidationError, match="not found"):
        backup.restore_backup(tmp_path / "nope.sqlite3", cfg.db_path)


def test_backup_requires_existing_database(cfg):
    with pytest.raises(ValidationError):
        backup.create_backup(cfg.db_path, cfg.backup_dir, keep=3)


def test_cli_backup_and_list(sample_conn, cfg, monkeypatch, capsys):
    monkeypatch.setenv("EIA_DB", str(cfg.db_path))
    monkeypatch.setenv("EIA_BACKUP_DIR", str(cfg.backup_dir))
    monkeypatch.setenv("EIA_LOG_DIR", str(cfg.log_dir))
    from eia.cli import main
    assert main(["backup", "--keep", "2"]) == 0
    assert main(["list-backups"]) == 0
    assert "eia-" in capsys.readouterr().out
    assert main(["restore", str(next(cfg.backup_dir.glob("eia-*")))]) == 2   # refuses without --yes
