@echo off
chcp 65001 >nul
cd /d "%~dp0"
title J.A.R.V.I.S. Mark XCIX
echo 正在启动 J.A.R.V.I.S. Mark XCIX 全息语音助手...
echo （短按空格瞬时打断 / 长按空格说话松开即发）
echo.
if not exist ".venv\Scripts\python.exe" (
    echo [错误] 未找到虚拟环境 .venv\Scripts\python.exe
    pause
    exit /b 1
)
".venv\Scripts\python.exe" jarvis_gui.py %*
if errorlevel 1 (
    echo.
    echo [提示] 程序异常退出，请查看上方报错信息。
    pause
)
