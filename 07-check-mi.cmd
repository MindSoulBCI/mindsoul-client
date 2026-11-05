@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist ".venv\Scripts\python.exe" (
  echo Run 02-setup.cmd first.
  pause
  exit /b 1
)
set PYTHONPATH=%CD%\bci-py
".venv\Scripts\python.exe" -m unittest discover -s bci-py\tests -p test_mi_workbench.py -v
if errorlevel 1 (
  echo MI CHECK FAILED. See the errors above.
  pause
  exit /b 1
)
echo MI workflow and synthetic algorithm checks passed. Physical EEG accuracy is not tested.
pause
