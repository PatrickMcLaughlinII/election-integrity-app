"""Accounts (owner / viewer), the monitoring on/off switch and its audit trail.

Roles
-----
* owner  - can do everything, including flipping the monitoring switch.
* viewer - read-only: dashboards, flag lists, CSV downloads; sees the switch but cannot change it.

Passwords are stored only as salted hashes (werkzeug.security, which ships with Flask).
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from datetime import datetime

from werkzeug.security import check_password_hash, generate_password_hash

from .config import AppConfig
from .db import transaction
from .utils import ValidationError, fmt_dt

ROLES = ("owner", "viewer")
MIN_PASSWORD_LENGTH = 10
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,40}$")
MONITORING_KEY = "monitoring_enabled"
#: minimum length for a password chosen through the self-service "Change password" page
SELF_SERVICE_MIN_PASSWORD_LENGTH = 8

# A pre-computed hash used so a login for an unknown user takes about as long as a
# real one (prevents guessing which usernames exist by timing).
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def create_user(conn: sqlite3.Connection, username: str, password: str, role: str) -> int:
    """Create an account. Raises ValidationError for weak passwords / bad names / duplicates."""
    username = (username or "").strip()
    if not _USERNAME_RE.match(username):
        raise ValidationError("Username must be 3-40 letters, numbers, dot, dash or underscore.")
    if role not in ROLES:
        raise ValidationError("Role must be 'owner' or 'viewer'.")
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise ValidationError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    try:
        with transaction(conn):
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
                (username, generate_password_hash(password), role, fmt_dt(datetime.now())))
            return int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise ValidationError(f"User '{username}' already exists.") from exc


def user_exists(conn: sqlite3.Connection, username: str) -> bool:
    return conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone() is not None


def has_owner(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM users WHERE role = 'owner'").fetchone() is not None


def authenticate(conn: sqlite3.Connection, username: str, password: str) -> sqlite3.Row | None:
    """Return the user row if the credentials are right, else None."""
    row = conn.execute("SELECT * FROM users WHERE username = ?", ((username or "").strip(),)).fetchone()
    ok = check_password_hash(row["password_hash"] if row else _DUMMY_HASH, password or "")
    return row if (row and ok) else None


# --------------------------------------------------------------------------
# Monitoring switch
# --------------------------------------------------------------------------
def monitoring_enabled(conn: sqlite3.Connection, cfg: AppConfig) -> bool:
    """Current state of the switch. Falls back to config/settings.json if never stored."""
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (MONITORING_KEY,)).fetchone()
    if row is None:
        return bool(cfg.settings.monitoring_enabled)
    return row["value"] == "1"


def ensure_default_settings(conn: sqlite3.Connection, cfg: AppConfig) -> None:
    """Store the default from settings.json on first run (never overwrites an existing value)."""
    conn.execute("INSERT OR IGNORE INTO app_settings (key, value, updated_at) VALUES (?,?,?)",
                 (MONITORING_KEY, "1" if cfg.settings.monitoring_enabled else "0", fmt_dt(datetime.now())))


def set_monitoring(conn: sqlite3.Connection, cfg: AppConfig, enabled: bool, user: sqlite3.Row | dict,
                   remote_addr: str = "") -> bool:
    """Flip the switch and write the audit-log row in ONE transaction.

    Only owners may do this; the check lives here (not just in the web layer) so
    no other caller can bypass it. Returns True if the state actually changed.
    """
    if user is None or user["role"] != "owner":
        raise PermissionError("Only the owner can change the monitoring switch.")
    with transaction(conn):
        old = monitoring_enabled(conn, cfg)
        if old == enabled:
            return False
        now = fmt_dt(datetime.now())
        conn.execute("INSERT INTO app_settings (key, value, updated_at) VALUES (?,?,?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                     (MONITORING_KEY, "1" if enabled else "0", now))
        conn.execute("INSERT INTO monitoring_log (changed_at, username, old_value, new_value, remote_addr) VALUES (?,?,?,?,?)",
                     (now, user["username"], int(old), int(enabled), remote_addr[:64]))
        return True


def monitoring_history(conn: sqlite3.Connection, limit: int = 100) -> list[sqlite3.Row]:
    """Most recent flips first."""
    return conn.execute("SELECT * FROM monitoring_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


# --------------------------------------------------------------------------
# Self-service password change
# --------------------------------------------------------------------------
def change_own_password(conn: sqlite3.Connection, user_id: int, current_password: str,
                        new_password: str, confirm_password: str) -> sqlite3.Row:
    """Change the password of the logged-in user. Returns the updated user row.

    Raises ValidationError (friendly message) when the current password is wrong, the new
    passwords differ, the new one is too short, or it is the same as the current one.
    The password itself is never logged.
    """
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise ValidationError("Your account could not be found. Please log in again.")
    if not check_password_hash(row["password_hash"], current_password or ""):
        raise ValidationError("Your current password is not correct.")
    if not new_password:
        raise ValidationError("Please type a new password.")
    if new_password != (confirm_password or ""):
        raise ValidationError("The new password and its confirmation do not match.")
    if len(new_password) < SELF_SERVICE_MIN_PASSWORD_LENGTH:
        raise ValidationError(f"The new password must be at least {SELF_SERVICE_MIN_PASSWORD_LENGTH} characters.")
    if new_password == current_password:
        raise ValidationError("The new password must be different from your current password.")
    with transaction(conn):
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(new_password), user_id))
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def write_owner_password_file(path: Path, username: str, password: str) -> None:
    """Rewrite the git-ignored owner-password.txt as two CRLF lines: 'Username: ...' / 'Password: ...'.

    Written to a temporary file and swapped in, so a crash cannot leave a half-written file.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write(f"Username: {username}\n")
        fh.write(f"Password: {password}\n")
    os.replace(tmp, path)
