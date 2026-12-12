@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set BCI_SDK_MODE=hardware
if not exist ".venv\Scripts\python.exe" (
  echo Run 02-setup.cmd first. This script requires the source folder, not the portable EXE folder.
  pause
  exit /b 1
)
echo Close the client and vendor acquisition programs before proceeding.
pause
".venv\Scripts\python.exe" "handoff\capture-contact-raw.py"
set "capture_exit=%errorlevel%"
echo Results are in contact-diagnostics. Send the latest timestamped folder as ZIP.
pause
exit /b %capture_exit%
