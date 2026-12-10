"""The owner-only monitoring switch: who can flip it, what it stops, and the audit trail."""
from eia import auth
from eia.audit import run_all_audits
from eia.modules import ballots
from conftest import OWNER_PW, VIEWER_PW, login, token_from


def test_default_comes_from_settings_and_is_stored(conn, cfg):
    assert auth.monitoring_enabled(conn, cfg) is True
    assert conn.execute("SELECT value FROM app_settings WHERE key='monitoring_enabled'").fetchone()["value"] == "1"


def test_owner_can_toggle_and_it_is_logged(app, sample_conn, cfg):
    client = app.test_client()
    assert login(client, "owner", OWNER_PW).status_code == 302
    resp = client.post("/monitoring/toggle", data={"enabled": "0", "csrf_token": token_from(client, "/")})
    assert resp.status_code == 302
    assert auth.monitoring_enabled(sample_conn, cfg) is False
    log = auth.monitoring_history(sample_conn)
    assert log[0]["username"] == "owner" and log[0]["old_value"] == 1 and log[0]["new_value"] == 0 and log[0]["changed_at"]
    html = client.get("/").get_data(as_text=True)
    assert "Monitoring OFF" in html
    client.post("/monitoring/toggle", data={"enabled": "1", "csrf_token": token_from(client, "/")})
    assert auth.monitoring_enabled(sample_conn, cfg) is True
    assert len(auth.monitoring_history(sample_conn)) == 2


def test_viewer_gets_403_and_state_is_unchanged(app, sample_conn, cfg):
    client = app.test_client()
    login(client, "viewer", VIEWER_PW)
    page = client.get("/").get_data(as_text=True)
    assert "Only the owner can change this" in page          # read-only switch is visible
    resp = client.post("/monitoring/toggle", data={"enabled": "0", "csrf_token": token_from(client, "/")})
    assert resp.status_code == 403
    assert auth.monitoring_enabled(sample_conn, cfg) is True
    assert auth.monitoring_history(sample_conn) == []


def test_toggle_without_csrf_token_is_rejected(app, sample_conn, cfg):
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    assert client.post("/monitoring/toggle", data={"enabled": "0"}).status_code == 400
    assert auth.monitoring_enabled(sample_conn, cfg) is True


def test_anonymous_cannot_toggle(app):
    client = app.test_client()
    resp = client.post("/monitoring/toggle", data={"enabled": "0"})
    assert resp.status_code in (302, 400, 403)
    assert "/login" in (resp.headers.get("Location") or "/login")


def test_set_monitoring_function_itself_enforces_owner(sample_conn, cfg):
    import pytest
    viewer = sample_conn.execute("SELECT * FROM users WHERE username='viewer'").fetchone()
    with pytest.raises(PermissionError):
        auth.set_monitoring(sample_conn, cfg, False, viewer)


def test_detectors_skip_when_off(conn, cfg):
    ballots.import_ballots(conn, "ballot_id,batch_id\na,X\na,X\n")
    owner_id = auth.create_user(conn, "owner", OWNER_PW, "owner")
    owner = conn.execute("SELECT * FROM users WHERE id=?", (owner_id,)).fetchone()
    auth.set_monitoring(conn, cfg, False, owner)
    assert run_all_audits(conn, cfg) is None                       # detectors did not run
    assert conn.execute("SELECT COUNT(*) FROM flags").fetchone()[0] == 0   # records stored, no flags
    assert conn.execute("SELECT COUNT(*) FROM ballots").fetchone()[0] == 2
    auth.set_monitoring(conn, cfg, True, owner)
    assert run_all_audits(conn, cfg) is not None
    assert conn.execute("SELECT COUNT(*) FROM flags WHERE code='DUPLICATE_BALLOT_ID'").fetchone()[0] == 1


def test_imports_still_store_data_while_off_via_web(app, sample_conn, cfg):
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    client.post("/monitoring/toggle", data={"enabled": "0", "csrf_token": token_from(client, "/")})
    before = sample_conn.execute("SELECT COUNT(*) FROM flags").fetchone()[0]
    import io
    resp = client.post("/upload/ballots", data={"csrf_token": token_from(client, "/module/ballots"),
                       "file": (io.BytesIO(b"ballot_id,batch_id\nz1,Z\nz1,Z\n"), "b.csv")},
                       content_type="multipart/form-data", follow_redirects=True)
    assert resp.status_code == 200 and b"no flags were generated" in resp.data
    assert sample_conn.execute("SELECT COUNT(*) FROM ballots").fetchone()[0] == 2
    assert sample_conn.execute("SELECT COUNT(*) FROM flags").fetchone()[0] == before
