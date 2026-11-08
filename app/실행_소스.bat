@echo off
chcp 65001 >nul
cd /d "%~dp0"
title CamTrap Review - 소스 실행 (exe 아님)

echo 국립공원 꾸러미를 소스로 실행합니다. (exe 재빌드 없이 최신 코드)
echo 끝내려면 이 창에서 Ctrl+C 또는 창 닫기.
echo.

where py >nul 2>nul
if errorlevel 1 goto :nopy
py -3 run.py %*
goto :end

:nopy
python run.py %*

:end
echo.
pause
