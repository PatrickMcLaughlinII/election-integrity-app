# Deployment (self-hosted)

This guide makes the app reproducible on a Windows PC (recommended path) or in Docker (optional).
The app is designed to run on **one computer, reachable only from that computer** (`127.0.0.1`).

## 1. Windows (recommended)

| Step | Command (PowerShell, in the project folder) |
|---|---|
| Install Python 3.11+ | https://www.python.org/downloads/ - tick **Add python.exe to PATH** |
| First-time setup | `powershell -ExecutionPolicy Bypass -File .\setup.ps1` (asks for the owner password) |
| Unattended setup | `.\setup.ps1 -NonInteractive` → random owner password saved to `owner-password.txt` (git-ignored, readable only by you) |
| Run in a window | `.\run.ps1` (Ctrl+C stops it) |
| Run in the background and open Chrome | `.\run.ps1 -Background -Open` |
| Stop the background app | `.\stop.ps1` |
| Health check | open http://127.0.0.1:5000/health |

### What gets installed
* A private virtual environment in `.venv` with the **pinned** packages from `requirements.txt` (Flask 3.1.3, Werkzeug 3.1.9, Jinja2 3.1.6, waitress 3.0.2, …). Pinned versions make the install identical every time. To upgrade: change the pins, run `pytest`, commit.
* **waitress** is the production WSGI server (works on Windows, unlike gunicorn). `python -m eia serve` uses it automatically.

### Where things live
| Path | Contents | In Git? |
|---|---|---|
| `instance/eia.sqlite3` | the database (WAL mode) | no |
| `instance/secret_key` | session-signing key (auto-created) | no |
| `instance/eia.pid` | process id of the running app | no |
| `backups/` | timestamped backups | no |
| `logs/eia.log` (+ `.1`–`.5`) | rotating application log (1 MB each) | no |
| `logs/server.*.log` | console output of the background process | no |

Environment variables (all optional): `EIA_DB`, `EIA_BACKUP_DIR`, `EIA_LOG_DIR`, `EIA_SETTINGS`, `EIA_CHECKLISTS`, `EIA_SECRET_KEY`.

### Accounts
* Owner: created by `setup.ps1`. Extra viewer (read-only): `.venv\Scripts\python -m eia create-user alice --role viewer` (prompts for a password).
* Lost the owner password? Stop the app, then `python -m eia create-user newowner --role owner` creates another owner.

## 2. Backups

The app uses SQLite's **online backup API** (`sqlite3.Connection.backup`), so a backup is a consistent snapshot even while people are using the dashboard. Each backup is integrity-checked; the newest **N** are kept (default 14, set `backup_keep` in `config/settings.json` or pass `-Keep 30`).

```powershell
.\backup.ps1            # one backup now  -> backups\eia-YYYYMMDD-HHMMSS-ffffff.sqlite3
.\backup.ps1 -Keep 30   # keep the newest 30
.venv\Scripts\python -m eia list-backups
```

### Schedule it with Windows Task Scheduler (daily at 02:00)
Command line (run PowerShell as yourself; adjust the path):

```powershell
$script = "C:\Users\patri\Desktop\Projects\election-integrity-app\backup.ps1"
schtasks /Create /SC DAILY /ST 02:00 /TN "EIA Backup" /TR "powershell -NoProfile -ExecutionPolicy Bypass -File `"$script`""
schtasks /Run /TN "EIA Backup"      # test it now
schtasks /Delete /TN "EIA Backup" /F   # remove it later
```

Or the clicks: **Task Scheduler → Create Basic Task** → name *EIA Backup* → **Daily** 02:00 → **Start a program** → Program: `powershell.exe` → Arguments: `-NoProfile -ExecutionPolicy Bypass -File "C:\...\election-integrity-app\backup.ps1"` → Finish. In the task's properties tick *Run whether user is logged on or not* only if the PC is on at 02:00 ("Run task as soon as possible after a scheduled start is missed" is also useful).

**Also copy `backups/` off this PC regularly** (external drive or encrypted cloud folder). A backup next to the database does not protect against a dead disk.

### Restore (tested procedure)
1. `.\restore.ps1` — lists the available backups (changes nothing).
2. `.\restore.ps1 -Latest -Yes` — or `-File backups\eia-….sqlite3 -Yes`. Add `-Restart` to start the app again.
3. The script stops the app, **verifies** the backup, keeps your current database as `instance\eia.sqlite3.before-restore-<time>` (so a wrong restore can be undone), copies the backup into place and runs `python -m eia check-db` (SQLite integrity check + custody hash-chain verification).
4. Log in and confirm the dashboard.

The round trip (backup → damage → restore → hash chain still verifies) is covered by `tests/test_backup.py`.

## 3. Shutdown behaviour
Standard and polite: Ctrl+C in the window, or `.\stop.ps1` for the background process. Nothing in this project restarts itself, hides from Task Manager or resists being stopped. If you want it to start at logon, add a Task Scheduler task that runs `run.ps1 -Background` — and delete the task to stop that.

## 4. Docker (optional)

```bash
set EIA_OWNER_PASSWORD=choose-a-long-password      # PowerShell: $env:EIA_OWNER_PASSWORD = "..."
docker compose up -d --build
# open http://127.0.0.1:5000
docker compose exec eia python -m eia backup       # backups land in the volume at /data/backups
```
* Data, backups, logs and the secret key live in the `eia-data` volume (`/data`).
* If `EIA_OWNER_PASSWORD` is empty, a random password is written to `/data/owner-password.txt` inside the volume.
* The image runs as a non-root user and has a `HEALTHCHECK` on `/health`.
* The Docker files were written to the documented Docker/Compose syntax but have **not been run** in the environment that built this project; build once and check `docker compose ps` shows *healthy*.

## 5. Exposing it beyond this PC
Don't, unless necessary. If you must: bind `--host 0.0.0.0` **behind a TLS reverse proxy** (Caddy, nginx, IIS ARR) with HTTPS, put it on a private network/VPN, create viewers instead of sharing the owner login, and keep the PC patched. The app speaks plain HTTP itself and logs a warning when bound to a non-loopback address.

## 6. Health check
`GET /health` (no login needed, no audit data returned):
```json
{"status": "ok", "version": "1.0.0", "database": "ok", "monitoring_enabled": true}
```
HTTP 200 when healthy; HTTP 503 with `"status": "error"` if the database cannot be opened.

## 7. Troubleshooting
* **"running scripts is disabled"** → use `powershell -ExecutionPolicy Bypass -File .\setup.ps1` or the `.bat` files.
* **Port already in use** → `.\run.ps1 -Port 5050`.
* **Blank page / errors** → `logs\eia.log` (each unexpected error has a reference id shown on screen).
* **Chrome not found** → the dashboard opens in your default browser instead.
