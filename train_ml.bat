@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" train_ml.py %*
pause
