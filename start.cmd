@echo off
chcp 65001 >nul
cd /d "%~dp0"
uv run python -W ignore -m meeting_recorder record
echo.
pause
