@echo off
chcp 65001 >nul 2>&1
title bili2text-new - 多来源文案提取
cd /d "%~dp0"

echo ========================================
echo   bili2text-new - B站 / 公众号 / 抖音文案提取
echo ========================================
echo.

REM 检查虚拟环境
if not exist ".env\Scripts\python.exe" (
    echo [错误] 未找到虚拟环境，请先运行以下命令创建：
    echo   python -m venv .env
    echo   .env\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

REM 默认启动本地网页工作台；start.bat cli 可进入原命令行模式
if /I "%~1"=="cli" (
    .env\Scripts\python.exe main.py
) else (
    .env\Scripts\python.exe web_app.py
)

if errorlevel 1 (
    echo.
    echo [提示] 程序运行出错
)

echo.
pause
