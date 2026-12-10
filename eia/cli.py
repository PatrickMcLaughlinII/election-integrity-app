"""Command-line interface:  python -m eia <command>

Commands
    init-db        create the database (safe to repeat)
    load-sample    load the synthetic sample data  (--reset starts from an empty database)
    audit          run all detectors now (does nothing when monitoring is OFF)
    export-flags   write all flags to a CSV file (for the optional R report)
    create-user    create an owner or viewer account
    serve          start the web app with waitress
    backup         snapshot the database now and rotate old backups
    restore        restore the database from a backup file (stop the app first)
    check-db       verify the database file and the custody hash chain
    list-backups   show the stored backups
"""
from __future__ import annotations

import argparse
import getpass
import logging
import os
import secrets
import sys
from pathlib import Path

from . import __version__, auth, backup as backup_mod
from .audit import run_all_audits
from .config import AppConfig
from .db import connect, init_db, reset_db
from .flags import flags_to_csv, query_flags
from .logging_setup import configure_logging
from .sample import load_sample
from .utils import ValidationError

log = logging.getLogger("eia.cli")


def _open(cfg: AppConfig):
    conn = connect(cfg.db_path)
    init_db(conn)
    auth.ensure_default_settings(conn, cfg)
    return conn


def cmd_init_db(args, cfg: AppConfig) -> int:
    _open(cfg).close()
    print(f"Database ready: {cfg.db_path}")
    return 0


def cmd_load_sample(args, cfg: AppConfig) -> int:
    if args.reset:
        reset_db(cfg.db_path)
    conn = _open(cfg)
    try:
        counts = load_sample(conn, cfg)
        print("Loaded synthetic sample data: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
        result = run_all_audits(conn, cfg)
        print("Monitoring is OFF - detectors did not run." if result is None
              else "Audits ran: " + ", ".join(f"{k}={v}" for k, v in result.items()))
    finally:
        conn.close()
    return 0


def cmd_audit(args, cfg: AppConfig) -> int:
    conn = _open(cfg)
    try:
        result = run_all_audits(conn, cfg)
    finally:
        conn.close()
    if result is None:
        print("Monitoring is OFF - detectors did not run. The owner can switch it on in the dashboard.")
        return 0
    for key, n in result.items():
        print(f"{key}: {n} flag(s)")
    return 0


def cmd_export(args, cfg: AppConfig) -> int:
    conn = _open(cfg)
    try:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(flags_to_csv(query_flags(conn)), encoding="utf-8", newline="")
    finally:
        conn.close()
    print(f"Wrote {out}")
    return 0


def cmd_create_user(args, cfg: AppConfig) -> int:
    conn = _open(cfg)
    try:
        if args.if_missing and auth.user_exists(conn, args.username):
            print(f"User '{args.username}' already exists - left unchanged.")
            return 0
        if args.generate_to:
            password = secrets.token_urlsafe(16)
        elif args.password_env:
            password = os.environ.get(args.password_env, "")
            if not password:
                raise ValidationError(f"Environment variable {args.password_env} is empty or not set.")
        else:
            password = getpass.getpass("Password (min %d characters): " % auth.MIN_PASSWORD_LENGTH)
            if password != getpass.getpass("Repeat password: "):
                raise ValidationError("The two passwords did not match.")
        auth.create_user(conn, args.username, password, args.role)
        if args.generate_to:
            target = Path(args.generate_to)
            target.write_text(f"username: {args.username}\npassword: {password}\n", encoding="utf-8")
            print(f"Created {args.role} '{args.username}'. Login details saved to: {target.resolve()}")
        else:
            print(f"Created {args.role} '{args.username}'.")
    finally:
        conn.close()
    return 0


def cmd_serve(args, cfg: AppConfig) -> int:
    from .web import create_app

    app = create_app(cfg)
    conn = _open(cfg)
    try:
        if not auth.has_owner(conn):
            print("No owner account exists yet. Run setup.ps1, or:  python -m eia create-user owner --role owner")
            return 1
    finally:
        conn.close()
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("Listening on %s over plain HTTP. Put a TLS reverse proxy in front (docs/DEPLOYMENT.md).", args.host)
    pid_file = cfg.db_path.parent / "eia.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    log.info("EIA %s listening on http://%s:%d (database %s)", __version__, args.host, args.port, cfg.db_path)
    print(f"Election Integrity Audit {__version__} running at http://{args.host}:{args.port}  (Ctrl+C to stop)")
    try:
        try:
            from waitress import serve
        except ImportError:
            log.warning("waitress is not installed; falling back to Flask's development server")
            app.run(host=args.host, port=args.port)
        else:
            serve(app, host=args.host, port=args.port, threads=4)
    finally:
        pid_file.unlink(missing_ok=True)
    return 0


def cmd_backup(args, cfg: AppConfig) -> int:
    target = backup_mod.create_backup(cfg.db_path, Path(args.dir) if args.dir else cfg.backup_dir,
                                      args.keep or cfg.settings.backup_keep)
    print(f"Backup written: {target}")
    return 0


def cmd_list_backups(args, cfg: AppConfig) -> int:
    files = backup_mod.list_backups(Path(args.dir) if args.dir else cfg.backup_dir)
    if not files:
        print("No backups found.")
    for f in files:
        print(f"{f.name}  {f.stat().st_size:,} bytes")
    return 0


def cmd_restore(args, cfg: AppConfig) -> int:
    if not args.yes:
        print("This REPLACES the current database. Stop the app first. Re-run with --yes to confirm.")
        return 2
    saved = backup_mod.restore_backup(Path(args.file), cfg.db_path)
    print(f"Restored {args.file}." + (f" Previous database kept as {saved}" if saved else ""))
    return 0


def cmd_check_db(args, cfg: AppConfig) -> int:
    from .modules import custody

    if not cfg.db_path.exists():
        print(f"Database not found: {cfg.db_path}")
        return 1
    ok = backup_mod.integrity_ok(cfg.db_path)
    conn = connect(cfg.db_path)
    try:
        problems = custody.verify_chain(conn)
        entries = conn.execute("SELECT COUNT(*) FROM custody_events").fetchone()[0]
    finally:
        conn.close()
    print(f"SQLite integrity check: {'OK' if ok else 'FAILED'}")
    print(f"Custody hash chain ({entries} entries): {'intact' if not problems else 'PROBLEMS'}")
    for problem in problems:
        print("  - " + problem)
    return 0 if ok and not problems else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="eia", description="Election Integrity Audit - review tool, not a verdict.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db").set_defaults(func=cmd_init_db)
    s = sub.add_parser("load-sample")
    s.add_argument("--reset", action="store_true", help="delete the database first")
    s.set_defaults(func=cmd_load_sample)
    sub.add_parser("audit").set_defaults(func=cmd_audit)
    s = sub.add_parser("export-flags")
    s.add_argument("--out", default="exports/flags.csv")
    s.set_defaults(func=cmd_export)
    s = sub.add_parser("create-user")
    s.add_argument("username")
    s.add_argument("--role", choices=auth.ROLES, default="viewer")
    s.add_argument("--password-env", help="read the password from this environment variable")
    s.add_argument("--generate-to", help="generate a random password and save it to this file")
    s.add_argument("--if-missing", action="store_true", help="do nothing if the user already exists")
    s.set_defaults(func=cmd_create_user)
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=5000)
    s.set_defaults(func=cmd_serve)
    s = sub.add_parser("backup")
    s.add_argument("--dir", help="backup folder (default: backups/)")
    s.add_argument("--keep", type=int, help="how many backups to keep (default: backup_keep in settings.json)")
    s.set_defaults(func=cmd_backup)
    s = sub.add_parser("list-backups")
    s.add_argument("--dir")
    s.set_defaults(func=cmd_list_backups)
    s = sub.add_parser("restore")
    s.add_argument("file", help="path of a backup file")
    s.add_argument("--yes", action="store_true", help="confirm the replacement")
    s.set_defaults(func=cmd_restore)
    sub.add_parser("check-db").set_defaults(func=cmd_check_db)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = AppConfig.load()
        configure_logging(cfg, console=(args.command == "serve"))
        return args.func(args, cfg)
    except ValidationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception:  # noqa: BLE001 - last-resort handler: log the traceback, show a short message
        log.exception("Unexpected error in command %s", args.command)
        print("Unexpected error - details were written to logs/eia.log", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
