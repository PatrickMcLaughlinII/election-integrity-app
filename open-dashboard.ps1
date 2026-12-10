<#
.SYNOPSIS
  Open the dashboard in Google Chrome, falling back to the default browser.
#>
param([string]$Url = "http://127.0.0.1:5000", [int]$DelaySeconds = 0)
if ($DelaySeconds -gt 0) { Start-Sleep -Seconds $DelaySeconds }
$chrome = $null
$cmd = Get-Command chrome -ErrorAction SilentlyContinue
if ($cmd) { $chrome = $cmd.Source }
if (-not $chrome) {
    foreach ($p in @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
                     "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
                     "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe")) {
        if ($p -and (Test-Path $p)) { $chrome = $p; break }
    }
}
if ($chrome) {
    Start-Process -FilePath $chrome -ArgumentList $Url
    Write-Host "Opened $Url in Google Chrome."
} else {
    Start-Process $Url
    Write-Host "Chrome not found - opened $Url in the default browser."
}
