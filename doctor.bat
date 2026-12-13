@echo off
title BFV Health Doctor
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" doctor.py --fix
) else (
    python doctor.py --fix
)
echo.
pause
