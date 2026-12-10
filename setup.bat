@echo off
rem Double-click for first-time setup (you will be asked to choose the owner password).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
pause
