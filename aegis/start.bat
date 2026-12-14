@echo off
title J.A.R.V.I.S - Aegis AI Assistant
color 0B
cls

echo.
echo  ╔══════════════════════════════════════════════════════╗
echo  ║           J.A.R.V.I.S - AEGIS AI ASSISTANT          ║
echo  ║              Starting in one click...                ║
echo  ╚══════════════════════════════════════════════════════╝
echo.

:: Change to script directory
cd /d "%~dp0"

:: Check Python venv
if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Python virtual environment not found!
    echo Please run: python -m venv .venv
    pause
    exit /b 1
)

:: Kill existing server on port 8765
echo [1/4] Stopping old server instances...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8765 ^| findstr LISTENING 2^>nul') do (
    taskkill /F /PID %%a >nul 2>&1
)
timeout /t 1 /nobreak >nul

:: Start server
echo [2/4] Starting Aegis server on port 8765...
start "Aegis Server" /MIN ".venv\Scripts\python.exe" server.py

:: Wait for server to be ready
echo [3/4] Waiting for server to be ready...
set /a "attempts=0"
:waitloop
timeout /t 1 /nobreak >nul
set /a "attempts+=1"
curl -s http://127.0.0.1:8765/api/status >nul 2>&1
if errorlevel 1 (
    if %attempts% lss 15 goto waitloop
    echo [WARNING] Server may still be starting...
)

:: Open browser
echo [4/4] Opening browser...
start http://127.0.0.1:8765

echo.
echo  ╔══════════════════════════════════════════════════════╗
echo  ║  Server running at: http://127.0.0.1:8765            ║
echo  ║  Press Ctrl+C to stop the server                    ║
echo  ╚══════════════════════════════════════════════════════╝
echo.

:: Keep window open and show server output
".venv\Scripts\python.exe" server.py
pause
