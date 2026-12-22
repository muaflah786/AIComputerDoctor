@echo off
rem Opens AI Computer Doctor from this USB stick. It changes nothing by itself.
title AI Computer Doctor
if exist "%~dp0AIComputerDoctor\AIComputerDoctor.exe" (
  start "" "%~dp0AIComputerDoctor\AIComputerDoctor.exe"
  exit /b 0
)
echo The AIComputerDoctor folder was not found next to this file.
echo Read START-HERE.txt on this USB stick.
pause
