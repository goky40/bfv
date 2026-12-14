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
echo [2/3] Building standalone BFV-Overlay.exe (onefile + PySide6/QtWebEngine + RapidOCR)...
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --windowed --name "BFV-Overlay" ^
    --add-data "bfv;bfv" ^
    --add-data "docs;docs" ^
    --add-data "assets;assets" ^
    --collect-data rapidocr_onnxruntime ^
    --hidden-import PySide6.QtWebEngineWidgets ^
    --hidden-import dxcam ^
    --hidden-import comtypes ^
    main.py
if errorlevel 1 (
    echo Build failed!
    pause
    exit /b 1
)
echo [3/3] Done! Output executable: dist\BFV-Overlay.exe
pause
