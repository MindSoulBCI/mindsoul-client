@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo Run 02-setup.cmd first. & pause & exit /b 1)
set "PYTHONPATH=%~dp0bci-py"
".venv\Scripts\python.exe" -m unittest discover -s bci-py\tests -p "test_replay*.py" -v
pause
