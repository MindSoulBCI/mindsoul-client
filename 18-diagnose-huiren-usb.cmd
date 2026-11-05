@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
echo 请先退出 MindSoul 客户端和其它占用设备串口的软件。
set "HUIREN_DIAG_PORT="
set /p "HUIREN_DIAG_PORT=慧仁创欣 USB 串口号（例如 COM5）: "
if not defined HUIREN_DIAG_PORT exit /b 1
if exist "resources\sidecars\bci-py\bci-py.exe" goto portable
if exist ".venv\Scripts\python.exe" goto source
echo 未找到便携版运行环境或源码环境，请完整解压便携包；源码包请先运行 02-setup.cmd。
pause
exit /b 1
:portable
"resources\sidecars\bci-py\bci-py.exe" huiren-diagnose --port "%HUIREN_DIAG_PORT%" --firmware eegpro_sum --rate 1000 --set-rate --seconds 10
goto finished
:source
".venv\Scripts\python.exe" "handoff\check-huiren.py" --port "%HUIREN_DIAG_PORT%" --firmware eegpro_sum --rate 1000 --set-rate --seconds 10
:finished
set "HUIREN_DIAG_EXIT=%ERRORLEVEL%"
echo 检测报告和日志位于 acceptance-results 文件夹。
pause
exit /b %HUIREN_DIAG_EXIT%
