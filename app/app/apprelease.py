"""0928(사용자 #27): 프로그램(CamTrap) 업데이트 — 한 번 설치한 뒤로는 설치 파일을 PC마다 옮기지 않는다.

배포(관리자): 만드는 PC에서 설치 파일을 빌드한 뒤 관리자 도구 「프로그램_배포.bat」 → POST /v1/admin/app-release(관리자 키)
  → 서버 {work}/app_release/ 에 설치 파일 · release.json(판 · 크기 · sha256 · 올린 때).
설치(조사원): 프로그램이 로그인할 때 · 30분마다 서버의 판(GET /api/app/release)과 이 PC 판(설치 폴더 version.txt)을 견준다
  → 새 판이면 사이드바에 [업데이트] → 누르면 이 PC 가 서버에서 설치 파일을 받아(GET /api/app/release/file, sha256 확인)
  「--update」로 실행 → 설치 프로그램이 이 프로그램을 끄고 같은 자리에 새 판을 풀고(이 PC 기록 · 설정 · 원본 사본 그대로) 다시 켠다.
판 = 「앱 판.빌드 날짜.시각」(예 5.0.20260928.1432) — 점으로 나눈 숫자를 차례로 견준다.
"""
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

from .config import cfg

FILE = "CamTrap_setup.exe"
_VER = re.compile(r"^\d+(\.\d+){1,5}$")


def rel_dir() -> Path:
    return cfg.work_dir / "app_release"


def ver_key(v):
    try:
        return tuple(int(x) for x in str(v or "").split("."))
    except ValueError:
        return ()


def info() -> dict:
    """서버: 올려 둔 설치 파일 {version, size, sha256, at} — 없으면 {version: None}"""
    p = rel_dir() / "release.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if (rel_dir() / FILE).is_file():
            return {k: d.get(k) for k in ("version", "size", "sha256", "at", "note")}
    except (OSError, ValueError):
        pass
    return {"version": None}


def save(data: bytes, version: str, note: str = None) -> dict:
    """서버: 새 설치 파일을 받아 둔다(옛 판은 덮어씀)"""
    version = str(version or "").strip()
    if not _VER.match(version):
        raise ValueError("버전 번호가 올바르지 않습니다(예: 5.0.20260928.1432)")
    if len(data) < 1024 * 1024 or data[:2] != b"MZ":
        raise ValueError("윈도우 설치 파일(.exe)이 아닙니다")
    d = rel_dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (FILE + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, d / FILE)
    meta = {"version": version, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "note": (note or "")[:200] or None}
    (d / "release.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return meta


def current_version():
    """이 PC 프로그램 판 — 설치 폴더(실행 파일 옆)의 version.txt. 개발 · 시험 실행은 CAMTRAP_APP_VERSION 또는 None"""
    v = os.environ.get("CAMTRAP_APP_VERSION")
    if v:
        return v.strip()
    if getattr(sys, "frozen", False):
        p = Path(sys.executable).resolve().parent / "version.txt"
        try:
            return p.read_text(encoding="utf-8").strip() or None
        except OSError:
            return None
    return None


def newer(latest, current) -> bool:
    return bool(latest) and bool(current) and ver_key(latest) > ver_key(current)



# 0928(사용자 03:51 「프로그램_배포.bat — 연결이 닫혔습니다」): 100MB 가 넘는 설치 파일을 한 번에 보내다 인터넷 · 공유기에서
# 끊기면 처음부터 다시였다 → 8MB 조각으로 나눠 보내고(조각마다 다시 시도) 마지막에 sha256 을 맞춰 합친다.
_UP = re.compile(r"^[0-9a-f]{8,40}$")
PART_MAX = 16 * 1024 * 1024


def _parts(upload):
    if not _UP.match(str(upload or "")):
        raise ValueError("조각 번호가 올바르지 않습니다")
    return rel_dir() / ".parts" / upload


def save_part(upload, index, data: bytes) -> dict:
    if not (0 <= int(index) < 2000):
        raise ValueError("조각 차례가 올바르지 않습니다")
    if not data or len(data) > PART_MAX:
        raise ValueError("조각 크기가 올바르지 않습니다")
    d = _parts(upload)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{int(index):05d}.part"
    tmp.write_bytes(data)
    os.replace(tmp, d / f"{int(index):05d}")
    return {"ok": True, "index": int(index), "size": len(data)}


def commit_parts(upload, count, sha256, version, note=None) -> dict:
    d = _parts(upload)
    files = [d / f"{i:05d}" for i in range(int(count))]
    miss = [i for i, f in enumerate(files) if not f.is_file()]
    if miss:
        raise ValueError(f"받지 못한 조각이 있습니다: {miss[:10]}")
    data = b"".join(f.read_bytes() for f in files)
    if hashlib.sha256(data).hexdigest() != str(sha256 or "").lower():
        raise ValueError("합친 파일이 보낸 파일과 다릅니다(sha256) — 다시 보내 주세요")
    out = save(data, version, note)
    import shutil
    shutil.rmtree(d, ignore_errors=True)
    return out
