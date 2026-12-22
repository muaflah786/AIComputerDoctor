@echo off
rem Makes the AI Computer Doctor recovery USB stick (ISO always; USB stick when its letter is given).
rem Usage: build_recovery_usb.bat        or   build_recovery_usb.bat E:
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\make_recovery_usb.ps1" -Drive "%~1"
pause
