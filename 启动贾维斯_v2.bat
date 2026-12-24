@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [Jarvis UI v2] 正在启动三层透明悬浮球 + 指令台...
".venv\Scripts\python.exe" -m jarvis --v2
if errorlevel 1 pause
