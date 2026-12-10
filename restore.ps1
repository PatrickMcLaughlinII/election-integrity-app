<#
.SYNOPSIS
  Restore the database from a backup.

.DESCRIPTION
  1. stops the background app   2. verifies the chosen backup
  3. keeps the CURRENT database as instance\eia.sqlite3.before-restore-<time>
  4. copies the backup into place  5. runs check-db (integrity + custody hash chain)

.EXAMPLE
  .\restore.ps1                                  # lists backups, restores nothing
.EXAMPLE
  .\restore.ps1 -Latest -Yes                     # newest backup
.EXAMPLE
  .\restore.ps1 -File backups\eia-20261109-020000-123456.sqlite3 -Yes -Restart
#>
param([string]$File, [switch]$Latest, [switch]$Yes, [switch]$Restart)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) { Write-Host "Run setup.ps1 first." -ForegroundColor Red; exit 1 }

if (-not $File -and -not $Latest) {
    & $venvPy -m eia list-backups
    Write-Host "Choose one with -File <path> or use -Latest, and add -Yes to confirm."
    exit 0
}
if ($Latest) {
    $newest = Get-ChildItem -Path (Join-Path $PSScriptRoot "backups") -Filter "eia-*.sqlite3" -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
    if (-not $newest) { Write-Host "No backups found." -ForegroundColor Red; exit 1 }
    $File = $newest.FullName
}
if (-not $Yes) { Write-Host "Add -Yes to confirm restoring $File"; exit 2 }

& (Join-Path $PSScriptRoot "stop.ps1")
& $venvPy -m eia restore $File --yes
if ($LASTEXITCODE -ne 0) { Write-Host "Restore failed - nothing was changed." -ForegroundColor Red; exit 1 }
& $venvPy -m eia check-db
if ($Restart) { & (Join-Path $PSScriptRoot "run.ps1") -Background }
