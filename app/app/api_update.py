"""0928(사용자 #27): 프로그램 업데이트 API (app/apprelease.py 참고)

| 메서드 | 경로 | 권한 | 모드 | 하는 일 |
| GET  | /api/app/release        | 로그인 | 서버 | 올려 둔 설치 파일의 판 · 크기 · sha256 |
| GET  | /api/app/release/file   | 로그인 | 서버 | 설치 파일 내려받기(프로그램이 받음) |
| GET  | /api/app/update/check   | 로그인 | 프로그램 | 이 PC 판 · 서버 판 · 새 판 있나 · 올리는 중인가 |
| POST | /api/app/update/start   | 로그인 | 프로그램 | 서버에서 받아(sha256 확인) 설치 프로그램을 「--update」로 실행 — 설치가 이 프로그램을 끄고 다시 켠다 |
서버에 올리기 = gpu_server POST /v1/admin/app-release(관리자 키, 관리자 도구 「프로그램_배포.bat」).
"""
import hashlib
import os
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import apprelease as R
from .auth import current_user
from .config import cfg
from .db import connect

router = APIRouter()


@router.get("/api/app/release")
def release(user=Depends(current_user)):
    if not cfg.is_server:
        raise HTTPException(404, "Not Found")
    return R.info()


@router.get("/api/app/release/file")
def release_file(user=Depends(current_user)):
    if not cfg.is_server:
        raise HTTPException(404, "Not Found")
    i = R.info()
    if not i.get("version"):
        raise HTTPException(404, "서버에 올려 둔 새 버전이 없습니다")
    return FileResponse(str(R.rel_dir() / R.FILE), media_type="application/octet-stream", filename=R.FILE)


def _server(request):
    from .agent import proxy
    ltok = request.cookies.get("token") or request.headers.get("X-Token")
    stok = proxy._server_token(ltok)
    if not stok:
        raise HTTPException(401, "로그인이 필요합니다")
    return (cfg.agent.get("server_url") or "").rstrip("/"), stok


def _busy() -> bool:
    from .uploads import uploading
    c = connect()
    try:
        return uploading(c)
    finally:
        c.close()


@router.get("/api/app/update/check")
def update_check(request: Request, user=Depends(current_user)):
    if not cfg.is_agent:
        raise HTTPException(404, "Not Found")
    cur = R.current_version()
    base, stok = _server(request)
    try:
        from .agent.client import ServerClient
        latest = ServerClient(base, stok, timeout=15).get("/api/app/release", retry=False) or {}
    except Exception as e:
        return {"current": cur, "latest": None, "available": False, "error": str(e)[:200]}
    lv = latest.get("version")
    return {"current": cur, "latest": lv, "size": latest.get("size"), "at": latest.get("at"),
            "available": R.newer(lv, cur), "busy": _busy()}


class StartBody(BaseModel):
    force: bool = False               # 올리는 중이어도(올리기는 다시 켜지면 이어서)


_state = {"busy": False}


@router.post("/api/app/update/start")
def update_start(request: Request, body: StartBody = StartBody(), user=Depends(current_user)):
    if not cfg.is_agent:
        raise HTTPException(404, "Not Found")
    if _busy() and not body.force:
        raise HTTPException(409, {"code": "uploading", "message": "올리는 중인 업로드가 있습니다"})
    if _state["busy"]:
        raise HTTPException(409, "이미 받는 중입니다")
    base, stok = _server(request)
    from .agent.client import ServerClient
    rel = ServerClient(base, stok, timeout=15).get("/api/app/release", retry=False) or {}
    cur = R.current_version()
    if not R.newer(rel.get("version"), cur) and not os.environ.get("CAMTRAP_UPDATE_ANY"):
        raise HTTPException(409, "이미 새 버전입니다")
    d = cfg.work_dir / "update"
    d.mkdir(parents=True, exist_ok=True)
    dst = d / f"CamTrap_setup_{rel['version']}.exe"
    _state["busy"] = True
    try:
        req = urllib.request.Request(base + "/api/app/release/file", headers={"X-Token": stok, "User-Agent": "CamTrapAgent-update"})
        h = hashlib.sha256()
        tmp = dst.with_suffix(".part")
        with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as out:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                h.update(b)
                out.write(b)
        if rel.get("sha256") and h.hexdigest() != rel["sha256"]:
            tmp.unlink(missing_ok=True)
            raise HTTPException(502, "받은 설치 파일이 서버의 것과 다릅니다(중간에 끊김) — 다시 누르세요")
        os.replace(tmp, dst)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"설치 파일을 받지 못했습니다: {e}")
    finally:
        _state["busy"] = False
    launched = False
    if os.name == "nt" and not os.environ.get("CAMTRAP_UPDATE_NO_LAUNCH"):
        # 설치 프로그램이 이 프로그램을 끄고(taskkill) 새 판을 푼 뒤 다시 켠다 — 응답을 먼저 돌려주도록 조금 뒤에 실행
        args = [str(dst), "--update"]
        if getattr(sys, "frozen", False):              # 지금 켜져 있는 프로그램 자리에(레지스트리가 다른 곳을 가리켜도)
            args += ["--target", str(Path(sys.executable).resolve().parent)]

        def go():
            subprocess.Popen(args, cwd=str(d), creationflags=0x00000008 | 0x00000200)   # DETACHED · NEW_GROUP
        threading.Timer(1.0, go).start()
        launched = True
    return {"ok": True, "version": rel.get("version"), "launched": launched, "size": dst.stat().st_size}
