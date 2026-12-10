
"""Regression: a second tab / back button holding an older login form must not fail the CSRF check
because logging in (or out) used to wipe the CSRF token from the session."""
import re

from conftest import OWNER_PW


def _token(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([0-9a-f]+)"', html).group(1)


def test_second_login_tab_with_older_form_still_works(app):
    client = app.test_client()                      # one browser = one cookie jar, shared by its tabs
    tab_a = _token(client)
    tab_b = _token(client)                          # second tab loads the login page too
    assert tab_a == tab_b
    r1 = client.post("/login", data={"username": "owner", "password": OWNER_PW, "csrf_token": tab_a})
    assert r1.status_code == 302
    r2 = client.post("/login", data={"username": "owner", "password": OWNER_PW, "csrf_token": tab_b})
    assert r2.status_code == 302, "stale login form in a second tab was rejected by the CSRF check"


def test_csrf_token_survives_logout_and_login_again(app):
    client = app.test_client()
    tok = _token(client)
    client.post("/login", data={"username": "owner", "password": OWNER_PW, "csrf_token": tok})
    assert client.post("/logout", data={"csrf_token": tok}).status_code == 302
    # the login page shown after logout, and any older tab, still carry the same token
    again = client.post("/login", data={"username": "owner", "password": OWNER_PW, "csrf_token": tok})
    assert again.status_code == 302


def test_logout_really_logs_out(app):
    client = app.test_client()
    tok = _token(client)
    client.post("/login", data={"username": "owner", "password": OWNER_PW, "csrf_token": tok})
    client.post("/logout", data={"csrf_token": tok})
    r = client.get("/")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_forged_or_missing_token_still_rejected_and_logged(app, caplog):
    client = app.test_client()
    _token(client)
    with caplog.at_level("WARNING", logger="eia.web"):
        assert client.post("/login", data={"username": "owner", "password": OWNER_PW}).status_code == 400
        assert client.post("/login", data={"username": "owner", "password": OWNER_PW, "csrf_token": "0" * 32}).status_code == 400
    msgs = [r.getMessage() for r in caplog.records if "CSRF check rejected" in r.getMessage()]
    assert len(msgs) == 2
    assert "did not contain" in msgs[0] and "does not match" in msgs[1]
    assert OWNER_PW not in caplog.text
