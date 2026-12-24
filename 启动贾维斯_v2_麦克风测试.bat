@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [Jarvis UI v2] 正在启动悬浮球（已开启麦克风实时反应测试）...
".venv\Scripts\python.exe" -m jarvis --v2 --mic-test
if errorlevel 1 pause
