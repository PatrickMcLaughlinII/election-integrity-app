<#
.SYNOPSIS
  Start the Election Integrity Audit dashboard (served by waitress).

.EXAMPLE
  .\run.ps1                 # run in this window; press Ctrl+C to stop
.EXAMPLE
  .\run.ps1 -Background -Open   # run hidden in the background and open Chrome
  (stop it again with .\stop.ps1)
#>
[CmdletBinding()]
param(
    [int]$Port = 5000,
    [string]$BindAddress = "127.0.0.1",
    [switch]$Background,
    [switch]$Open
)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) { Write-Host "Run setup.ps1 first." -ForegroundColor Red; exit 1 }
$url = "http://127.0.0.1:$Port"

function Test-Health {
    try { return (Invoke-RestMethod -Uri "$url/health" -TimeoutSec 3).status -eq "ok" } catch { return $false }
}

if (-not $Background) {
    if ($Open) { & (Join-Path $PSScriptRoot "open-dashboard.ps1") -Url $url -DelaySeconds 3 }
    & $venvPy -m eia serve --host $BindAddress --port $Port
    exit $LASTEXITCODE
}

if (Test-Health) {
    Write-Host "Already running at $url" -ForegroundColor Yellow
} else {
    New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot "logs") | Out-Null
    $proc = Start-Process -FilePath $venvPy -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru `
        -ArgumentList @("-m", "eia", "serve", "--host", $BindAddress, "--port", "$Port") `
        -RedirectStandardOutput (Join-Path $PSScriptRoot "logs\server.out.log") `
        -RedirectStandardError (Join-Path $PSScriptRoot "logs\server.err.log")
    $up = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-Health) { $up = $true; break }
        if ($proc.HasExited) { break }
    }
    if (-not $up) {
        Write-Host "The app did not start. See logs\server.err.log and logs\eia.log." -ForegroundColor Red
        exit 1
    }
    Write-Host "Running in the background (PID $($proc.Id)) at $url   - stop with .\stop.ps1" -ForegroundColor Green
}
if ($Open) { & (Join-Path $PSScriptRoot "open-dashboard.ps1") -Url $url }
