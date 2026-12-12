@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo Run 02-setup.cmd first. & pause & exit /b 1)
".venv\Scripts\python.exe" "handoff\check-recording.py"
pause
