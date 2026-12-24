@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Jarvis v2 悬浮球 + 指令台
echo [Jarvis UI v2] 正在启动三层透明悬浮球 + 指令台...
echo 提示：单击悬浮球切倾听，双击悬浮球展开指令台，长按500ms或按 Ctrl+Alt+Q 急停。
echo.
if not exist ".venv\Scripts\python.exe" (
    echo [错误] 未找到虚拟环境 .venv\Scripts\python.exe
    pause
    exit /b 1
)
".venv\Scripts\python.exe" jarvis_gui.py --v2 %*
if errorlevel 1 (
    echo.
    echo [提示] 程序异常退出，请查看上方报错信息。
    pause
)
