@echo off
chcp 65001 >nul
cd /d "%~dp0.."

echo [1/3] PyInstaller 설치 확인
python -m pip install --quiet pyinstaller || goto :err

echo [2/3] 뷰어 전용 exe 빌드 (수 분 소요)
python -m PyInstaller build_exe\CamTrapViewer.spec --noconfirm || goto :err

echo [3/3] config.yaml 을 exe 옆에 복사
copy /Y config.yaml dist\CamTrapViewer\config.yaml >nul

echo.
echo 완료: dist\CamTrapViewer\CamTrapViewer.exe
echo config.yaml 의 base_dir 를 결과 폴더로 바꾼 뒤 exe 를 실행하세요.
pause
exit /b 0

:err
echo.
echo [ERROR] 빌드 실패. 위 메시지를 확인하세요.
pause
exit /b 1
