@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo 启动 Vest 雷达（看板 http://127.0.0.1:8765）...
call "%~dp0ensure-running.bat"
timeout /t 2 >nul
start "" http://127.0.0.1:8765/
