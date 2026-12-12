@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" "handoff\check-huiren.py" --list
pause
