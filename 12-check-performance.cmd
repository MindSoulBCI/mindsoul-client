@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist ".venv\Scripts\python.exe" (
  echo Run 02-setup.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" "handoff\check-performance.py"
set "performance_exit=%errorlevel%"
pause
exit /b %performance_exit%
