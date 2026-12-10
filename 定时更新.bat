@echo off
rem 定时任务每 72 小时运行这个文件：和双击「更新助手.bat」做的事一样，只是跑完不停在窗口里等按键。
rem 运行记录写在 _update\auto.log，跑完会自动打开报告。
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if not exist _update mkdir _update
echo ==== %date% %time% 定时更新开始 >> _update\auto.log
python tools\assistant.py %* >> _update\auto.log 2>&1
echo ==== %date% %time% 结束，返回码 %errorlevel% >> _update\auto.log
