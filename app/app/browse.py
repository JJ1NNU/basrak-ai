"""앱에서 폴더를 고르기 위한 탐색 API."""
import os, string
from pathlib import Path

from .pipeline import VIDEO_EXTS


def drives() -> list:
    """Windows 드라이브 목록 (그 외 OS는 / 와 홈)"""
    out = []
    if os.name == "nt":
        for d in string.ascii_uppercase:
            p = f"{d}:\\"
            if Path(p).exists():
                out.append(p)
    else:
        out = ["/", str(Path.home())]
    return out


def listdir(path: str = "") -> dict:
    """하위 폴더 목록 + 각 폴더의 영상 개수"""
    if not path:
        return {"path": "", "parent": None, "drives": drives(),
                "folders": [{"name": d, "path": d, "videos": None} for d in drives()],
                "videos_here": 0, "is_root": True}

    p = Path(path)
    if not p.exists():
        return {"path": str(p), "error": "폴더가 없습니다", "folders": [],
                "parent": str(p.parent) if p.parent != p else None,
                "drives": drives(), "videos_here": 0}
    if p.is_file():
        p = p.parent

    folders = []
    try:
        for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            try:
                n = sum(1 for f in child.iterdir()
                        if f.is_file() and f.suffix.lower() in VIDEO_EXTS)
            except Exception:
                n = None
            folders.append({"name": child.name, "path": str(child), "videos": n})
    except PermissionError:
        return {"path": str(p), "error": "접근 권한이 없습니다", "folders": [],
                "parent": str(p.parent), "drives": drives(), "videos_here": 0}

    try:
        here = sum(1 for f in p.iterdir()
                   if f.is_file() and f.suffix.lower() in VIDEO_EXTS)
    except Exception:
        here = 0

    parent = str(p.parent) if p.parent != p else None
    return {"path": str(p), "parent": parent, "drives": drives(),
            "folders": folders, "videos_here": here, "is_root": False}


def subfolders_with_videos(root: str) -> list:
    """카메라 위치 폴더 후보: 하위에 영상이 있는 폴더들"""
    p = Path(root)
    if not p.exists():
        return []
    out = []
    for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
        if not child.is_dir():
            continue
        n = sum(1 for f in child.rglob("*") if f.suffix.lower() in VIDEO_EXTS)
        if n:
            out.append({"name": child.name, "path": str(child), "videos": n})
    return out
