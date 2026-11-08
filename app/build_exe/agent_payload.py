# -*- coding: utf-8 -*-
"""dist/CamTrapAgent(PyInstaller 결과 폴더)를 build/agent_payload.zip 으로 묶는다 — 설치 프로그램(CamTrapAgentSetup.spec)에 들어감.
사용: python build_exe/agent_payload.py   (저장소 폴더에서, 빌드_설치파일.bat 이 부른다)"""
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "dist" / "CamTrapAgent"
OUT = ROOT / "build" / "agent_payload.zip"


def main():
    if not (SRC / "CamTrapAgent.exe").exists() and not (SRC / "CamTrapAgent").exists():
        sys.exit(f"[ERROR] {SRC} 에 CamTrapAgent 실행 파일이 없습니다 — 먼저 CamTrapAgent.spec 빌드")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    sys.path.insert(0, str(ROOT))
    from app import __version__                      # 0927: 설치 마법사 · 「앱 및 기능」에 보일 버전(앱 버전.빌드 날짜)
    from datetime import date
    from datetime import datetime
    ver = f"{__version__}.{datetime.now():%Y%m%d.%H%M}"   # 0928 #27: 같은 날 두 번 빌드해도 새 판으로 알게 시각까지
    (ROOT / "build").mkdir(exist_ok=True)
    (ROOT / "build" / "agent_version.txt").write_text(ver, encoding="utf-8")   # 프로그램_배포.bat 이 읽음
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr("version.txt", ver)
        for p in sorted(SRC.rglob("*")):
            if p.is_file() and "work" not in p.relative_to(SRC).parts[:1]:
                z.write(p, "CamTrapAgent/" + p.relative_to(SRC).as_posix())
                n += 1
    print(f"묶음 {n}개 파일 · 버전 {ver} → {OUT} ({OUT.stat().st_size / 2**20:.0f}MB)")


if __name__ == "__main__":
    main()
