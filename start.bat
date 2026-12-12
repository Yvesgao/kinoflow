@echo off
chcp 65001 >nul 2>&1
title KinoFlow

echo ============================================
echo   KinoFlow - Starting...
echo ============================================
echo.

:: Check Python first
python --version >nul 2>&1
if errorlevel 1 (
    echo [X] Python not found! Run install.bat first.
    pause
    exit /b 1
)

echo Starting server...
echo Open browser: http://127.0.0.1:8765
echo Press Ctrl+C to stop.
echo.

python ui/server.py
pause
