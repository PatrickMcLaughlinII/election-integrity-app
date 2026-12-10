<#
.SYNOPSIS
  One-time setup for the Election Integrity Audit app (Windows PowerShell 5.1 or 7+).

.DESCRIPTION
  1. Finds Python 3.11+            2. Creates the .venv virtual environment
  3. Installs pinned requirements  4. Creates the database and loads SYNTHETIC sample data
  5. Creates the OWNER account (password stored only as a hash in the database)

  Owner password, in order of preference:
    -OwnerPassword "..."        (or the EIA_OWNER_PASSWORD environment variable)
    -NonInteractive             generates a random password and saves it to owner-password.txt
    (neither)                   you are prompted to type one (hidden), twice

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\setup.ps1
.EXAMPLE
  .\setup.ps1 -NonInteractive          # unattended; password goes to owner-password.txt
#>
[CmdletBinding()]
param(
    [string]$OwnerUsername = "owner",
    [string]$OwnerPassword = $env:EIA_OWNER_PASSWORD,
    [switch]$NonInteractive,
    [switch]$SkipSample,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Test-PythonCommand {
    param([string[]]$Command)
    try {
        $exe = $Command[0]
        $extra = @()
        if ($Command.Length -gt 1) { $extra = $Command[1..($Command.Length - 1)] }
        $out = & $exe @extra -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -ne 0) { return $false }
        return ([version]($out | Select-Object -First 1)) -ge [version]"3.11"
    } catch { return $false }
}

Write-Host "== Election Integrity Audit setup ==" -ForegroundColor Cyan

# 1. Python -----------------------------------------------------------------
$python = $null
foreach ($candidate in @(@("py", "-3"), @("python"), @("python3"))) {
    if (Test-PythonCommand -Command $candidate) { $python = $candidate; break }
}
if (-not $python) {
    Write-Host "Python 3.11 or newer was not found." -ForegroundColor Red
    Write-Host "Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run setup.ps1 again."
    exit 1
}
Write-Host "Using Python: $($python -join ' ')"

# 2. Virtual environment + requirements --------------------------------------
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "Creating virtual environment (.venv) ..."
    $exe = $python[0]
    $extra = @()
    if ($python.Length -gt 1) { $extra = $python[1..($python.Length - 1)] }
    & $exe @extra -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Could not create the virtual environment." }
}
Write-Host "Installing pinned requirements ..."
& $venvPy -m pip install --disable-pip-version-check --quiet --upgrade pip
& $venvPy -m pip install --disable-pip-version-check --quiet -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { throw "pip could not install the requirements (check your internet connection)." }

# 3. Database + sample data ----------------------------------------------------
$dbFile = Join-Path $PSScriptRoot "instance\eia.sqlite3"
if ((Test-Path $dbFile) -and -not $Force) {
    Write-Host "A database already exists - keeping it. (Use -Force to rebuild it from scratch.)" -ForegroundColor Yellow
    & $venvPy -m eia init-db
} elseif ($SkipSample) {
    if ($Force) { Remove-Item -Path (Join-Path $PSScriptRoot "instance\eia.sqlite3*") -Force -ErrorAction SilentlyContinue }
    & $venvPy -m eia init-db
} else {
    Write-Host "Creating the database and loading SYNTHETIC sample data ..."
    & $venvPy -m eia load-sample --reset
}
if ($LASTEXITCODE -ne 0) { throw "Database setup failed. See logs\eia.log." }

# 4. Owner account -------------------------------------------------------------
$pwFile = Join-Path $PSScriptRoot "owner-password.txt"
if ($OwnerPassword) {
    $env:EIA_OWNER_PW_TMP = $OwnerPassword
    & $venvPy -m eia create-user $OwnerUsername --role owner --password-env EIA_OWNER_PW_TMP --if-missing
    Remove-Item Env:\EIA_OWNER_PW_TMP -ErrorAction SilentlyContinue
} elseif ($NonInteractive) {
    & $venvPy -m eia create-user $OwnerUsername --role owner --generate-to $pwFile --if-missing
    if (Test-Path $pwFile) {
        # Only the current Windows user may read the generated password file.
        icacls $pwFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
        Write-Host "Owner login saved to: $pwFile  (read it, store it safely, then delete the file)" -ForegroundColor Yellow
    }
} else {
    while ($true) {
        $p1 = Read-Host "Choose the OWNER password (at least 10 characters)" -AsSecureString
        $p2 = Read-Host "Type it again" -AsSecureString
        $b1 = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($p1)
        $b2 = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($p2)
        $s1 = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b1)
        $s2 = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b2)
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b1)
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b2)
        if ($s1 -ne $s2) { Write-Host "The two entries differ - try again." -ForegroundColor Red; continue }
        if ($s1.Length -lt 10) { Write-Host "Too short - use at least 10 characters." -ForegroundColor Red; continue }
        break
    }
    $env:EIA_OWNER_PW_TMP = $s1
    & $venvPy -m eia create-user $OwnerUsername --role owner --password-env EIA_OWNER_PW_TMP --if-missing
    Remove-Item Env:\EIA_OWNER_PW_TMP -ErrorAction SilentlyContinue
}
if ($LASTEXITCODE -ne 0) { throw "Could not create the owner account." }

Write-Host ""
Write-Host "Setup complete." -ForegroundColor Green
Write-Host "Start the app:  .\run.ps1 -Open      (or double-click run.bat)"
Write-Host "Then log in at  http://127.0.0.1:5000  as '$OwnerUsername'."
