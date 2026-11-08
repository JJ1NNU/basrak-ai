@echo off
chcp 65001 >nul
cd /d "%~dp0.."
rem CamTrap 설치 파일 만들기 — 만드는 PC(파이썬이 있는 PC)에서 한 번. 조사원 PC에는 결과 파일 하나만 보낸다.

echo [1/4] 패키지 확인 (판독 패키지는 필요 없음)
python -m pip install --quiet pyinstaller fastapi "uvicorn[standard]" PyYAML pydantic python-multipart opencv-python-headless numpy pillow openpyxl || goto :err

echo [2/4] 프로그램 빌드 (수 분 소요)
python -m PyInstaller build_exe\CamTrapAgent.spec --noconfirm || goto :err
copy /Y build_exe\agent_config.yaml dist\CamTrapAgent\config.yaml >nul

echo [3/4] 설치 파일에 넣을 묶음 만들기
python build_exe\agent_payload.py || goto :err

echo [4/4] 설치 파일 만들기 (수 분 소요)
python -m PyInstaller build_exe\CamTrapAgentSetup.spec --noconfirm || goto :err
if exist "dist\CamTrap_설치.exe" del /q "dist\CamTrap_설치.exe"
move /Y dist\CamTrapAgentSetup.exe "dist\CamTrap_설치.exe" >nul || goto :err
copy /Y build\agent_version.txt "dist\CamTrap_설치_판.txt" >nul

echo.
echo 완료: dist\CamTrap_설치.exe
echo 이 파일 하나를 조사원 PC에 보내면 됩니다(USB · 메일 · 공유 폴더). 받은 사람은 더블클릭만 하면 설치됩니다.
echo 서버 주소는 build_exe\agent_config.yaml 의 agent.server_url — 바꾸면 이 bat 을 다시 실행하세요.
echo 이미 설치한 PC 에 새 판을 보내려면 관리자 도구 「프로그램_배포.bat」 — 프로그램이 알리고 [업데이트]로 설치합니다.
pause
exit /b 0

:err
echo.
echo [ERROR] 빌드 실패. 위 메시지를 확인하세요.
pause
exit /b 1
