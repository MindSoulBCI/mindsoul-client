@echo off
cd /d "%~dp0"
set "BCI_SDK_MODE=hardware"
if not exist "resources\sidecars\bci-py\bci-py.exe" (echo Missing sidecar. Extract the complete zip. & pause & exit /b 1)
"%~dp0mindsoul.exe"
if errorlevel 1 pause
