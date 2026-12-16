@echo off
chcp 65001 >nul
set PYTHONUTF8=1
title Batch Generate + Upload
cd /d "%~dp0"
"%~dp0ComfyUI\python_embeded\python.exe" "%~dp0auto_gen.py" %*
echo.
pause
