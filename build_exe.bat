@echo off
title BFV — Build Standalone Windows EXE
cd /d "%~dp0"
echo [1/3] Checking PyInstaller in .venv...
.venv\Scripts\python.exe -m pip install --upgrade pyinstaller
if errorlevel 1 (
    echo Failed to install PyInstaller.
    pause
    exit /b 1
)
echo [2/3] Building BFV-Overlay.exe (onedir bundle for fast startup + PySide6/QtWebEngine)...
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --windowed --name "BFV-Overlay" ^
    --add-data "bfv;bfv" ^
    --add-data "docs;docs" ^
    --add-data "assets;assets" ^
    --hidden-import PySide6.QtWebEngineWidgets ^
    main.py
if errorlevel 1 (
    echo Build failed!
    pause
    exit /b 1
)
echo [3/3] Done! Output folder: dist\BFV-Overlay\BFV-Overlay.exe
pause
