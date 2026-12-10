@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
python tools\schedule.py off
if errorlevel 9009 echo 没有找到 Python，请先安装 Python 3。
echo.
pause
