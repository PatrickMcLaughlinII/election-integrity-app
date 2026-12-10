<#
.SYNOPSIS
  Stop the background app started by run.ps1 -Background (a normal, polite stop).
#>
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$pidFile = Join-Path $PSScriptRoot "instance\eia.pid"
if (-not (Test-Path $pidFile)) { Write-Host "The app does not appear to be running (no PID file)."; exit 0 }
$procId = [int](Get-Content $pidFile -Raw).Trim()
$proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
if ($proc -and $proc.ProcessName -like "python*") {
    Stop-Process -Id $procId
    Start-Sleep -Milliseconds 700
    Write-Host "Stopped the app (PID $procId)." -ForegroundColor Green
} else {
    Write-Host "No matching app process found (PID $procId); cleaning up."
}
Remove-Item $pidFile -ErrorAction SilentlyContinue
