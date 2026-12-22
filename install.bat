@echo off
setlocal
title AI Computer Doctor - Setup
cd /d "%~dp0"
echo.
echo  AI Computer Doctor - setup
echo  ==========================
echo.
set "PYCMD="
where py >nul 2>nul && set "PYCMD=py -3"
if not defined PYCMD (
    where python >nul 2>nul && python -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul && set "PYCMD=python"
)
if not defined PYCMD (
    echo Python 3.10+ was not found.
    echo.
    choice /M "Install Python 3.12 now with winget (free, from python.org, needs internet once)"
    if errorlevel 2 goto nopython
    winget install --id Python.Python.3.12 -e --source winget --accept-package-agreements --accept-source-agreements
    if errorlevel 1 goto nopython
    set "PYCMD=py -3"
)
%PYCMD% -c "import sys, tkinter; assert sys.version_info >= (3,10)" >nul 2>nul
if errorlevel 1 (
    echo Python was found but it is older than 3.10 or lacks Tkinter.
    echo Please install Python 3.12 from https://www.python.org/downloads/ with "tcl/tk and IDLE" selected.
    pause
    exit /b 1
)
echo Python OK. AI Computer Doctor needs no additional packages.
echo.
echo Running a quick self-test...
%PYCMD% -m aicd --list >nul
if errorlevel 1 (
    echo Self-test failed. See the README.
    pause
    exit /b 1
)
echo Creating a desktop shortcut...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut([IO.Path]::Combine([Environment]::GetFolderPath('Desktop'), 'AI Computer Doctor.lnk')); $s.TargetPath = '%~dp0Start AI Computer Doctor.bat'; $s.WorkingDirectory = '%~dp0'; $s.IconLocation = '%~dp0aicd\assets\icon.ico'; $s.WindowStyle = 7; $s.Save()"
echo.
echo Done. Start the application from the desktop shortcut "AI Computer Doctor"
echo or by double-clicking "Start AI Computer Doctor.bat".
echo.
pause
exit /b 0
:nopython
echo.
echo Python is required. Download it free from https://www.python.org/downloads/
echo (tick "Add python.exe to PATH" during installation), then run install.bat again.
pause
exit /b 1
