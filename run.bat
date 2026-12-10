@echo off
rem Double-click to start the dashboard in this window (Ctrl+C to stop).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
pause
