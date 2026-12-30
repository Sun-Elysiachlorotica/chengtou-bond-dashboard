@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 城投债看板 - 一键更新服务

set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"

echo.
echo   城投债看板 - 一键更新服务
echo   ----------------------------------------
echo   启动后浏览器会自动打开看板
echo   在看板右上角点击【一键更新】即可抓取全部品种
echo   关闭此窗口即停止服务
echo.

"%PY%" -u scripts\update_server.py

echo.
echo   服务已停止。
pause
