# Architecture

> **Review tool, not a verdict.** Every flag is a discrepancy for human review. A flag is not proof of fraud, misconduct or error.

## Overview

```
 CSV files / forms ──► import & validation ──► SQLite (stdlib sqlite3)
                                                   │
        ┌──────────────┬───────────────┬───────────┴───┬──────────────┐
   custody.py     voter_roll.py    ballots.py      checklist.py    observers.py      ← detectors: audit(conn, cfg) -> [Flag]
        └──────────────┴───────────────┴───────────────┴──────────────┘
                                   │  run_all_audits()  (skipped entirely when monitoring is OFF)
                                   ▼
                       flags table ──► Jarvis (events, alerts, Q&A) ──► Flask dashboard (waitress)
                                   └──► CSV export ──► reports/flag_summary.R
```

* **Python 3.11+, Flask 3, SQLite (standard library), waitress** as the production WSGI server. No ORM: SQL is short, parameterised and readable.
* **Detectors are pure functions of the database.** They never write to the data tables, only return `Flag` objects. `audit.run_all_audits()` replaces the stored flags per module.
* **Imports store raw text.** Bad cells are *flagged*, not rejected, so a messy file still gets reviewed. Wrong-shaped files (missing columns) are rejected with a plain message.

## File structure

```
election-integrity-app/
├── README.md                  setup / run / next steps
├── requirements.txt           pinned runtime packages        requirements-dev.txt  (+ pytest)
├── requirements-optional.txt  optional 'openai' client for Jarvis wording (off by default)
├── setup.ps1 / setup.bat      venv + install + database + sample data + OWNER account
├── run.ps1 / run.bat          start (foreground, or -Background -Open)
├── stop.ps1                   stop the background app
├── backup.ps1 / restore.ps1   SQLite backups with rotation / tested restore
├── open-dashboard.ps1         open Chrome (falls back to default browser)
├── Dockerfile, docker-compose.yml, docker-entrypoint.sh     optional container
├── config/
│   ├── settings.json          thresholds, election date, monitoring default, backup_keep
│   └── checklists.json        poll-worker checklists (edit freely)
├── eia/
│   ├── cli.py, __main__.py    python -m eia <command>
│   ├── web.py                 Flask app factory, routes, auth hooks, central error handler, /health
│   ├── auth.py                users (owner/viewer), monitoring switch + audit trail
│   ├── audit.py               runs all detectors (honours the switch)
│   ├── jarvis.py              status assistant (offline rules + optional LLM wording)
│   ├── flags.py               Flag model, queries, CSV export
│   ├── backup.py              sqlite3 backup API, rotation, restore
│   ├── db.py, schema.sql      connection helpers, tables, append-only triggers
│   ├── config.py, utils.py, logging_setup.py, sample.py
│   ├── modules/               custody, voter_roll, ballots, checklist, observers
│   ├── templates/, static/    dashboard UI (no JavaScript, no external resources)
├── sample_data/               100% synthetic CSVs ("Sample Voter 0001"…)
├── scripts/generate_sample_data.py
├── reports/flag_summary.R     optional R summary of exported flags (base R only)
├── tests/                     pytest suite
└── docs/                      ARCHITECTURE.md, DEPLOYMENT.md
```

## Modules

| Module | Data | Flags (examples) |
|---|---|---|
| **Chain of custody** | append-only, SHA-256 **hash-chained** log of container hand-offs | CHAIN_TAMPERED, CUSTODY_GAP, SEAL_MISMATCH, SEAL_CHANGED, TIME_ORDER_VIOLATION, CUSTODY_TIME_GAP, UNSIGNED_TRANSFER, NO_CUSTODY_RECORD |
| **Voter roll** | roll CSV + check-in CSV | DUPLICATE_VOTER_ID, DUPLICATE_REGISTRATION, IMPLAUSIBLE_AGE, MISSING_FIELD, SHARED_ADDRESS, CHECKIN_NOT_ON_ROLL, DUPLICATE_CHECKIN |
| **Ballot tabulation** | tabulated ballots + manifest | DUPLICATE_BALLOT_ID, DUPLICATE_IMAGE_HASH, BATCH_RESCANNED, COUNT_MISMATCH_MANIFEST, COUNT_CHANGED_IN_CUSTODY |
| **Checklists** | JSON definitions + completions | ITEM_INCOMPLETE, ITEM_LATE, CHECKLIST_NOT_STARTED |
| **Observer access** | append-only observer log + count sessions | ACCESS_DENIED, VIEWING_RESTRICTED, DENIAL_UNDOCUMENTED, NO_OBSERVER_PRESENT |

### Tamper evidence (custody)
Each row stores `prev_hash` and `entry_hash = SHA-256(prev_hash | canonical JSON of the row)`. SQLite triggers refuse UPDATE/DELETE. If someone bypasses the triggers by editing the file directly, `verify_chain()` recomputes every hash and the dashboard shows a critical **CHAIN_TAMPERED** flag. (A hash chain proves *alteration*, not *who* altered it; protect the file and keep backups.)

## Accounts and the monitoring switch
* Roles: **owner** (everything) and **viewer** (read-only). Passwords are salted hashes (`werkzeug.security`). Login is rate-limited (5 failures / 5 min).
* **Monitoring switch** — state in `app_settings.monitoring_enabled` (default from `config/settings.json`). Only the owner can flip it: route `POST /monitoring/toggle` → `web.monitoring_toggle()` → `auth.set_monitoring()` (re-checks the role; returns HTTP 403 otherwise). Every flip is written to `monitoring_log` (who, when, old, new, IP) in the same transaction; the table is append-only.
* When OFF: imports and records are stored, but `run_all_audits()` returns immediately (no flags created or changed), Jarvis logs/alerts/answers nothing, and every page shows a red **Monitoring OFF** banner.
* Security: CSRF token on every POST, parameterised SQL, Jinja auto-escaping, strict Content-Security-Policy (no inline scripts), `HttpOnly`/`SameSite=Lax` cookies, CSV-formula neutralising on export, 10 MB upload limit, binds to 127.0.0.1 by default.

## Jarvis
Owner-only page `/jarvis`. `jarvis.observe_flags()` turns newly appeared flags into `jarvis_events` (critical/high → *alert*; others → *flag*; each announced once via a fingerprint), `record_activity()` logs imports/entries, and `answer()` replies to questions using fixed rules and templates (offline, deterministic). Optional LLM wording is off unless `EIA_JARVIS_LLM_API_KEY` and `EIA_JARVIS_LLM_MODEL` are set, and receives only `aggregate_payload()` (counts per module/severity/code) — never names, IDs, addresses, flag text or the typed question.

## Reliability
* `logging_setup.py`: rotating `logs/eia.log` (1 MB × 5). No passwords or voter personal details are logged.
* `web.handle_error()`: one central handler — validation problems → friendly 400 page, HTTP errors → matching page, anything else → logged with a reference id and a generic 500 page.
* `GET /health`: JSON `{status, version, database, monitoring_enabled}` (HTTP 503 if the database is unreachable). Contains no audit data.
* `backup.py`: online backup API, integrity check, rotation, restore with pre-restore copy.
* Standard start/stop only (`run.ps1` / `stop.ps1`). Nothing in this project hides itself, restarts itself or resists being shut down.

## Extending
Add a detector: write `audit(conn, cfg) -> list[Flag]` in `eia/modules/`, register it in `eia/audit.AUDITS` and `eia/flags.MODULES`, add a template under `templates/modules/`, and tests.
