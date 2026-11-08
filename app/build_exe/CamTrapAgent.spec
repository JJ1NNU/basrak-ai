# -*- mode: python ; coding: utf-8 -*-
r"""CamTrap 올리기 도구(mode: agent) exe 빌드 설정 — S8 · 0927

빌드:  pyinstaller build_exe/CamTrapAgent.spec --noconfirm   (빌드_설치파일.bat)
결과:  dist/CamTrapAgent/CamTrapAgent.exe  + 옆에 config.yaml(mode: agent · 서버 주소)

올리기 도구가 하는 일 = 03 작업 · 03-1 · 04 날짜 점검 · 원본 PC 저장 · 1초 1장 프레임 JPEG(q95) 전송 ·
서버 판독 진행 표시 · 원본 영상 자동 정리(0927, organize.py 스레드). 판독 · 검수는 서버.
→ 뷰어 exe(CamTrapViewer.spec)와 달리 **opencv · numpy · Pillow 가 필요**(프레임 뽑기 · JPEG · 첫 프레임 썸네일).
   torch · ultralytics · transformers 는 넣지 않는다(판독은 서버).
"""
import os
import sys

from PyInstaller.utils.hooks import collect_submodules, collect_data_files

ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir))
if ROOT not in sys.path:          # `pyinstaller` 명령으로 빌드해도(작업 폴더가 모듈 경로에 없음) app 을 찾게 — 없으면 app.api 가 빠진다
    sys.path.insert(0, ROOT)

# run.py 는 uvicorn.run("app.api:app") 처럼 문자열로 앱을 넘긴다 → app 패키지를 통째로(organize · timing · agent 포함)
hidden = (collect_submodules("app")
          + collect_submodules("uvicorn")
          + collect_submodules("fastapi")
          + collect_submodules("starlette")
          + collect_submodules("pydantic")
          + collect_submodules("anyio")
          + ["multipart", "yaml", "sqlite3", "email.mime.multipart", "cv2", "numpy", "PIL.Image"])

datas = [
    (os.path.join(ROOT, "web"), "web"),
    (os.path.join(ROOT, "app", "data"), os.path.join("app", "data")),   # 국가생물종목록(ksl_2025.txt)
    (os.path.join(SPECPATH, "agent_config.yaml"), "."),                  # 번들 기본값(exe 옆 config.yaml 이 우선)
]
datas += collect_data_files("uvicorn")

excludes = [
    "torch", "torchvision", "torchaudio", "ultralytics", "ultralytics_thop",
    "transformers", "tokenizers", "clip", "safetensors",
    "matplotlib", "scipy", "pandas", "sklearn", "IPython", "notebook",
    "PySide6", "PyQt5",
]

a = Analysis(
    [os.path.join(ROOT, "run.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[os.path.join(SPECPATH, "rthook_config.py")],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="CamTrapAgent",
    debug=False,
    strip=False,
    upx=False,
    console=False,          # 로그는 work/logs/camtrap.log
    icon=os.path.join(SPECPATH, "blank.ico"),   # 0928(사용자 15:38): 투명 아이콘 — 작업 표시줄 · 바탕화면 · 창에 그림 없음(윈도우 기본 모양도 아님)
)
coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False, upx=False,
    name="CamTrapAgent",
)
