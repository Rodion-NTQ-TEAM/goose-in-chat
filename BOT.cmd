@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
where python.exe >nul 2>nul
if errorlevel 1 (
    py -3 -m goose
) else (
    python -m goose
)
if errorlevel 1 pause
