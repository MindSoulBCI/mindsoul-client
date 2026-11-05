@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist ".venv\Scripts\python.exe" (
  echo Run 02-setup.cmd first.
  pause
  exit /b 1
)
set PYTHONPATH=%CD%\bci-py
".venv\Scripts\python.exe" -m unittest discover -s bci-py\tests -p test_local_ssvep.py -v
if errorlevel 1 (
  echo SSVEP CHECK FAILED. See the errors above.
  pause
  exit /b 1
)
echo Project1 SSVEP synthetic and resource checks passed. Physical EEG is not tested.
pause
