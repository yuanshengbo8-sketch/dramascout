@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
python tools\schedule.py on --ask
if errorlevel 9009 type tools\no-python.txt
echo.
pause
