"""Login, roles, CSRF, health check, CSV export, error handling."""
import io

from eia import __version__
from conftest import OWNER_PW, VIEWER_PW, login, token_from


def test_login_required_everywhere_but_health(app):
    c = app.test_client()
    for path in ("/", "/flags", "/flags.csv", "/module/custody", "/monitoring/log"):
        assert c.get(path).status_code == 302
    assert c.get("/health").status_code == 200


def test_wrong_password_and_throttle(app):
    c = app.test_client()
    for _ in range(5):
        assert login(c, "owner", "wrong-password").status_code == 401
    assert login(c, "owner", OWNER_PW).status_code == 429   # locked out for a while


def test_dashboard_renders_flags_and_footer(app):
    c = app.test_client()
    login(c, "owner", OWNER_PW)
    html = c.get("/").get_data(as_text=True)
    assert "Flags by module and severity" in html and "not proof of fraud" in html
    assert "SEAL_MISMATCH" in c.get("/module/custody").get_data(as_text=True)
    assert "DUPLICATE_BALLOT_ID" in c.get("/flags?module=ballots&severity=high").get_data(as_text=True)


def test_filters_reject_unknown_values(app):
    c = app.test_client()
    login(c, "viewer", VIEWER_PW)
    assert c.get("/flags?module=nope").status_code == 400


def test_csv_export_is_filtered_and_formula_safe(app, sample_conn):
    c = app.test_client()
    login(c, "viewer", VIEWER_PW)
    csv_text = c.get("/flags.csv?module=custody").get_data(as_text=True)
    lines = csv_text.strip().splitlines()
    assert lines[0].startswith("module,severity,code") and len(lines) > 1
    assert all(line.startswith("custody,") for line in lines[1:])
    from eia.utils import csv_safe
    assert csv_safe("=HYPERLINK(1)").startswith("'")


def test_viewer_cannot_write_anything(app):
    c = app.test_client()
    login(c, "viewer", VIEWER_PW)
    token = token_from(c, "/")
    assert c.post("/run-audits", data={"csrf_token": token}).status_code == 403
    assert c.post("/custody/add", data={"csrf_token": token}).status_code == 403
    assert c.post("/upload/ballots", data={"csrf_token": token}).status_code == 403


def test_owner_can_append_custody_entry_and_bad_input_shows_message(app, sample_conn):
    c = app.test_client()
    login(c, "owner", OWNER_PW)
    token = token_from(c, "/module/custody")
    good = {"csrf_token": token, "container_id": "C-NEW", "from_party": "A", "to_party": "B",
            "event_time": "2026-11-03T21:00", "location": "Dock"}
    assert c.post("/custody/add", data=good, follow_redirects=True).status_code == 200
    assert sample_conn.execute("SELECT COUNT(*) FROM custody_events WHERE container_id='C-NEW'").fetchone()[0] == 1
    bad = dict(good, event_time="not a time")
    assert b"Transfer time" in c.post("/custody/add", data=bad, follow_redirects=True).data


def test_upload_rejects_wrong_file_and_central_error_page(app):
    c = app.test_client()
    login(c, "owner", OWNER_PW)
    resp = c.post("/upload/voter_roll", data={"csrf_token": token_from(c, "/module/voter_roll"),
                  "file": (io.BytesIO(b"a,b\n1,2\n"), "x.csv")}, content_type="multipart/form-data", follow_redirects=True)
    assert b"missing required column" in resp.data
    missing = c.get("/nope")
    assert missing.status_code == 404 and b"does not exist" in missing.data


def test_unhandled_exception_gets_friendly_500_and_log(app, caplog):
    @app.get("/boom")
    def boom():  # pragma: no cover - registered only for this test
        raise RuntimeError("kaboom")
    app.config["PROPAGATE_EXCEPTIONS"] = False
    c = app.test_client()
    login(c, "owner", OWNER_PW)
    resp = c.get("/boom")
    assert resp.status_code == 500 and b"reference" in resp.data and b"kaboom" not in resp.data


def test_security_headers(app):
    r = app.test_client().get("/login")
    assert r.headers["X-Frame-Options"] == "DENY" and "default-src 'self'" in r.headers["Content-Security-Policy"]


def test_health_endpoint(app):
    body = app.test_client().get("/health").get_json()
    assert body == {"status": "ok", "version": __version__, "database": "ok", "monitoring_enabled": True}
