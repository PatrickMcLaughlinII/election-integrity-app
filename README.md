# Election Integrity Audit (EIA)

A beginner-friendly **audit and review** toolkit for election records. It imports records you already have, compares them, and raises **flags** where things don't line up - so a human can go and look.

> ### Important - what a flag means
> **Flags are discrepancies for human review. They are not proof of fraud, misconduct or error.** Typos, twins, nursing homes, late paperwork and deliberate rescans all create flags. Always check source records before drawing conclusions. The dashboard footer repeats this on every page.

> ### Data safety
> * This repository ships **only clearly fake, synthetic sample data** ("Sample Voter 0001", "Sample Street", ZIP 99999). Nothing in `sample_data/` is a real person.
> * **Real voter data may be governed by state law** (who may hold it, what it may be used for, how it must be stored and destroyed). Check the rules that apply to you, keep it on an encrypted disk, and **never commit it to Git**. Put real files in `data/`, `real-data/` or `private/` - those folders are in `.gitignore`. Flag text deliberately contains voter IDs and row numbers only, not names or birth dates.

## What is in the box

| # | Module | One-line summary |
|---|---|---|
| 1 | **Chain of custody** | An append-only, SHA-256 hash-chained log of every ballot-container hand-off that flags gaps, seal mismatches, out-of-order times, long delays and unsigned transfers. |
| 2 | **Voter roll audit** | Imports the roll and check-in files and flags duplicates, repeated IDs, implausible ages, missing fields, crowded addresses and check-ins not on the roll. |
| 3 | **Double-count detection** | Imports tabulated ballots and flags duplicate ballot IDs/image hashes, batches scanned twice, and totals that disagree with the manifest or custody counts. |
| 4 | **Poll-worker checklists** | Configurable opening/during/closing checklists per precinct that flag items left incomplete or completed late. |
| 5 | **Observer access log** | Append-only record of observer arrivals, departures and denials (who, where, when, reason, official, witness) that flags lock-outs and counts with nobody observing. |
| 6 | **Dashboard** | A clean web page summarising all flags by module and severity, with filters, per-module pages and CSV export. |
| 7 | **Jarvis** (owner only) | An offline status assistant that logs events, raises alerts and answers questions like "what's wrong in precinct 12?". |
| 8 | **Monitoring switch** (owner only) | One on/off switch that pauses all detectors and Jarvis while records are still stored; every flip is logged. |

Details of the design are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md); self-hosting, backups and Docker are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Quick start on Windows (step by step)

You need a Windows PC and an internet connection for the first setup.

1. **Install Python 3.11 or newer** from https://www.python.org/downloads/ . On the first installer screen tick **"Add python.exe to PATH"**.
2. **Get the project.** Either download it from GitHub (green *Code* button → *Download ZIP*, then right-click → *Extract All*) or run `git clone https://github.com/PatrickMcLaughlinII/election-integrity-app`. Open the folder in File Explorer.
3. **Run setup.** Click in the folder's address bar, type `powershell` and press Enter. Then paste:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup.ps1
   ```
   Setup creates a private Python environment, installs the pinned packages, builds the database, loads the **synthetic** sample data, and asks you to **choose the owner password** (hidden while typing, at least 10 characters). It is stored only as a hash.
   *Unattended?* Use `.\setup.ps1 -NonInteractive` - it generates a random password and saves it to `owner-password.txt` (git-ignored).
4. **Start the app.** `.\run.ps1 -Open` (or double-click **run.bat**). Chrome opens at http://127.0.0.1:5000 . Log in as **owner**.
5. **Look around.** The dashboard shows flags found in the sample data. Click a number to see those flags, or open a module page.
6. **Stop the app:** Ctrl+C in its window, or `.\stop.ps1` if you started it with `-Background`.
7. **Run the tests (optional):** `.venv\Scripts\python -m pytest`

### Using your own data
1. Start from an empty database: back up first, then run `.\setup.ps1 -SkipSample -Force` (this deletes the sample database *and all accounts*; setup then asks for a new owner password).
2. On each module page the owner can import CSVs (columns below), or type records in the forms.
3. Back up (`.\backup.ps1`) before importing real files, and keep real files in `data/` (git-ignored).

| File | Required columns | Optional columns |
|---|---|---|
| Voter roll | voter_id, first_name, last_name, dob, address | middle_name, city, zip, status, registration_date |
| Check-ins / ballot returns | voter_id, first_name, last_name | dob, checkin_time, precinct_id, method |
| Tabulated ballots | ballot_id, batch_id | scan_time, image_hash, scanner_id, scan_session |
| Manifest | batch_id, expected_count | container_id, precinct_id |
| Precincts | precinct_id | name |

Dates: `YYYY-MM-DD` or `MM/DD/YYYY`; times are **local** like `2026-11-03 20:15` (no time-zone offsets). Save from Excel as **CSV UTF-8**. See `sample_data/` for working examples. Thresholds (election date, minimum age, addresses-per-household limit, custody gap hours, observer gap minutes …) are in `config/settings.json`; checklists are in `config/checklists.json`.

## Accounts and the monitoring switch (owner only)

* **Roles.** *owner* can do everything; *viewer* can only read dashboards, flag lists and CSV exports. Create a viewer with `.venv\Scripts\python -m eia create-user alice --role viewer`.
* **The switch.** On the dashboard the **Monitoring switch** card shows ON/OFF. The owner gets a button; viewers see it read-only ("Only the owner can change this").
  * **OFF**: imports and records are still stored, but detectors do not run, no flags are generated or changed, Jarvis stops logging/alerting/answering, and every page shows a red **Monitoring OFF** banner. Existing flags stay visible but may be out of date.
  * **ON**: detectors run immediately to catch up.
* **Where it lives:** state in the database (`app_settings`), default from `config/settings.json` (`"monitoring_enabled"`). Every flip is saved to `monitoring_log` (who, when, old → new, address) and shown on the dashboard and at `/monitoring/log`.
* **Security:** the toggle is `POST /monitoring/toggle` with a CSRF token; non-owners receive **HTTP 403**; the check is repeated inside `auth.set_monitoring()`.

## Change your password

* **In the app (recommended).** Log in, then click **Change password** in the top bar (every logged-in page has it). The login page shows the same hint.
  * Fill in your current password, the new password, and the new password again. There is no length or character rule for the new password (4 digits is fine); it just must not be empty, and the two new entries must match.
  * You stay logged in afterwards and see a success message.
  * If you are the **owner**, the app also rewrites `owner-password.txt` in the app folder as `Username: <your username>` and `Password: <new password>` (Windows line endings). Viewers changing their own password never touch that file.
  * The password is never written to the logs; the log only records who changed it.
* **Offline fallback: `change-password.ps1`.** Use it if you forgot the current password. Run `powershell -ExecutionPolicy Bypass -File .\change-password.ps1`. It asks for the new password twice (hidden), updates the account whose **role is owner** (so it works even if the owner was renamed), and rewrites `owner-password.txt`. It also copies the new password to the clipboard and opens the file in Notepad.
* `owner-password.txt` is in `.gitignore`. Do not commit it or share it.

## Jarvis (owner only)

Open **Jarvis** in the menu. It shows a plain-English overview, an **event log** (imports, new alerts - each flag announced once) and an **Ask** box: try *"what's wrong in precinct 2?"*, *"summary of today"*, *"anything critical?"*, *"how are the observers doing?"*.

* **Offline and deterministic:** answers come from fixed rules and sentence templates over your stored flags. No internet needed; the same data gives the same answer.
* **Obeys the switch:** when monitoring is OFF, Jarvis logs nothing, raises no alerts and shows "Jarvis is disabled".
* **Owner only:** viewers get HTTP 403 and don't see the menu entry.
* **Optional AI wording (OFF by default).** Install the optional client (`.venv\Scripts\pip install -r requirements-optional.txt`) and set **both** `EIA_JARVIS_LLM_API_KEY` and `EIA_JARVIS_LLM_MODEL` (optionally `EIA_JARVIS_LLM_BASE_URL`) before starting the app. It uses the documented `openai` Python client (`OpenAI(...).chat.completions.create`). Only **aggregate counts** (flags per module/severity/code) are sent - never names, voter IDs, addresses, flag text or your typed question. If anything fails, you simply get the offline answer.

## Backups, health check, logs

* **Backup:** `.\backup.ps1` or `python -m eia backup` - consistent snapshot via SQLite's backup API, timestamped, newest **N** kept (`backup_keep`, default 14). Schedule with Task Scheduler (steps in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)). Backups are git-ignored.
* **Restore:** `.\restore.ps1 -Latest -Yes` (stops the app, verifies the backup, keeps your current DB aside, restores, verifies integrity and the custody hash chain).
* **Health:** `GET /health` → `{"status":"ok","version":"1.0.0","database":"ok","monitoring_enabled":true}`.
* **Logs:** `logs/eia.log` (rotating). Errors shown on screen carry a reference id you can search for there.

## Optional R report
```powershell
.venv\Scripts\python -m eia export-flags --out exports\flags.csv
Rscript reports\flag_summary.R exports\flags.csv exports
```
Writes a per-module/severity table, a text summary and a bar chart into `exports/` using base R only. (Not executed during development because R was not available in the build environment - read it before relying on it.)

## Command line
`python -m eia` followed by: `init-db`, `load-sample [--reset]`, `audit`, `export-flags`, `create-user`, `serve`, `backup`, `list-backups`, `restore <file> --yes`, `check-db`.

## Project layout
See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Tests: `pytest` (65+ tests covering every module, the owner-only switch, CSRF, 403s, Jarvis, backup/restore).

## Next steps
1. **Try the sample**, then read each flag's *details* to see what it means.
2. **Tune** `config/settings.json` (address threshold, custody gap hours, election date) and `config/checklists.json` to your jurisdiction's procedures.
3. **Check your state's rules** before loading any real voter data; keep it encrypted and out of Git.
4. **Add viewers** for colleagues (read-only), keep the owner login private.
5. **Schedule backups** and copy them off the PC.
6. **Ideas:** import custody forms from a spreadsheet, add precinct-level turnout reasonableness checks, signed (not just hashed) custody entries, a printable audit report, Active Directory/SSO login, HTTPS reverse proxy for multi-user use.

## Limits
* A hash chain shows that a log was **altered**, not by whom; protect the database file and keep backups.
* Detectors are rule-based and conservative; absence of flags is **not** proof that everything is correct.
* Login throttling and CSRF protection are included, but the app is meant for a trusted, single-organisation setup, not the open internet.
* No part of this app is designed to hide itself or resist being stopped; stop it with Ctrl+C or `stop.ps1`.

Licensed under the MIT License (see LICENSE).
