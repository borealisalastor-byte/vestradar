@echo off
chcp 65001 >nul
cd /d "%~dp0.."
if not exist "logs" mkdir "logs"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$c = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue; if (-not $c) { Start-Process -FilePath 'python' -ArgumentList '-m','vestradar','serve','--port','8765' -WindowStyle Hidden -RedirectStandardOutput 'logs\service.out.log' -RedirectStandardError 'logs\service.err.log'; Start-Sleep -Seconds 3 }"
