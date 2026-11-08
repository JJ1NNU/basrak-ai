# -*- mode: python ; coding: utf-8 -*-
r"""CamTrap Review - 뷰어 전용 exe 빌드 설정

빌드:  pyinstaller build_exe/CamTrapViewer.spec --noconfirm
결과:  dist/CamTrapViewer/CamTrapViewer.exe

torch / ultralytics / transformers / opencv 는 제외한다.
이 앱은 그것들을 함수 안에서만 import 하므로(app/pipeline.py),
없어도 결과 검토·필터·보고서·내보내기는 모두 동작한다.
새로 추론을 돌리는 [실행] 기능만 사용할 수 없다.

경로는 모두 SPECPATH(= 이 파일이 있는 build_exe 폴더) 기준 절대경로로 만든다.
PyInstaller 는 상대경로를 spec 파일 위치 기준으로 해석하기 때문이다.
"""
import os

from PyInstaller.utils.hooks import collect_submodules, collect_data_files

ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir))   # camtrap_app/

# run.py 는 uvicorn.run("app.api:app", ...) 처럼 '문자열'로 앱을 넘긴다.
# PyInstaller 는 문자열 안의 모듈을 추적하지 못하므로 app 패키지를 통째로 넣어야 한다.
# (이게 빠지면 6단계 점검까지는 통과하고 서버만 조용히 안 뜬다)
app_mods = collect_submodules("app")

hidden = (app_mods
          + collect_submodules("uvicorn")
          + collect_submodules("fastapi")
          + collect_submodules("starlette")
          + collect_submodules("pydantic")
          + collect_submodules("anyio")
          + ["multipart", "yaml", "sqlite3", "email.mime.multipart"])

datas = [
    (os.path.join(ROOT, "web"), "web"),          # index.html, static/
    (os.path.join(ROOT, "config.yaml"), "."),    # 번들 기본값 (exe 옆 파일이 우선)
]
datas += collect_data_files("uvicorn")

# 무거운 추론 스택은 통째로 제외 — 이것만으로 4~5GB 절약
excludes = [
    "torch", "torchvision", "torchaudio", "ultralytics", "ultralytics_thop",
    "transformers", "tokenizers", "cv2", "clip", "safetensors",
    "matplotlib", "scipy", "pandas", "sklearn", "IPython", "notebook",
    # 0912: tkinter 는 제외하지 않는다 — 윈도우 기본 파일/폴더 선택 창에 쓴다.
    #       (없으면 앱이 자체 HTML 선택기로 되돌아간다)
    "PySide6", "PyQt5", "numpy",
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
    name="CamTrapViewer",
    debug=False,
    strip=False,
    upx=False,
    console=False,         # 0813: 창 없이 실행 — 종료는 앱 사이드바의 [⏻ 종료] 버튼
                           # (문제 진단 시 True 로 되돌리면 6단계 점검 로그가 보인다.
                           #  로그는 work/logs/camtrap.log 에도 항상 남는다)
    icon=os.path.join(SPECPATH, "blank.ico"),   # 0928(사용자 15:38): 투명 아이콘 — 작업 표시줄 · 바탕화면 · 창에 그림 없음(윈도우 기본 모양도 아님)
)
coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False, upx=False,
    name="CamTrapViewer",
)
