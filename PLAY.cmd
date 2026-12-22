@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
where python.exe >nul 2>nul
if errorlevel 1 (
    py -3 -m goose --demo
) else (
    python -m goose --demo
)
if errorlevel 1 pause
