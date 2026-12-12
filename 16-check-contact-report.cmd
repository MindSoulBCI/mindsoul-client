@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist ".venv\Scripts\python.exe" (
  echo Run 02-setup.cmd first.
  pause
  exit /b 1
)
set "PYTHONPATH=%CD%\bci-py"
".venv\Scripts\python.exe" -m unittest discover -s bci-py\tests -p test_contact_nested_report.py -v
set "report_exit=%errorlevel%"
echo These checks use test fixtures, not a physical device.
pause
exit /b %report_exit%
