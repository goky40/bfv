@echo off
cd /d "%~dp0"

set "DEBUG_MODE=0"
for %%A in (%*) do (
    if /I "%%~A"=="--debug" set "DEBUG_MODE=1"
    if /I "%%~A"=="--console" set "DEBUG_MODE=1"
)

if "%DEBUG_MODE%"=="1" (
    echo Starting Blox Fruits Live Value Overlay [DEBUG CONSOLE]...
    ".venv\Scripts\python.exe" live_runner.py %*
    if errorlevel 1 pause
) else (
    start "" ".venv\Scripts\pythonw.exe" live_runner.py %*
)
