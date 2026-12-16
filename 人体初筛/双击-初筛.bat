@echo off
chcp 936 >nul
title 人体姿态初筛
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
"%~dp0..\ComfyUI\python_embeded\python.exe" "%~dp0pose_screen.py" %*
echo.
if exist "%~dp0结果" start "" "%~dp0结果"
pause