@echo off
REM AI Computer Doctor launcher
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
    start "" pyw -3 "%~dp0run.pyw" %*
    exit /b 0
)
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0run.pyw" %*
    exit /b 0
)
echo Python 3.10 or newer is required. Run install.bat first.
pause
