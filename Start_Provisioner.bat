@echo off
setlocal
cd /d "%~dp0"

if not exist ".tmp" mkdir ".tmp"
if not exist ".android" mkdir ".android"

set "TEMP=%~dp0.tmp"
set "TMP=%~dp0.tmp"
set "ANDROID_USER_HOME=%~dp0.android"

python main.py %*
if errorlevel 1 (
    echo.
    echo Provisioner exited with an error. Press any key to close.
    pause >nul
)
endlocal
