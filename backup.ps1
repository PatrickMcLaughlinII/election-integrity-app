<#
.SYNOPSIS
  Take a consistent snapshot of the database (SQLite backup API) and delete old backups.

.DESCRIPTION
  Writes backups\eia-YYYYMMDD-HHMMSS-ffffff.sqlite3 and keeps the newest N files
  (default: backup_keep in config\settings.json, 14). Safe to run while the app is running.
  Schedule it daily: see docs\DEPLOYMENT.md (Windows Task Scheduler).
#>
param([int]$Keep = 0)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) { Write-Host "Run setup.ps1 first." -ForegroundColor Red; exit 1 }
$argsList = @("-m", "eia", "backup")
if ($Keep -gt 0) { $argsList += @("--keep", "$Keep") }
& $venvPy @argsList
exit $LASTEXITCODE
