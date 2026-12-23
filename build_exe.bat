@echo off
setlocal
title AI Computer Doctor - Build Windows executable
cd /d "%~dp0"
set "PYCMD="
where py >nul 2>nul && set "PYCMD=py -3"
if not defined PYCMD where python >nul 2>nul && set "PYCMD=python"
echo Installing the build tool (PyInstaller) into a local virtual environment...
if exist .buildenv\Scripts\activate.bat goto haveenv
if defined PYCMD %PYCMD% -m venv .buildenv >nul 2>nul
if exist .buildenv\Scripts\activate.bat goto haveenv
if exist .buildenv rmdir /s /q .buildenv
where uv >nul 2>nul || goto nopython
uv venv .buildenv --python 3.12 || goto fail
:haveenv
call .buildenv\Scripts\activate.bat
python -m pip --version >nul 2>nul && (python -m pip install --upgrade pip >nul & python -m pip install "pyinstaller>=6.0") || uv pip install "pyinstaller>=6.0"
pyinstaller --version >nul 2>nul || goto fail
echo Running tests...
python -m unittest discover -s tests -q || goto fail
echo Building...
pyinstaller --noconfirm --clean AIComputerDoctor.spec || goto fail
python -c "import aicd; print(aicd.__version__)" > dist\AIComputerDoctor\version.txt || goto fail
if not exist dist\AIComputerDoctor\recovery mkdir dist\AIComputerDoctor\recovery
copy /y tools\make_recovery_usb.ps1 dist\AIComputerDoctor\recovery\ >nul || goto fail
copy /y tools\make_usb_easy.ps1 dist\AIComputerDoctor\recovery\ >nul || goto fail
copy /y tools\start-doctor.cmd dist\AIComputerDoctor\recovery\ >nul || goto fail
copy /y "tools\MAKE USB STICK.cmd" dist\AIComputerDoctor\ >nul || goto fail
if not exist dist\AIComputerDoctor\recovery\usb mkdir dist\AIComputerDoctor\recovery\usb
copy /y tools\usb\* dist\AIComputerDoctor\recovery\usb\ >nul || goto fail
echo.
echo Build complete: dist\AIComputerDoctor\AIComputerDoctor.exe
powershell -NoProfile -Command "Compress-Archive -Path 'dist\AIComputerDoctor' -DestinationPath 'dist\AIComputerDoctor-windows.zip' -Force"
echo Portable zip:   dist\AIComputerDoctor-windows.zip
pause
exit /b 0
:nopython
echo Python was not found. Install Python 3.12 from python.org, or uv (https://docs.astral.sh/uv/), then run this again.
:fail
echo Build failed.
pause
exit /b 1
