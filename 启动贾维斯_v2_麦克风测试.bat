@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Jarvis v2 悬浮球（麦克风实时反应测试）
echo [Jarvis UI v2] 正在启动悬浮球（已自动开启麦克风实时反应测试）...
echo 提示：现在对着麦克风说话即可看到球内波纹与核心脉动，双击球展开指令台可开关测试。
echo.
if not exist ".venv\Scripts\python.exe" (
    echo [错误] 未找到虚拟环境 .venv\Scripts\python.exe
    pause
    exit /b 1
)
".venv\Scripts\python.exe" jarvis_gui.py --v2 --mic-test %*
if errorlevel 1 (
    echo.
    echo [提示] 程序异常退出，请查看上方报错信息。
    pause
)
