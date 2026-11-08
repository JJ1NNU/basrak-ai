"""0927(사용자 14:23): 프로그램 하나로 — 올리기 도구(mode: agent) 안에서 검수 · 조사기록 · 모니터링 · 설정까지.

이 PC 앱이 같은 화면(web/)을 그대로 띄우고, 이 PC 에서 해야 하는 일(원본 · 업로드 · 프레임 추출 · 원본 정리 · 로그인)만
이 PC 가 처리한다. 그 밖의 /api/* · /frames/* · /thumbs/* 요청은 서버(8010)로 그대로 넘기고 답을 돌려준다(중계).
사용자는 8010 웹을 따로 열 필요가 없다. 서버 인증 = 로그인할 때 받아 둔 서버 세션 토큰(sessions.server_token, X-Token).

경로 규칙
  이 PC:  /api/env · /api/login · /api/logout · /api/signup · /api/me(그 자체) · /api/me/password(이 PC 가 서버에 바꾸고 이 PC 사본도) · /api/uploads* · /api/organize* · /api/system* ·
          /api/browse* · /api/dialog* · /api/deps · /api/local/…(→ /api/… 를 이 PC 에서 — 작업 화면의 되돌리기)
  서버:   그 밖의 /api/… · /api/remote/…(→ /api/… 를 서버에서 — 서버 업로드 번호로 결과 요약 등) · /frames/ · /thumbs/
서버가 401 이면 이 PC 로그인도 끊는다(다시 로그인 → 새 서버 토큰).
"""
import gzip
import http.client
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from ..config import cfg
from ..db import connect

LOCAL_EXACT = {"/api/env", "/api/login", "/api/logout", "/api/me", "/api/me/password", "/api/deps",
               "/api/signup"}            # 0927: 회원가입 — 로그인 전이라 서버 토큰이 없다(이 PC 가 서버에 대신 보냄, link.signup)
LOCAL_PREFIX = ("/api/uploads", "/api/organize", "/api/system", "/api/browse", "/api/dialog",
                "/api/app/update")      # 0928 #27: 프로그램 업데이트 — 받기 · 설치는 이 PC(판 정보 /api/app/release 는 서버)
REMOTE_OTHER = ("/frames/", "/thumbs/")
PASS_HEADERS = ("content-type", "content-disposition", "cache-control", "etag", "last-modified", "content-length",
                "content-encoding", "vary")     # 0927b: 서버가 gzip 으로 준 JSON 은 그대로 화면으로(화면이 푼다)
LONG = ("/api/stats/export", "/api/observations/export", "/api/report", "/api/export", "/api/holds/export")


def route(path: str):
    """→ ("local", 새 경로) · ("remote", 서버 경로) · (None, path) = 중계와 상관없음(정적 파일 등)"""
    if path.startswith("/api/local/"):
        return "local", "/api/" + path[len("/api/local/"):]
    if path.startswith("/api/remote/"):
        return "remote", "/api/" + path[len("/api/remote/"):]
    if path in LOCAL_EXACT or path.startswith(LOCAL_PREFIX):
        return "local", path
    if path.startswith("/api/") or path.startswith(REMOTE_OTHER):
        return "remote", path
    return None, path


def _server_token(local_token):
    if not local_token:
        return None
    r = connect().execute("SELECT server_token FROM sessions WHERE token=?", (local_token,)).fetchone()
    return r["server_token"] if r else None


def _drop_session(local_token):
    try:
        c = connect()
        c.execute("DELETE FROM sessions WHERE token=?", (local_token,))
        c.commit()
    except Exception:
        pass


def _forward(method, url, body, headers, timeout):
    if method in ("GET", "HEAD") and _direct(url):
        return _forward_keep(method, url, headers, timeout)
    req = urllib.request.Request(url, data=body if body else None, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers.items()), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()), e.read()


# ---- 0927b(사용자 17:54 「일괄 처리 로딩이 느림」): 읽기(GET)는 서버와 연결을 이어 쓴다(keep-alive).
# 전에는 요청마다 인터넷 너머 서버에 새로 연결해(썸네일 16장 = 연결 16번) 멀리 있을수록 느렸다.
# 스레드마다 연결 하나 · 4초 넘게 쉰 연결은 버린다(서버가 5초 뒤 닫음 · 중간 장비가 조용히 끊은 연결에서 기다리지 않게) ·
# 그래도 서버가 닫아 둔 연결이었으면 한 번만 새로 연결해 다시 보낸다(읽기라 두 번 보내도 안전).
# 쓰기(POST · PATCH · DELETE)는 전처럼 요청마다 새 연결. 윈도우에 프록시가 설정된 PC 는 전처럼 urllib(프록시를 따름).
_TL = threading.local()
IDLE_SEC = 4
_DIRECT = {}                   # 서버 주소 → (프록시 없이 바로 가는가, 확인한 시각)
_RETRY = (http.client.RemoteDisconnected, http.client.CannotSendRequest, http.client.ResponseNotReady,
          http.client.BadStatusLine, ConnectionResetError, ConnectionAbortedError, BrokenPipeError)


def _direct(url) -> bool:
    u = urllib.parse.urlsplit(url)
    key = (u.scheme, u.hostname, u.port)
    hit = _DIRECT.get(key)
    if hit and time.time() - hit[1] < 300:
        return hit[0]
    try:
        px = urllib.request.getproxies()
        ok = not px.get(u.scheme) or bool(urllib.request.proxy_bypass(u.hostname or ""))
    except Exception:
        ok = False
    _DIRECT[key] = (ok, time.time())
    return ok


def _pool():
    p = getattr(_TL, "pool", None)
    if p is None:
        p = _TL.pool = {}
    return p


def _forward_keep(method, url, headers, timeout):
    u = urllib.parse.urlsplit(url)
    key = (u.scheme, u.hostname, u.port)
    path = (u.path or "/") + ("?" + u.query if u.query else "")
    pool = _pool()
    for attempt in (0, 1):
        c, last = pool.get(key) or (None, 0)
        if c is not None and (c.sock is None or time.time() - last > IDLE_SEC):
            c.close()
            c = None
        reused = c is not None
        if c is None:
            cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
            c = cls(u.hostname, u.port, timeout=timeout)
        pool[key] = (c, time.time())
        c.timeout = timeout
        if c.sock is not None:
            c.sock.settimeout(timeout)
        try:
            c.request(method, path, headers=headers)
            r = c.getresponse()
            data = r.read()
            if r.will_close:
                c.close()
                pool.pop(key, None)
            else:
                pool[key] = (c, time.time())
            return r.status, dict(r.getheaders()), data
        except _RETRY:
            c.close()
            pool.pop(key, None)
            if attempt == 0 and reused:
                continue                              # 서버가 닫아 둔 연결 — 새로 연결해 한 번 더
            raise
        except Exception:
            c.close()
            pool.pop(key, None)
            raise


async def middleware(request, call_next):
    kind, path = route(request.url.path)
    if kind is None:
        return await call_next(request)
    if kind == "local":
        if path != request.url.path:                 # /api/local/… → /api/… (이 PC 라우터로)
            request.scope["path"] = path
            request.scope["raw_path"] = path.encode("utf-8")
        return await call_next(request)
    base = (cfg.agent.get("server_url") or "").rstrip("/")
    if not base:
        return JSONResponse({"detail": "서버 주소가 설정되지 않았습니다(config.yaml agent.server_url)"}, status_code=502)
    ltok = request.cookies.get("token") or request.headers.get("X-Token")
    stok = await run_in_threadpool(_server_token, ltok)
    if not stok:
        return JSONResponse({"detail": "로그인이 필요합니다"}, status_code=401)
    q = request.url.query
    url = base + path + ("?" + q if q else "")
    h = {"X-Token": stok, "User-Agent": "CamTrapAgent-proxy", "Accept": request.headers.get("accept", "*/*")}
    if "gzip" in (request.headers.get("accept-encoding") or "").lower():
        h["Accept-Encoding"] = "gzip"            # 0927b: 서버(새 판)가 JSON 을 gzip 으로 — 화면(브라우저)이 푼다
    if request.headers.get("content-type"):
        h["Content-Type"] = request.headers["content-type"]
    body = await request.body()
    timeout = 300 if path.startswith(LONG) else float(cfg.agent.get("timeout_sec") or 60) * 2
    try:
        status, rh, data = await run_in_threadpool(_forward, request.method, url, body, h, timeout)
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError, http.client.HTTPException) as e:
        return JSONResponse({"detail": f"서버에 연결할 수 없습니다 — 인터넷 연결 · 서버(8010)가 켜져 있는지 확인하세요 ({getattr(e, 'reason', e)})"},
                            status_code=502)
    if status == 401:
        await run_in_threadpool(_drop_session, ltok)
        try:
            raw = gzip.decompress(data) if any(k.lower() == "content-encoding" and "gzip" in str(v).lower()
                                               for k, v in rh.items()) else data
            detail = json.loads(raw.decode("utf-8")).get("detail")
        except Exception:
            detail = None
        return JSONResponse({"detail": detail or "서버 로그인이 끊겼습니다 — 다시 로그인하세요"}, status_code=401)
    out = {k: v for k, v in rh.items() if k.lower() in PASS_HEADERS and k.lower() != "content-length"}
    return Response(content=data, status_code=status, headers=out)
