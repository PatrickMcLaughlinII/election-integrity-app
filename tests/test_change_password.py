"""Self-service 'Change password' page."""
import logging

from werkzeug.security import check_password_hash

from conftest import OWNER_PW, VIEWER_PW, login, token_from

NEW_OWNER_PW = "brand-new-owner-pw"
NEW_VIEWER_PW = "brand-new-viewer-pw"


def _post(client, current, new, confirm, token=None):
    data = {"current_password": current, "new_password": new, "confirm_password": confirm}
    if token is not None:
        data["csrf_token"] = token
    return client.post("/account/password", data=data)


def _hash(conn, username):
    return conn.execute("SELECT password_hash FROM users WHERE username = ?", (username,)).fetchone()["password_hash"]


def test_link_and_login_hint_are_visible(app):
    anon = app.test_client()
    login_page = anon.get("/login").data
    assert b"use <strong>Change password</strong> in the top bar" in login_page
    assert b'<a href="/account/password">click here to log in and go straight to Change password</a>' in login_page
    assert b"Change password" not in anon.get("/login").data.split(b"<main>")[0]   # not in the header when logged out
    client = app.test_client()
    login(client, "viewer", VIEWER_PW)
    header = client.get("/").data.split(b"<main>")[0]
    assert b"Change password" in header and b"/account/password" in header


def test_form_renders_for_logged_in_user_and_requires_login(app):
    anon = app.test_client()
    r = anon.get("/account/password")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    page = client.get("/account/password")
    assert page.status_code == 200
    for field in (b"current_password", b"new_password", b"confirm_password", b"csrf_token"):
        assert field in page.data


def test_success_owner_updates_hash_and_rewrites_file(app, sample_conn, cfg):
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    r = _post(client, OWNER_PW, NEW_OWNER_PW, NEW_OWNER_PW, token_from(client, "/account/password"))
    assert r.status_code == 302
    page = client.get("/account/password")
    assert b"Your password was changed" in page.data
    assert check_password_hash(_hash(sample_conn, "owner"), NEW_OWNER_PW)
    assert not check_password_hash(_hash(sample_conn, "owner"), OWNER_PW)
    raw = cfg.owner_password_file.read_bytes()
    assert raw == b"Username: owner\r\nPassword: " + NEW_OWNER_PW.encode() + b"\r\n"
    # still logged in
    assert client.get("/").status_code == 200
    # new password logs in, old one does not
    fresh = app.test_client()
    assert login(fresh, "owner", NEW_OWNER_PW).status_code == 302
    assert login(app.test_client(), "owner", OWNER_PW).status_code == 401


def test_mismatch_is_rejected(app, sample_conn, cfg):
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    r = _post(client, OWNER_PW, "long-enough-1", "long-enough-2", token_from(client, "/account/password"))
    assert r.status_code == 400 and b"do not match" in r.data
    assert check_password_hash(_hash(sample_conn, "owner"), OWNER_PW)
    assert not cfg.owner_password_file.exists()


def test_short_passwords_are_accepted_four_digits_and_mixed(app, sample_conn):
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    current = OWNER_PW
    for new_pw in ("4821", "a3$x", "x"):
        r = _post(client, current, new_pw, new_pw, token_from(client, "/account/password"))
        assert r.status_code == 302, new_pw
        assert check_password_hash(_hash(sample_conn, "owner"), new_pw)
        current = new_pw


def test_long_password_with_spaces_and_symbols_is_accepted(app, sample_conn):
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    new_pw = "a long pass phrase with spaces & symbols! #1"
    r = _post(client, OWNER_PW, new_pw, new_pw, token_from(client, "/account/password"))
    assert r.status_code == 302
    assert check_password_hash(_hash(sample_conn, "owner"), new_pw)


def test_empty_new_password_is_rejected(app, sample_conn):
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    r = _post(client, OWNER_PW, "", "", token_from(client, "/account/password"))
    assert r.status_code == 400 and b"Please type a new password" in r.data
    assert check_password_hash(_hash(sample_conn, "owner"), OWNER_PW)


def test_wrong_current_password_is_rejected(app, sample_conn, cfg):
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    r = _post(client, "not-the-password", NEW_OWNER_PW, NEW_OWNER_PW, token_from(client, "/account/password"))
    assert r.status_code == 400 and b"current password is not correct" in r.data
    assert check_password_hash(_hash(sample_conn, "owner"), OWNER_PW)
    assert not cfg.owner_password_file.exists()


def test_viewer_changes_own_password_without_touching_owner_file(app, sample_conn, cfg):
    cfg.owner_password_file.write_bytes(b"Username: owner\r\nPassword: keep-me\r\n")
    client = app.test_client()
    login(client, "viewer", VIEWER_PW)
    r = _post(client, VIEWER_PW, NEW_VIEWER_PW, NEW_VIEWER_PW, token_from(client, "/account/password"))
    assert r.status_code == 302
    assert check_password_hash(_hash(sample_conn, "viewer"), NEW_VIEWER_PW)
    assert check_password_hash(_hash(sample_conn, "owner"), OWNER_PW)          # owner untouched
    assert cfg.owner_password_file.read_bytes() == b"Username: owner\r\nPassword: keep-me\r\n"


def test_csrf_is_required(app, sample_conn):
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    assert _post(client, OWNER_PW, NEW_OWNER_PW, NEW_OWNER_PW).status_code == 400
    assert _post(client, OWNER_PW, NEW_OWNER_PW, NEW_OWNER_PW, "0" * 32).status_code == 400
    assert check_password_hash(_hash(sample_conn, "owner"), OWNER_PW)


def test_passwords_are_never_logged(app, caplog):
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    with caplog.at_level(logging.DEBUG):
        _post(client, OWNER_PW, NEW_OWNER_PW, NEW_OWNER_PW, token_from(client, "/account/password"))
        _post(client, "wrong", "another-new-pw", "another-new-pw", token_from(client, "/account/password"))
    for secret in (OWNER_PW, NEW_OWNER_PW, "another-new-pw"):
        assert secret not in caplog.text


def test_new_password_is_copied_to_clipboard_when_enabled(app, monkeypatch):
    from eia import clipboard
    copied = []
    monkeypatch.setattr(clipboard, "copy_text", lambda text: copied.append(text) or True)
    object.__setattr__(app.config["EIA"], "copy_password_to_clipboard", True)   # frozen dataclass
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    token = token_from(client, "/account/password")
    r = _post(client, OWNER_PW, NEW_OWNER_PW, NEW_OWNER_PW, token)
    assert r.status_code == 302
    assert copied == [NEW_OWNER_PW]
    page = client.get("/account/password").data
    assert b"on your clipboard" in page and NEW_OWNER_PW.encode() not in page


def test_clipboard_is_off_by_default_in_tests_and_failure_is_reported(app, monkeypatch):
    from eia import clipboard
    copied = []
    monkeypatch.setattr(clipboard, "copy_text", lambda text: copied.append(text) or False)
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    token = token_from(client, "/account/password")
    _post(client, OWNER_PW, NEW_OWNER_PW, NEW_OWNER_PW, token)
    assert copied == []                                   # disabled in the test config
    object.__setattr__(app.config["EIA"], "copy_password_to_clipboard", True)   # frozen dataclass
    token = token_from(client, "/account/password")
    _post(client, NEW_OWNER_PW, "another-new-pw-1", "another-new-pw-1", token)
    assert b"could not be copied" in client.get("/account/password").data


def test_copy_text_never_raises_off_windows(monkeypatch):
    from eia import clipboard
    monkeypatch.setattr(clipboard.sys, "platform", "linux")
    assert clipboard.copy_text("x") is False


def test_login_from_the_hint_link_lands_on_the_change_password_form(app):
    client = app.test_client()
    r = client.get("/account/password")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login?next=/account/password")
    token = token_from(client, "/login?next=/account/password")
    r = client.post("/login?next=/account/password", data={"username": "owner", "password": OWNER_PW, "csrf_token": token})
    assert r.status_code == 302 and r.headers["Location"].endswith("/account/password")


def test_change_password_form_discourages_browser_autofill_and_has_paste_hint(app):
    client = app.test_client()
    login(client, "owner", OWNER_PW)
    html = client.get("/account/password").get_data(as_text=True)
    assert '<form method="post" autocomplete="off">' in html
    for field in ("current_password", "new_password", "confirm_password"):
        tag = html.split(f'name="{field}"')[1].split(">")[0]
        assert 'autocomplete="new-password"' in tag
        assert "readonly" in tag and "data-unlock" in tag
    assert "Your current password is on your clipboard. Click the box and press Ctrl+V." in html
    assert html.count('type="checkbox" data-show=') == 3
    assert "change_password.js" in html
    assert client.get("/static/change_password.js").status_code == 200
