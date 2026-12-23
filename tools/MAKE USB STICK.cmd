@echo off
rem Makes the recovery USB stick. Nothing is installed or downloaded. You choose the stick and confirm before it is erased.
title AI Computer Doctor - make the recovery USB stick
set "HERE=%~dp0"
if exist "%HERE%recovery\make_usb_easy.ps1" set "HERE=%HERE%recovery\"
powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%make_usb_easy.ps1"
pause
