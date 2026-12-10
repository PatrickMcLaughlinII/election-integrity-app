"""The Flask web application: login, dashboard, module pages, forms, health check.

Structure
---------
* create_app()        - application factory (also used by the tests)
* before_request      - login required (except /login, /health, /static), CSRF check on every POST
* decorators          - owner_required() returns HTTP 403 for non-owners
* one central error handler turns every failure into a friendly page and a log line
"""
from __future__ import annotations

import logging
import os
import secrets
import sqlite3
import time
from functools import wraps
from pathlib import Path
from typing import Callable

from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template, request,
                   session, url_for)
from werkzeug.exceptions import HTTPException

from . import __version__, DISCLAIMER, auth, clipboard, jarvis
from .audit import run_all_audits
from .config import AppConfig
from .db import connect, init_db
from .flags import MODULES, SEVERITIES, flags_to_csv, query_flags, summary_matrix
from .logging_setup import configure_logging
from .modules import ballots, checklist, custody, observers, voter_roll
from .utils import ValidationError

log = logging.getLogger("eia.web")

MODULE_BLURBS = {
    "custody": "Tamper-evident log of every hand-off of a ballot container.",
    "voter_roll": "Imports the voter roll and check-in file and looks for mismatches.",
    "ballots": "Imports tabulated ballots and looks for double counts and total mismatches.",
    "checklist": "Poll-worker opening, during-day and closing checklists.",
    "observers": "Observer arrivals, departures and any denial of access.",
}

#: kind -> (label, importer(conn, cfg, raw_bytes) -> rows, module shown afterwards)
UPLOAD_KINDS: dict[str, tuple[str, Callable, str]] = {
    "voter_roll": ("Voter roll", lambda c, cfg, raw: voter_roll.import_voter_roll(c, raw), "voter_roll"),
    "checkins": ("Check-in file", lambda c, cfg, raw: voter_roll.import_checkins(c, raw), "voter_roll"),
    "ballots": ("Tabulated ballots", lambda c, cfg, raw: ballots.import_ballots(c, raw), "ballots"),
    "manifest": ("Batch manifest", lambda c, cfg, raw: ballots.import_manifest(c, raw), "ballots"),
    "precincts": ("Precinct list", lambda c, cfg, raw: checklist.import_precincts(c, raw), "checklist"),
}

LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW_SECONDS = 300


def _secret_key(cfg: AppConfig) -> str:
    """Session-signing key: from EIA_SECRET_KEY, else a random one saved next to the database."""
    env = os.environ.get("EIA_SECRET_KEY")
    if env:
        return env
    path = cfg.db_path.parent / "secret_key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32), encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass  # Windows ignores POSIX modes; the file lives in the git-ignored instance/ folder
    return path.read_text(encoding="utf-8").strip()


def create_app(cfg: AppConfig | None = None) -> Flask:
    """Build the application. Pass a custom AppConfig in tests."""
    cfg = cfg or AppConfig.load()
    configure_logging(cfg)
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=_secret_key(cfg),
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,        # reject uploads over 10 MB
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        EIA=cfg,
    )
    app.extensions["login_failures"] = {}

    # Make sure the schema and the default monitoring state exist.
    boot = connect(cfg.db_path)
    try:
        init_db(boot)
        auth.ensure_default_settings(boot, cfg)
    finally:
        boot.close()

    # ------------------------------------------------------------------ helpers
    def db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = connect(cfg.db_path)
        return g.db

    @app.teardown_appcontext
    def close_db(_exc: BaseException | None) -> None:
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    def current_user() -> sqlite3.Row | None:
        if "user" not in g:
            uid = session.get("uid")
            g.user = db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone() if uid else None
        return g.user

    def reset_session_keeping_csrf() -> None:
        """Drop the login identity from the session but KEEP the CSRF token.

        Why: session.clear() used to throw the CSRF token away. A second tab (or the
        back button) still showing the login page then held a form with the OLD token,
        and submitting it failed with "Your form expired" (HTTP 400). The CSRF token is
        bound to this browser, not to who is logged in, so keeping it is safe; the user
        id is still removed, so logging out really logs out.
        """
        csrf = session.get("csrf")
        session.clear()
        if csrf:
            session["csrf"] = csrf

    def csrf_token() -> str:
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return session["csrf"]

    def owner_required(view: Callable) -> Callable:
        """Allow only the owner; everyone else gets HTTP 403."""
        @wraps(view)
        def wrapper(*args, **kwargs):
            user = current_user()
            if user is None or user["role"] != "owner":
                log.warning("403 on %s for %s", request.path, user["username"] if user else "anonymous")
                abort(403)
            return view(*args, **kwargs)
        return wrapper

    def refresh_flags(activity: str = "", module: str = "") -> None:
        """After data changes: log activity, then re-run detectors (skipped while monitoring is OFF)."""
        conn = db()
        if activity:
            jarvis.record_activity(conn, cfg, module, activity)
        try:
            result = run_all_audits(conn, cfg)
        except ValidationError as exc:
            flash(f"Saved, but an audit could not run: {exc}", "warning")
            return
        if result is None:
            flash("Saved. Monitoring is OFF, so no flags were generated or updated.", "warning")

    @app.context_processor
    def inject_globals() -> dict:
        user = current_user()
        return {"csrf_token": csrf_token, "user": user, "is_owner": bool(user and user["role"] == "owner"),
                "monitoring": auth.monitoring_enabled(db(), cfg), "MODULES": MODULES, "SEVERITIES": SEVERITIES,
                "DISCLAIMER": DISCLAIMER, "version": __version__}

    # --------------------------------------------------------- security hooks
    @app.before_request
    def gatekeeper():
        if request.endpoint in ("health", "static"):
            return None
        if request.method == "POST":
            sent = request.form.get("csrf_token", "")
            expected = session.get("csrf", "")
            if not sent or not expected or not secrets.compare_digest(sent, expected):
                # Log WHY (never the token values themselves) so this is diagnosable from logs/eia.log.
                if not sent:
                    reason = "the form did not contain a CSRF token"
                elif not expected:
                    reason = "the browser sent no session cookie (or the session has no CSRF token)"
                else:
                    reason = "the form's CSRF token does not match the one in the browser's session cookie"
                log.warning("CSRF check rejected POST %s: %s (logged-in user id: %s)", request.path, reason,
                            session.get("uid", "none"))
                abort(400, description="Your form expired. Go back, reload the page and try again.")
        if request.endpoint != "login" and current_user() is None:
            return redirect(url_for("login", next=request.path if request.method == "GET" else None))
        return None

    @app.after_request
    def security_headers(resp: Response) -> Response:
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
        if request.endpoint != "static":
            resp.headers["Cache-Control"] = "no-store"
        return resp

    # ------------------------------------------------------- central error handler
    @app.errorhandler(Exception)
    def handle_error(exc: Exception):
        """One place that turns every failure into a friendly page plus a log entry."""
        if isinstance(exc, ValidationError):
            return render_template("error.html", code=400, title="Please check your input", message=str(exc)), 400
        if isinstance(exc, HTTPException):
            code = exc.code or 500
            msg = {403: "Only the owner can do that.", 404: "That page does not exist.",
                   413: "That file is too large (limit 10 MB)."}.get(code, exc.description or "Something went wrong.")
            return render_template("error.html", code=code, title=exc.name, message=msg), code
        error_id = secrets.token_hex(4)
        log.exception("Unhandled error [%s] on %s %s", error_id, request.method, request.path)
        return render_template("error.html", code=500, title="Something went wrong",
                               message=f"The problem was logged (reference {error_id}). See logs/eia.log."), 500

    # ------------------------------------------------------------------ health
    @app.get("/health")
    def health():
        """Machine-readable status for monitors/Docker. Contains no personal or audit data."""
        body = {"status": "ok", "version": __version__, "database": "ok", "monitoring_enabled": None}
        code = 200
        try:
            conn = connect(cfg.db_path)
            try:
                conn.execute("SELECT 1").fetchone()
                body["monitoring_enabled"] = auth.monitoring_enabled(conn, cfg)
            finally:
                conn.close()
        except sqlite3.Error as exc:
            log.error("Health check: database error: %s", exc)
            body.update(status="error", database="error")
            code = 503
        return jsonify(body), code

    # ------------------------------------------------------------ login / logout
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            key = (request.remote_addr or "", username.lower())
            now = time.time()
            recent = [t for t in app.extensions["login_failures"].get(key, []) if now - t < LOGIN_WINDOW_SECONDS]
            if len(recent) >= LOGIN_MAX_FAILURES:
                log.warning("Login throttled for %s", username)
                return render_template("login.html", error="Too many failed attempts. Wait 5 minutes."), 429
            row = auth.authenticate(db(), username, request.form.get("password", ""))
            if row is None:
                recent.append(now)
                app.extensions["login_failures"][key] = recent
                log.warning("Failed login for %r", username[:40])
                return render_template("login.html", error="Wrong username or password."), 401
            app.extensions["login_failures"].pop(key, None)
            reset_session_keeping_csrf()
            session["uid"] = row["id"]
            log.info("Login: %s (%s)", row["username"], row["role"])
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("dashboard"))
        return render_template("login.html", error=None)

    @app.post("/logout")
    def logout():
        reset_session_keeping_csrf()
        return redirect(url_for("login"))

    # ---------------------------------------------------------------- dashboard
    @app.get("/")
    def dashboard():
        conn = db()
        top = query_flags(conn, limit=8)
        return render_template("dashboard.html", matrix=summary_matrix(conn), top=top,
                               total=sum(sum(c.values()) for c in summary_matrix(conn).values()),
                               history=auth.monitoring_history(conn, 5), chain=custody.verify_chain(conn))

    @app.get("/flags")
    def flags_page():
        module, severity, q = request.args.get("module", ""), request.args.get("severity", ""), request.args.get("q", "")
        rows = query_flags(db(), module, severity, q)
        return render_template("flags.html", rows=rows, module=module, severity=severity, q=q)

    @app.get("/flags.csv")
    def flags_csv():
        rows = query_flags(db(), request.args.get("module", ""), request.args.get("severity", ""), request.args.get("q", ""))
        return Response(flags_to_csv(rows), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=eia-flags.csv"})

    @app.get("/module/<key>")
    def module_page(key: str):
        if key not in MODULES:
            abort(404)
        conn = db()
        extra: dict = {}
        if key == "custody":
            extra = {"events": conn.execute("SELECT * FROM custody_events ORDER BY seq DESC LIMIT 50").fetchall(),
                     "problems": custody.verify_chain(conn),
                     "total_events": conn.execute("SELECT COUNT(*) FROM custody_events").fetchone()[0]}
        elif key == "voter_roll":
            extra = {"n_voters": conn.execute("SELECT COUNT(*) FROM voters").fetchone()[0],
                     "n_checkins": conn.execute("SELECT COUNT(*) FROM checkins").fetchone()[0]}
        elif key == "ballots":
            extra = {"batches": ballots.batch_summary(conn, cfg)}
        elif key == "checklist":
            lists = checklist.load_checklists(cfg.checklists_path)
            extra = {"lists": lists, "precincts": conn.execute("SELECT * FROM precincts ORDER BY precinct_id").fetchall(),
                     "progress": conn.execute("SELECT precinct_id, checklist_id, COUNT(*) AS n FROM checklist_completions "
                                              "GROUP BY precinct_id, checklist_id").fetchall()}
        elif key == "observers":
            extra = {"events": conn.execute("SELECT * FROM observer_events ORDER BY event_time DESC, id DESC LIMIT 50").fetchall(),
                     "sessions": conn.execute("SELECT * FROM count_sessions ORDER BY start_time").fetchall(),
                     "types": observers.EVENT_TYPES}
        return render_template("module.html", key=key, title=MODULES[key], blurb=MODULE_BLURBS[key],
                               rows=query_flags(conn, key, request.args.get("severity", "")),
                               severity=request.args.get("severity", ""), extra=extra,
                               uploads=[(k, v[0]) for k, v in UPLOAD_KINDS.items() if v[2] == key])

    # --------------------------------------------------------- monitoring switch
    @app.post("/monitoring/toggle")
    @owner_required
    def monitoring_toggle():
        """OWNER ONLY. Flip the monitoring switch; the flip is written to monitoring_log."""
        wanted = request.form.get("enabled") == "1"
        changed = auth.set_monitoring(db(), cfg, wanted, current_user(), request.remote_addr or "")
        if changed:
            log.warning("Monitoring switched %s by %s", "ON" if wanted else "OFF", current_user()["username"])
            if wanted:
                jarvis.record_activity(db(), cfg, "", "Monitoring switched ON by the owner")
                refresh_flags()
                flash("Monitoring is ON. Detectors ran and flags are up to date.", "success")
            else:
                flash("Monitoring is OFF. Records are still stored, but no flags are generated.", "warning")
        return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("dashboard"))

    @app.get("/monitoring/log")
    def monitoring_log_page():
        return render_template("monitoring_log.html", history=auth.monitoring_history(db(), 200))

    @app.post("/run-audits")
    @owner_required
    def run_audits_route():
        result = run_all_audits(db(), cfg)
        if result is None:
            flash("Monitoring is OFF - detectors did not run.", "warning")
        else:
            jarvis.observe_flags(db(), cfg)
            flash(f"Audits re-run: {sum(max(v, 0) for v in result.values())} flag(s).", "success")
        return redirect(url_for("dashboard"))

    # ------------------------------------------------------------- data entry
    def back_to(module: str) -> Response:
        return redirect(url_for("module_page", key=module))

    @app.post("/upload/<kind>")
    @owner_required
    def upload(kind: str):
        if kind not in UPLOAD_KINDS:
            abort(404)
        label, importer, module = UPLOAD_KINDS[kind]
        file = request.files.get("file")
        if file is None or not file.filename:
            flash("Choose a CSV file first.", "error")
            return back_to(module)
        try:
            n = importer(db(), cfg, file.read())
        except ValidationError as exc:
            flash(f"{label} was not imported: {exc}", "error")
            return back_to(module)
        flash(f"{label}: {n:,} rows imported.", "success")
        refresh_flags(f"{label} imported ({n:,} rows)", module)
        return back_to(module)

    def form_action(module: str, label: str, func: Callable[[], object]) -> Response:
        try:
            func()
        except ValidationError as exc:
            flash(str(exc), "error")
            return back_to(module)
        flash(f"{label} recorded.", "success")
        refresh_flags(f"{label} recorded", module)
        return back_to(module)

    @app.post("/custody/add")
    @owner_required
    def custody_add():
        f = request.form
        return form_action("custody", "Custody transfer", lambda: custody.add_event(
            db(), container_id=f.get("container_id", ""), from_party=f.get("from_party", ""), to_party=f.get("to_party", ""),
            event_time=f.get("event_time", ""), location=f.get("location", ""), seal_number=f.get("seal_number", ""),
            received_seal_number=f.get("received_seal_number", ""), seal_replaced=f.get("seal_replaced") == "1",
            releaser_signature=f.get("releaser_signature", ""), receiver_signature=f.get("receiver_signature", ""),
            witness_names=f.get("witness_names", ""), container_count=f.get("container_count", ""), notes=f.get("notes", "")))

    @app.post("/observers/add")
    @owner_required
    def observers_add():
        f = request.form
        return form_action("observers", "Observer event", lambda: observers.add_event(
            db(), event_time=f.get("event_time", ""), observer_name=f.get("observer_name", ""), location=f.get("location", ""),
            event_type=f.get("event_type", ""), affiliation=f.get("affiliation", ""), stated_reason=f.get("stated_reason", ""),
            official_name=f.get("official_name", ""), witness_name=f.get("witness_name", ""), notes=f.get("notes", "")))

    @app.post("/observers/session/add")
    @owner_required
    def observers_session_add():
        f = request.form
        return form_action("observers", "Count session", lambda: observers.add_count_session(
            db(), location=f.get("location", ""), start_time=f.get("start_time", ""), end_time=f.get("end_time", ""),
            description=f.get("description", "")))

    @app.post("/checklist/add")
    @owner_required
    def checklist_add():
        f = request.form
        return form_action("checklist", "Checklist item", lambda: checklist.add_completion(
            db(), cfg, precinct_id=f.get("precinct_id", ""), item_id=f.get("item_id", ""),
            worker_name=f.get("worker_name", ""), completed_at=f.get("completed_at", ""), notes=f.get("notes", "")))

    # ------------------------------------------------------- change password
    @app.route("/account/password", methods=["GET", "POST"])
    def change_password():
        """Any logged-in user can change their OWN password. CSRF is checked by gatekeeper."""
        user = current_user()
        error = None
        if request.method == "POST":
            current = request.form.get("current_password", "")
            new = request.form.get("new_password", "")
            confirm = request.form.get("confirm_password", "")
            try:
                updated = auth.change_own_password(db(), user["id"], current, new, confirm)
            except ValidationError as exc:
                log.info("Password change rejected for %s: %s", user["username"], exc)  # message has no password
                return render_template("change_password.html", error=str(exc),
                                       min_length=auth.SELF_SERVICE_MIN_PASSWORD_LENGTH), 400
            log.info("Password changed by %s (%s)", updated["username"], updated["role"])
            message = "Your password was changed. You are still logged in."
            if updated["role"] == "owner":
                try:
                    auth.write_owner_password_file(cfg.owner_password_file, updated["username"], new)
                    message += f" {cfg.owner_password_file.name} was updated too."
                except OSError as exc:
                    log.warning("Password changed but %s could not be rewritten: %s",
                                cfg.owner_password_file.name, exc.__class__.__name__)
                    message += (f" Note: {cfg.owner_password_file.name} could not be updated, so it still shows the "
                                "old password.")
            if cfg.copy_password_to_clipboard and request.remote_addr in ("127.0.0.1", "::1"):
                if clipboard.copy_text(new):
                    message += " The new password is also on your clipboard (paste it with Ctrl+V)."
                else:
                    message += " It could not be copied to the clipboard automatically."
            flash(message, "success")
            return redirect(url_for("change_password"))
        return render_template("change_password.html", error=error,
                               min_length=auth.SELF_SERVICE_MIN_PASSWORD_LENGTH)

    # ------------------------------------------------------------------ Jarvis
    @app.route("/jarvis", methods=["GET", "POST"])
    @owner_required
    def jarvis_page():
        """OWNER ONLY. Offline status assistant; disabled while monitoring is OFF."""
        conn = db()
        enabled = auth.monitoring_enabled(conn, cfg)
        reply = llm_text = None
        question = ""
        if request.method == "POST" and enabled:
            question = request.form.get("question", "")
            reply = jarvis.answer(conn, cfg, question)
            llm_text = jarvis.llm_rephrase(conn, reply.text) if reply.intent in ("overview", "today", "urgent") else None
        return render_template("jarvis.html", enabled=enabled, question=question, reply=reply, llm_text=llm_text,
                               llm_on=jarvis.llm_enabled(), summary=jarvis.overview(conn) if enabled else "",
                               events=jarvis.recent_events(conn, 30))

    return app
