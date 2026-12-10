<#
.SYNOPSIS
  Offline fallback: set a new password for the OWNER account of the Election Integrity Audit app.

.DESCRIPTION
  Use this only if you cannot use the "Change password" link in the app's top bar
  (for example you forgot the current password). It asks you to type a new password
  twice (hidden), stores only a salted hash in the database, and rewrites the
  git-ignored owner-password.txt as:
      Username: <owner username>
      Password: <new password>

  The owner is found by ROLE (role = 'owner'), not by a hard-coded username, so it
  keeps working if the owner account is renamed. If there is not exactly one owner
  account, nothing is changed.

  The new password is also copied to the clipboard and the file is opened in Notepad.
  Run:  powershell -ExecutionPolicy Bypass -File .\change-password.ps1
#>

param(
    # Only look up and print the owner-role username. Changes nothing and asks nothing.
    [switch]$FindOnly
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Read-Plain($prompt) {
    $s = Read-Host -Prompt $prompt -AsSecureString
    $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { Write-Host "Run setup.ps1 first (no .venv found)." -ForegroundColor Red; exit 1 }

# Python helper: finds the owner-role account, optionally updates its hash.
# Modes:  find    -> prints the owner username
#         update  -> sets the hash from EIA_NEW_PW, prints the owner username
# The password travels only through the environment variable and is never printed.
$pyCode = @'
import os, sqlite3, sys
from werkzeug.security import generate_password_hash
mode = sys.argv[1]
con = sqlite3.connect(r"instance/eia.sqlite3")
owners = con.execute("SELECT id, username FROM users WHERE role = 'owner' ORDER BY id").fetchall()
if len(owners) != 1:
    print("EXPECTED_ONE_OWNER:%d" % len(owners))
    sys.exit(2)
owner_id, username = owners[0]
if mode == "update":
    pw = os.environ.get("EIA_NEW_PW", "")
    if len(pw) < 8:
        print("TOO_SHORT")
        sys.exit(3)
    con.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(pw), owner_id))
    con.commit()
print(username)
'@

function Invoke-Owner([string]$mode) {
    $tmp = Join-Path $env:TEMP ("eia-owner-" + [guid]::NewGuid().ToString("N") + ".py")
    [IO.File]::WriteAllText($tmp, $pyCode, (New-Object Text.UTF8Encoding($false)))
    $prev = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { $out = & $python $tmp $mode 2>&1 | Out-String } finally { $ErrorActionPreference = $prev; Remove-Item $tmp -ErrorAction SilentlyContinue }
    return @{ Code = $LASTEXITCODE; Text = $out.Trim() }
}

$found = Invoke-Owner "find"
if ($found.Code -ne 0) {
    Write-Host "Could not identify exactly one owner account ($($found.Text)). Nothing was changed." -ForegroundColor Red
    exit 1
}
$ownerName = $found.Text
if ($FindOnly) {
    Write-Host "Owner account (role = owner): $ownerName"
    exit 0
}
Write-Host "Change the password for the owner account: $ownerName" -ForegroundColor Cyan

while ($true) {
    $p1 = Read-Plain "New password (at least 8 characters)"
    if ($p1.Length -lt 8) { Write-Host "Too short, try again." -ForegroundColor Yellow; continue }
    $p2 = Read-Plain "Type it again to confirm"
    if ($p1 -ne $p2) { Write-Host "They didn't match, try again." -ForegroundColor Yellow; continue }
    break
}

$env:EIA_NEW_PW = $p1
try {
    $res = Invoke-Owner "update"
    if ($res.Code -ne 0) { throw "Could not update the app login ($($res.Text))." }
    $ownerName = $res.Text
} finally {
    Remove-Item Env:EIA_NEW_PW -ErrorAction SilentlyContinue
}

# Rewrite owner-password.txt (UTF-8 without BOM, Windows CRLF line endings).
$lines = "Username: $ownerName`r`nPassword: $p1`r`n"
[IO.File]::WriteAllText((Join-Path $PSScriptRoot "owner-password.txt"), $lines, (New-Object Text.UTF8Encoding($false)))

$p1 | Set-Clipboard
Write-Host "Done. The new password is saved, copied to your clipboard, and written to owner-password.txt." -ForegroundColor Green
Start-Process notepad.exe -ArgumentList "`"$PSScriptRoot\owner-password.txt`""
Read-Host "Press Enter to close"
