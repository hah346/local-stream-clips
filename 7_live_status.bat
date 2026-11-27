@echo off
chcp 65001 >nul
cd /d "%~dp0"
python live_watcher.py status
python clip_factory.py status
pause
