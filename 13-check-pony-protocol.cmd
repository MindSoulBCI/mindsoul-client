@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist ".venv\Scripts\python.exe" (
  echo Run 02-setup.cmd first.
  pause
  exit /b 1
)
set "PYTHONPATH=%CD%\bci-py"
".venv\Scripts\python.exe" -m unittest discover -s bci-py\tests -p test_neuracle_*.py -v
set "pony_exit=%errorlevel%"
if "%pony_exit%"=="0" echo Parser and loopback TCP / BDF passed. Physical NSM2 is NOT tested.
pause
exit /b %pony_exit%
