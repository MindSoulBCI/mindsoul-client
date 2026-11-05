@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist ".venv\Scripts\python.exe" (
  echo Run 02-setup.cmd first.
  pause
  exit /b 1
)
set "PYTHONPATH=%CD%\bci-py"
".venv\Scripts\python.exe" -m unittest discover -s bci-py\tests -p test_contact_timeout.py -v
set "contact_exit=%errorlevel%"
if "%contact_exit%"=="0" echo Contact timeout regression passed. Physical device is NOT tested.
pause
exit /b %contact_exit%
