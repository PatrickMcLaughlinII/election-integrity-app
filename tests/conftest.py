"""Shared fixtures. Every test gets its own throw-away database folder."""
from __future__ import annotations

import re

import pytest

from eia import auth
from eia.audit import run_all_audits
from eia.config import BASE_DIR, AppConfig, Settings
from eia.db import connect, init_db
from eia.sample import load_sample
from eia.web import create_app

OWNER_PW = "owner-password-123"
VIEWER_PW = "viewer-password-123"


@pytest.fixture()
def cfg(tmp_path, monkeypatch) -> AppConfig:
    monkeypatch.setenv("EIA_SECRET_KEY", "test-secret")
    return AppConfig(db_path=tmp_path / "data" / "eia.sqlite3", checklists_path=BASE_DIR / "config" / "checklists.json",
                     backup_dir=tmp_path / "backups", log_dir=tmp_path / "logs",
                     owner_password_file=tmp_path / "owner-password.txt", copy_password_to_clipboard=False,
                     settings=Settings())


@pytest.fixture()
def conn(cfg):
    c = connect(cfg.db_path)
    init_db(c)
    auth.ensure_default_settings(c, cfg)
    yield c
    c.close()


@pytest.fixture()
def sample_conn(conn, cfg):
    """A database with the synthetic sample data loaded and audited."""
    load_sample(conn, cfg)
    run_all_audits(conn, cfg)
    return conn


@pytest.fixture()
def app(cfg, sample_conn):
    auth.create_user(sample_conn, "owner", OWNER_PW, "owner")
    auth.create_user(sample_conn, "viewer", VIEWER_PW, "viewer")
    application = create_app(cfg)
    application.config["TESTING"] = True
    return application


def login(client, username: str, password: str):
    """Log in through the real form (fetching the CSRF token first)."""
    page = client.get("/login")
    token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', page.get_data(as_text=True)).group(1)
    return client.post("/login", data={"username": username, "password": password, "csrf_token": token})


def token_from(client, path: str) -> str:
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([0-9a-f]+)"', html).group(1)


def flag_codes(conn, module: str) -> set[str]:
    return {r["code"] for r in conn.execute("SELECT code FROM flags WHERE module = ?", (module,))}
