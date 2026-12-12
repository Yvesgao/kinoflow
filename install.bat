@echo off
chcp 65001 >nul 2>&1
title KinoFlow Setup

echo ============================================
echo   KinoFlow - One-Click Setup
echo ============================================
echo.

:: ---- 1. Check Python ----
echo [1/4] Checking Python...
python --version >nul 2>&1
if errorlevel 1 (
    echo.
    echo [X] Python not found!
    echo     Please download Python 3.10+ from:
    echo     https://www.python.org/downloads/
    echo     IMPORTANT: check "Add Python to PATH" during install.
    echo.
    pause
    exit /b 1
)
for /f "tokens=2" %%v in ('python --version 2^>^&1') do set PYVER=%%v
echo     [OK] Python %PYVER%
echo.

:: ---- 2. Install pip dependencies ----
echo [2/4] Installing Python dependencies...
pip install -r requirements.txt
if errorlevel 1 (
    echo [X] pip install failed. Check network or proxy.
    pause
    exit /b 1
)
echo     [OK] Dependencies installed.
echo.

:: ---- 3. Check FFmpeg ----
echo [3/4] Checking FFmpeg...
ffmpeg -version >nul 2>&1
if errorlevel 1 (
    echo     [!] FFmpeg not found. Trying winget...
    winget install Gyan.FFmpeg --accept-source-agreements --accept-package-agreements >nul 2>&1
    ffmpeg -version >nul 2>&1
    if errorlevel 1 (
        echo     [!] winget failed. Please install FFmpeg manually:
        echo         https://www.gyan.dev/ffmpeg/builds/
        echo         Add ffmpeg.exe to PATH, then re-run this script.
        echo.
        choice /c YN /m "Continue without FFmpeg [Y/N]"
        if errorlevel 2 (
            pause
            exit /b 1
        )
    ) else (
        echo     [OK] FFmpeg installed via winget.
    )
) else (
    echo     [OK] FFmpeg found.
)
echo.

:: ---- 4. Optional: Playwright ----
echo [4/4] Checking Playwright (optional, for Three.js animation)...
python -c "import playwright" >nul 2>&1
if errorlevel 1 (
    echo     [--] Playwright not installed (animation option B unavailable).
    echo         To enable: pip install playwright ^&^& npx playwright install chromium
) else (
    echo     [OK] Playwright found.
)
echo.

echo ============================================
echo   Setup complete!
echo.
echo   Start KinoFlow:
echo     start.bat
echo     or: python ui/server.py
echo.
echo   Then open: http://127.0.0.1:8765
echo ============================================
echo.
pause
