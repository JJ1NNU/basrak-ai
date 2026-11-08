# -*- mode: python ; coding: utf-8 -*-
r"""CamTrap 설치 프로그램(한 파일) — 조사원 PC에서 더블클릭하면 설치 · 바로가기 · 실행까지.

빌드:  빌드_설치파일.bat 이 ① CamTrapAgent.spec ② agent_payload.py ③ 이 spec 순서로 부른다.
결과:  dist/CamTrap_설치.exe (bat 이 이름을 바꿈)
"""
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir))
payload = os.path.join(ROOT, "build", "agent_payload.zip")
if not os.path.exists(payload):
    raise SystemExit("build/agent_payload.zip 이 없습니다 — build_exe/agent_payload.py 를 먼저 실행하세요")

a = Analysis(
    [os.path.join(SPECPATH, "agent_setup.py")],
    pathex=[SPECPATH],
    binaries=[],
    datas=[(payload, ".")],                     # 0928(사용자 12:11): 로고 · 아이콘 없음
    hiddenimports=["tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox"],
    excludes=["numpy", "cv2", "PIL", "fastapi", "uvicorn", "pydantic", "yaml", "openpyxl"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="CamTrapAgentSetup",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=os.path.join(SPECPATH, "blank.ico"),   # 0928(15:38): 투명 아이콘
)
