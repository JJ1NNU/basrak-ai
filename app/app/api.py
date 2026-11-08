import json, os, sys, logging, threading
from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException, Response, Request, UploadFile, File, Form
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .config import cfg, ROOT
from .db import connect, init_db, now, log
from . import auth
from .modelstore import inspect as inspect_model, summary_line
from . import settings as st
from . import runner, pipeline as P, browse, master, report, maintenance as mnt, importer
from . import staging
from . import tracks
from .species import kor, group_of, canon, canon_counts, display, is_empty, EMPTY_SP, video_name, any_name
from .auth import current_user, require
from . import pathview

app = FastAPI(title="CamTrap Review")
WEB = ROOT / "web"


@app.on_event("startup")
def _startup():
    cfg.ensure_dirs()
    init_db(seed=True)
    print(f"[startup] env={cfg.env_name}  db={cfg.db_path}")
    print(f"[startup] mock_pipeline={cfg.mock_pipeline}")
    if cfg.is_server:          # C1: 서버 모드 — 보관소 · 공간 점검 · 판독 작업자
        from . import archive, worker
        archive.ensure()
        conn = connect()
        archive.on_start(conn)             # 보관소 위치를 바꿨으면 옛 위치에서 읽고 · 뒤에서 옮김
        s = archive.check_space(conn, force=True)
        print(f"[startup] mode=server archive={archive.root()} free={s['free_gb']}GB"
              + (" — 남은 공간 부족" if s["low"] else ""))
        worker.start()
        from . import extract              # 0928(12:11): 올리기 도구가 보낸 원본에서 프레임 뽑기(판독과 겹쳐 돔)
        extract.start()
    if cfg.is_agent:           # C2: 올리기 도구 — 보내던 업로드를 이어서
        from .agent import sender
        print(f"[startup] mode=agent server={cfg.agent['server_url'] or '(설정 없음)'}")
        sender.resume_all()

        def _clean():          # 0928(사용자 03:47): 서버로 다 보낸 파일의 이 PC 사본을 지운다(앱 저장소만 — 원래 폴더는 그대로)
            try:
                from .db import connect as _c
                from .uploads import cleanup_copies, media_root
                r = cleanup_copies(_c())
                logging.getLogger("camtrap").info("이 PC 사본 정리: %d개 · %.1fGB · 앱 저장소 %s", r["files"], r["bytes"] / 2**30, media_root())
            except Exception as e:
                print(f"[startup] 사본 정리: {e}")
        threading.Thread(target=_clean, daemon=True, name="copy-cleanup").start()
    if not cfg.is_server:      # 0927 #21: 원본 자동 정리 — 원본이 있는 PC(한 PC 모드 · 올리기 도구)에서만
        from . import organize
        organize.start()
        from . import keepawake    # 0928 #18: 올리는 동안 절전 모드로 들어가지 않게(윈도우)
        keepawake.start()
        try:                   # 0927b: 꺼지기 전에 대기 중이던 업로드 — 올리는 중인 것이 없으면 이어서
            from .uploads import kick_next, recover_interrupted
            back = recover_interrupted()          # 0928 #18: 전송 중에 꺼졌던 업로드는 대기열 맨 앞으로
            if back:
                print(f"[startup] 전송 중에 멈췄던 업로드 이어서: {back}")
            kick_next()
        except Exception as e:
            print(f"[startup] 업로드 대기열: {e}")


# ---------- 화면 ----------
from . import __version__ as APP_VERSION   # 버전은 app/__init__.py 한 곳에서 관리


@app.get("/")
def index():
    """index.html 에 버전을 심어 브라우저 캐시를 무효화"""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    import time as _t
    ver = APP_VERSION + ("-" + str(int(_t.time())) if cfg.mock_pipeline else "")
    html = html.replace("__VER__", ver)
    return Response(content=html, media_type="text/html",
                    headers={"Cache-Control": "no-store"})


_BLANK_ICO = ("AAABAAIAEBAAAAAAIABLAAAAJgAAACAgAAAAACAAUwAAAHEAAACJUE5HDQoaCgAAAA1JSERSAAAAEAAAABAIBgAAAB/z/2EAAAASSURBVHicY2AYBaNgFIwC"
              "CAAABBAAAVU3WtAAAAAASUVORK5CYIKJUE5HDQoaCgAAAA1JSERSAAAAIAAAACAIBgAAAHN6evQAAAAaSURBVHic7cEBAQAAAIIg/69uSEABAAAA7wYQIAAB"
              "GUM07gAAAABJRU5ErkJggg==")


@app.get("/favicon.ico")
def favicon():
    """0928(사용자 12:11 · 15:38 「로고 · 아이콘 모두 없게 — 작업 표시줄 · 창 왼쪽 위에도」): 투명 아이콘.
    빈 응답(204)이면 Edge 앱 창이 전에 받아 둔 아이콘 · 기본 그림을 보여서 투명 그림을 준다(주소에 ?v= — 받아 둔 것을 쓰지 않게)"""
    import base64
    return Response(content=base64.b64decode(_BLANK_ICO), media_type="image/x-icon",
                    headers={"Cache-Control": "no-cache"})


@app.middleware("http")
async def _no_cache_static(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path.startswith("/static"):
        resp.headers["Cache-Control"] = "no-store, max-age=0"
    return resp


if cfg.is_agent:      # 0927(사용자 14:23): 프로그램 하나로 — 이 PC 일이 아닌 /api 는 서버(8010)로 중계(app/agent/proxy.py)
    from .agent import proxy as _proxy
    app.middleware("http")(_proxy.middleware)

if cfg.is_server:     # 0927b(사용자 17:54 「일괄 처리 로딩이 느림」): 인터넷 너머 프로그램(중계)으로 가는 JSON 을 gzip 으로(app/gzipjson.py)
    from .gzipjson import JsonGzip as _JsonGzip
    app.add_middleware(_JsonGzip)


# ---------- 인증 ----------
class LoginBody(BaseModel):
    username: str
    password: str


@app.post("/api/login")
def api_login(body: LoginBody, response: Response):
    u = auth.login(body.username, body.password)
    if u.get("error"):
        raise HTTPException(401, u["error"])
    response.set_cookie("token", u["token"], httponly=True, samesite="lax",
                        max_age=auth.SESSION_HOURS * 3600)
    return {k: v for k, v in u.items() if k != "token"}


class SignupBody(BaseModel):
    username: str
    display_name: str
    password: str


@app.post("/api/signup")
def api_signup(body: SignupBody, request: Request):
    """0927(사용자 17:54): 회원가입 — 로그인 화면 [회원가입]. 만든 계정은 작업자 (승인), 관리자 승인 없이 바로 로그인.
    올리기 도구(프로그램)는 계정의 원본인 서버에 만든다(app/agent/link.signup)"""
    if cfg.is_agent:
        from .agent import link
        return link.signup(body.username, body.display_name, body.password)
    return auth.signup(connect(), body.username, body.display_name, body.password,
                       request.client.host if request.client else None)


@app.post("/api/logout")
def api_logout(request: Request, response: Response):
    auth.logout(request.cookies.get("token"))
    response.delete_cookie("token")
    return {"ok": True}


@app.get("/api/me")
def api_me(request: Request, user=Depends(current_user)):
    # 0812: 사이드바 하단 '접속 IP' 표시용
    out = dict(user)
    out["ip"] = request.client.host if request.client else "-"
    return out


@app.get("/api/me/activity")
def my_activity(period: str = "all", user=Depends(current_user)):
    """내 검수 활동 — 전체 기간 기준.

    0921(B5): 예전에는 화면이 /api/runs?limit=1 로 최근 실행 하나만 읽어
    어제 다른 폴더를 검수했으면 오늘 0건으로 보였다. 실행 수만큼 목록 API 를
    부르면 수만 행을 내려받게 되므로 집계는 서버에서 한 번에 한다.

    S5 의 마이페이지 「작업 실적」이 이 응답을 그대로 확장해 쓴다
    (등재 기록은 observations = S2, 시간당·작업 세션 묶음은 S5).
    """
    conn = connect()
    uid = user["id"]
    stt = {r["s"]: r["c"] for r in conn.execute(
        "SELECT COALESCE(status,'pending') s, COUNT(*) c FROM videos"
        " WHERE reviewed_by=? GROUP BY s", (uid,)).fetchall()}
    agg = conn.execute(
        "SELECT COUNT(*) n, MIN(reviewed_at) first_at, MAX(reviewed_at) last_at"
        " FROM videos WHERE reviewed_by=? AND reviewed_at IS NOT NULL",
        (uid,)).fetchone()
    monthly = [{"month": r["m"], "count": r["c"]} for r in conn.execute(
        "SELECT substr(reviewed_at,1,7) m, COUNT(*) c FROM videos"
        " WHERE reviewed_by=? AND reviewed_at IS NOT NULL"
        " GROUP BY m ORDER BY m", (uid,)).fetchall() if r["m"]][-12:]
    recent = []
    for r in conn.execute(
            "SELECT id, run_id, filename, dominant, status, final_species,"
            " final_count, reviewed_at FROM videos"
            " WHERE reviewed_by=? AND reviewed_at IS NOT NULL"
            " ORDER BY reviewed_at DESC LIMIT 10", (uid,)).fetchall():
        d = dict(r)
        d["species_final"] = d["final_species"] or video_name(d["dominant"])
        recent.append(d)
    # S4: 마이페이지 작업 실적(P-4 기간 all · year · 3m) — 타일 · 작업 세션 · 달마다 검수 영상(app/activity.py)
    from . import activity
    if period not in ("all", "year", "3m"):
        raise HTTPException(400, "period 는 all · year · 3m")
    return {"total": agg["n"] or 0,
            "confirmed": stt.get("confirmed", 0),
            "hold": stt.get("hold", 0),
            "first_at": agg["first_at"], "last_at": agg["last_at"],
            "monthly": monthly, "recent": recent,
            **activity.activity(conn, uid, period)}


@app.get("/api/env")
def api_env():
    """로그인 전에도 볼 수 있는 환경 정보"""
    return {"env_name": cfg.env_name, "mock": cfg.mock_pipeline, "mode": cfg.mode,
            # 0826: run.py 가 "같은 프로그램이 떠 있는지" 구분하는 데 씀. C1: 서버는 run.py 로 켜지 않는다 — 경로를 숨긴다
            "exe": None if cfg.is_server else sys.executable, "pid": os.getpid(),
            "server_url": cfg.agent["server_url"] if cfg.is_agent else None}   # C2: 올리기 도구의 서버(0927: 검수도 이 프로그램 안에서 — 중계)


# ---------- 모델(벡터 DB) ----------
@app.get("/api/models")
def list_models(include_hidden: bool = False, user=Depends(current_user)):
    conn = connect()
    q = "SELECT m.*, u.display_name AS creator FROM models m LEFT JOIN users u ON u.id=m.created_by"
    if not include_hidden:
        q += " WHERE m.is_active=1"
    q += " ORDER BY m.created_at DESC"
    rows = [dict(r) for r in conn.execute(q).fetchall()]
    for r in rows:
        info = inspect_model(r["path"])
        r["classes"] = info["classes"] or json.loads(r.get("classes_json") or "[]")
        r.pop("classes_json", None)
        r["exists"] = info["exists"]
        r["ok"] = info["ok"]
        r["status_text"] = summary_line(info)
        r["missing"] = info["missing"]
        r["n_vectors"] = info["n_vectors"] or r.get("n_vectors") or 0
        r["dim"] = info["dim"]
        r["class_counts"] = info["class_counts"]
        # 한국어 표시명
        r["classes_kor"] = [{"en": c, "ko": kor(c), "group": group_of(c),
                             "n": info["class_counts"].get(c)} for c in r["classes"]]
    return pathview.hide_all(rows, user, ("path",))          # S5a: 모델 폴더 경로는 관리자만


class ModelPatch(BaseModel):
    note: str | None = None
    name: str | None = None


@app.patch("/api/models/{model_id}")
def update_model(model_id: int, body: ModelPatch, user=Depends(require("admin"))):
    conn = connect()
    row = conn.execute("SELECT * FROM models WHERE id=?", (model_id,)).fetchone()
    if not row:
        raise HTTPException(404, "모델 없음")
    fields, vals = [], []
    for k in ("note", "name"):
        v = getattr(body, k)
        if v is not None:
            fields.append(f"{k}=?"); vals.append(v)
    if not fields:
        return {"ok": True, "changed": 0}
    vals.append(model_id)
    conn.execute(f"UPDATE models SET {','.join(fields)} WHERE id=?", vals)
    conn.commit()
    log(conn, user["id"], "model_update", "model", model_id, json.dumps(body.dict(), ensure_ascii=False))
    return {"ok": True, "changed": len(fields)}


class ModelNew(BaseModel):
    name: str
    version: str
    path: str
    note: str | None = None


@app.post("/api/models/inspect")
def api_inspect(body: dict, user=Depends(require("admin"))):
    """등록 전 폴더 검사"""
    info = inspect_model(body.get("path", ""))
    info["summary"] = summary_line(info)
    return info


@app.post("/api/models")
def add_model(body: ModelNew, user=Depends(require("admin"))):
    info = inspect_model(body.path)
    if not info["exists"]:
        raise HTTPException(400, "폴더가 없습니다")
    if info["missing"]:
        raise HTTPException(400, "필수 파일 없음: " + ", ".join(info["missing"]))
    conn = connect()
    dup = conn.execute("SELECT id FROM models WHERE name=? AND version=?",
                       (body.name, body.version)).fetchone()
    if dup:
        raise HTTPException(400, f"이미 등록된 버전입니다 ({body.name} {body.version})")
    cur = conn.execute(
        "INSERT INTO models(name,version,path,classes_json,n_vectors,note,created_by,created_at,is_active)"
        " VALUES(?,?,?,?,?,?,?,?,1)",
        (body.name, body.version, body.path,
         json.dumps(info["classes"], ensure_ascii=False), info["n_vectors"],
         body.note, user["id"], now()))
    conn.commit()
    log(conn, user["id"], "model_add", "model", cur.lastrowid,
        f"{body.name} {body.version} ({len(info['classes'])}클래스)")
    return {"ok": True, "id": cur.lastrowid}


@app.post("/api/models/{model_id}/restore")
def restore_model(model_id: int, user=Depends(require("admin"))):
    conn = connect()
    conn.execute("UPDATE models SET is_active=1 WHERE id=?", (model_id,))
    conn.commit()
    log(conn, user["id"], "model_restore", "model", model_id)
    return {"ok": True}


@app.get("/api/system")
def api_system(user=Depends(current_user)):
    """설정 경로 점검"""
    out = {
        "env_name": cfg.env_name,
        "mock": cfg.mock_pipeline,
        "base_dir": str(cfg.base_dir),
        "config_file": cfg.path,
        "can_edit": user["role"] == "admin",
        "checks": cfg.health(),
    }
    # S5a: 경로 점검은 관리자(개발자) 화면 — 다른 계정에는 경로 값을 마지막 이름만
    pathview.hide(out, user, ("base_dir", "config_file"))
    pathview.hide_all(out["checks"], user, ("path", "yaml_path"))
    return out


@app.put("/api/system/paths")
def update_paths(body: dict, user=Depends(require("admin"))):
    """앱에서 경로 수정 (재시작 불필요)"""
    items = {k: v for k, v in body.items() if k in st.EDITABLE}
    if not items:
        raise HTTPException(400, "수정할 항목이 없습니다")
    st.set_many(cfg._db_path_fixed(), items, user["id"])
    conn = connect()
    log(conn, user["id"], "path_update", "settings", None,
        json.dumps(items, ensure_ascii=False))
    return {"ok": True, "checks": cfg.health()}


@app.post("/api/system/check-path")
def check_path(body: dict, user=Depends(current_user)):
    """경로 존재 여부만 확인 (저장 전 미리보기)"""
    p = Path(body.get("path", ""))
    return {"path": str(p), "exists": p.exists(),
            "is_dir": p.is_dir() if p.exists() else None}


@app.get("/api/species")
def api_species(user=Depends(current_user)):
    from .species import KOR, GROUP
    return {"kor": KOR, "group": GROUP}


@app.delete("/api/models/{model_id}")
def hide_model(model_id: int, user=Depends(require("admin"))):
    """실제 파일은 두고 숨김 처리(soft delete)"""
    conn = connect()
    used = conn.execute("SELECT COUNT(*) c FROM runs WHERE model_id=?", (model_id,)).fetchone()["c"]
    conn.execute("UPDATE models SET is_active=0 WHERE id=?", (model_id,))
    conn.commit()
    log(conn, user["id"], "model_hide", "model", model_id, f"연결된 실행 {used}건")
    return {"ok": True, "runs_using": used}


# ---------- 사용자 ----------
@app.get("/api/users")
def list_users(user=Depends(require("admin"))):
    conn = connect()
    return [dict(r) for r in conn.execute(
        "SELECT id,username,display_name,role,is_active,created_at FROM users ORDER BY id").fetchall()]


class PwBody(BaseModel):
    old_password: str | None = None
    new_password: str


@app.post("/api/me/password")
def my_password(body: PwBody, user=Depends(current_user)):
    auth.change_password(user["id"], body.old_password, body.new_password)
    conn = connect(); log(conn, user["id"], "password_change")
    return {"ok": True}


def _name_req_table(conn):
    """0811: 이름 변경 요청 대기 테이블 (없으면 만든다)"""
    conn.execute("""CREATE TABLE IF NOT EXISTS name_requests(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        new_name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL,
        decided_at TEXT, decided_by INTEGER)""")
    conn.commit()


def _name_dup(conn, name, uid):
    return conn.execute("SELECT 1 FROM users WHERE display_name=? AND id<>?",
                        (name, uid)).fetchone() is not None


@app.patch("/api/me/name")
def my_name(body: dict, user=Depends(current_user)):
    """0811: 본인 이름 즉시 변경 (관리자용) — 중복 확인 포함."""
    name = str(body.get("display_name") or "").strip()
    if not name:
        raise HTTPException(400, "이름을 입력하세요")
    conn = connect()
    if _name_dup(conn, name, user["id"]):
        raise HTTPException(400, "이미 사용 중인 이름입니다")
    if user["role"] != "admin":
        raise HTTPException(403, "일반 사용자는 이름 변경 요청으로 진행하세요")
    old = conn.execute("SELECT display_name FROM users WHERE id=?", (user["id"],)).fetchone()["display_name"]
    conn.execute("UPDATE users SET display_name=? WHERE id=?", (name, user["id"]))
    conn.commit()
    log(conn, user["id"], "user_edit", "user", user["id"],
        json.dumps({"display_name": name}, ensure_ascii=False))
    from . import rowundo as RU                # 0928(03:07): 되돌리기
    uid_ = RU.done(conn, user["id"], "name", f"이름 변경: {old} → {name}",
                     [RU.upd("users", {"id": user["id"]}, {"display_name": old}, {"display_name": name})])
    return {"ok": True, "display_name": name, **(uid_ or {})}


@app.post("/api/me/name-request")
def my_name_request(body: dict, user=Depends(current_user)):
    """0811: 이름 변경 요청 — 중복 확인 후 관리자 승인 대기로 등록."""
    name = str(body.get("display_name") or "").strip()
    if not name:
        raise HTTPException(400, "이름을 입력하세요")
    conn = connect(); _name_req_table(conn)
    if _name_dup(conn, name, user["id"]):
        raise HTTPException(400, "이미 사용 중인 이름입니다")
    if conn.execute("SELECT 1 FROM name_requests WHERE new_name=? AND status='pending'",
                    (name,)).fetchone():
        raise HTTPException(400, "같은 이름의 변경 요청이 이미 대기 중입니다")
    # 같은 사용자의 기존 대기 요청은 새 요청으로 대체한다
    conn.execute("UPDATE name_requests SET status='canceled' WHERE user_id=? AND status='pending'",
                 (user["id"],))
    conn.execute("INSERT INTO name_requests(user_id,new_name,status,created_at)"
                 " VALUES(?,?,'pending',?)", (user["id"], name, now()))
    conn.commit()
    log(conn, user["id"], "name_request", "user", user["id"], name)
    return {"ok": True, "pending": True}


@app.get("/api/name-requests")
def list_name_requests(user=Depends(require("admin"))):
    """0811: 이름 변경 대기 목록 (관리자)."""
    conn = connect(); _name_req_table(conn)
    rows = conn.execute(
        "SELECT r.id, r.user_id, r.new_name, r.created_at, u.username, u.display_name"
        " FROM name_requests r JOIN users u ON u.id=r.user_id"
        " WHERE r.status='pending' ORDER BY r.created_at").fetchall()
    return [dict(r) for r in rows]


@app.post("/api/name-requests/{rid}/decide")
def decide_name_request(rid: int, body: dict, user=Depends(require("admin"))):
    """0811: 이름 변경 요청 승인/거절 (관리자)."""
    conn = connect(); _name_req_table(conn)
    r = conn.execute("SELECT * FROM name_requests WHERE id=? AND status='pending'",
                     (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "대기 중인 요청이 아닙니다")
    if body.get("action") == "approve":
        if _name_dup(conn, r["new_name"], r["user_id"]):
            raise HTTPException(400, "이미 사용 중인 이름입니다 — 요청을 거절해 주세요")
        conn.execute("UPDATE users SET display_name=? WHERE id=?",
                     (r["new_name"], r["user_id"]))
        conn.execute("UPDATE name_requests SET status='approved', decided_at=?, decided_by=?"
                     " WHERE id=?", (now(), user["id"], rid))
        conn.commit()
        log(conn, user["id"], "name_request_approve", "user", r["user_id"], r["new_name"])
    else:
        conn.execute("UPDATE name_requests SET status='rejected', decided_at=?, decided_by=?"
                     " WHERE id=?", (now(), user["id"], rid))
        conn.commit()
        log(conn, user["id"], "name_request_reject", "user", r["user_id"], r["new_name"])
    return {"ok": True}


class UserBody(BaseModel):
    username: str
    display_name: str
    password: str
    role: str = "worker"


@app.post("/api/users")
def add_user(body: UserBody, user=Depends(require("admin"))):
    if body.role not in auth.ROLE_LEVEL:
        raise HTTPException(400, "잘못된 권한")
    auth.check_password_rule(body.password)
    conn = connect()
    if conn.execute("SELECT 1 FROM users WHERE username=?", (body.username,)).fetchone():
        raise HTTPException(400, "이미 있는 아이디입니다")
    from .db import hash_password
    ph, salt = hash_password(body.password)
    cur = conn.execute(
        "INSERT INTO users(username,display_name,password_hash,salt,role,created_at,must_change_pw)"
        " VALUES(?,?,?,?,?,?,1)",
        (body.username, body.display_name, ph, salt, body.role, now()))
    conn.commit()
    log(conn, user["id"], "user_add", "user", cur.lastrowid, f"{body.username}/{body.role}")
    return {"ok": True, "id": cur.lastrowid}


@app.patch("/api/users/{uid}")
def edit_user(uid: int, body: dict, user=Depends(require("admin"))):
    conn = connect()
    tgt = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not tgt:
        raise HTTPException(404, "없는 사용자")
    # 마지막 관리자 보호
    if tgt["role"] == "admin" and auth.count_admins(conn) <= 1:
        if body.get("role") not in (None, "admin") or body.get("is_active") == 0:
            raise HTTPException(400, "마지막 관리자는 권한 변경·비활성화할 수 없습니다")
    allow = ["display_name", "role", "is_active"]
    f = [k for k in allow if k in body]
    if f:
        conn.execute(f"UPDATE users SET {','.join(k+'=?' for k in f)} WHERE id=?",
                     (*[body[k] for k in f], uid))
        conn.commit()
        log(conn, user["id"], "user_edit", "user", uid,
            json.dumps({k: body[k] for k in f}, ensure_ascii=False))
    if body.get("new_password"):
        auth.change_password(uid, None, body["new_password"], by_admin=True)
        # 0811: 관리자가 바꾼 비밀번호는 그대로 적용 — 다음 로그인 때 재변경을 강제하지 않는다
        conn.execute("UPDATE users SET must_change_pw=0 WHERE id=?", (uid,))
        conn.commit()
        log(conn, user["id"], "password_reset", "user", uid)
    return {"ok": True}


@app.delete("/api/users/{uid}")
def del_user(uid: int, user=Depends(require("admin"))):
    conn = connect()
    tgt = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not tgt:
        raise HTTPException(404, "없는 사용자")
    if uid == user["id"]:
        raise HTTPException(400, "자기 계정은 삭제할 수 없습니다")
    if tgt["role"] == "admin" and auth.count_admins(conn) <= 1:
        raise HTTPException(400, "마지막 관리자는 삭제할 수 없습니다")
    used = conn.execute("SELECT COUNT(*) c FROM videos WHERE reviewed_by=?", (uid,)).fetchone()["c"]
    if used:
        conn.execute("UPDATE users SET is_active=0 WHERE id=?", (uid,))
        conn.commit()
        log(conn, user["id"], "user_disable", "user", uid, f"검수 기록 {used}건 있어 비활성 처리")
        return {"ok": True, "mode": "disabled", "reason": f"검수 기록 {used}건이 있어 비활성 처리했습니다"}
    conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    conn.execute("DELETE FROM users WHERE id=?", (uid,))
    conn.commit()
    log(conn, user["id"], "user_delete", "user", uid, tgt["username"])
    return {"ok": True, "mode": "deleted"}


# ---------- 운영(디스크/백업/삭제) ----------
@app.get("/api/maint/disk")
def maint_disk(user=Depends(current_user)):
    d = mnt.disk_report()
    pathview.hide(d, user, ("work_dir",))                  # S5a: 관리자가 아니면 경로 값은 마지막 이름만
    pathview.hide_all(d["runs"], user, ("folder",))
    return d


@app.delete("/api/runs/{run_id}")
def delete_run(run_id: int, force: bool = False, user=Depends(require("admin"))):
    return mnt.delete_run(run_id, user["id"], force=force)


@app.post("/api/maint/cleanup")
def maint_cleanup(body: dict, user=Depends(require("admin"))):
    days = int(body.get("days", 30))
    return mnt.cleanup_old(days, user["id"],
                           only_frames=bool(body.get("only_frames", True)),
                           force=bool(body.get("force", False)))


@app.post("/api/maint/backup")
def maint_backup(user=Depends(require("admin"))):
    return mnt.backup(user["id"])


@app.get("/api/maint/backups")
def maint_backups(user=Depends(require("admin"))):
    return mnt.list_backups()


@app.delete("/api/maint/backups/{name}")
def maint_backup_del(name: str, user=Depends(require("admin"))):
    return mnt.delete_backup(name, user["id"])


# ---------- 선택 항목(등급/분야/구분) ----------
@app.get("/api/master/options")
def get_options(user=Depends(current_user)):
    conn = connect()
    return {"kinds": master.OPTION_KINDS, "items": master.option_rows(conn),
            "grouped": master.options(conn)}


@app.post("/api/master/options")
def add_option(body: dict, user=Depends(require("approver"))):
    kind, value = body.get("kind"), (body.get("value") or "").strip()
    if kind not in master.OPTION_KINDS or not value:
        raise HTTPException(400, "종류와 값을 확인하세요")
    conn = connect()
    try:
        oid = conn.execute("INSERT INTO option_items(kind,value,sort_order) VALUES(?,?,?)",
                           (kind, value, int(body.get("sort_order", 500)))).lastrowid
    except Exception:
        raise HTTPException(400, "이미 있는 값입니다")
    conn.commit()
    log(conn, user["id"], "option_add", "option", None, f"{kind}={value}")
    from . import rowundo as RU
    k = {"id": oid}
    return {"ok": True, "id": oid, **RU.done(conn, user["id"], "option", f"선택 항목 추가: {value}",
                                                          [RU.ins("option_items", k, RU.row(conn, "option_items", k))])}


@app.patch("/api/master/options/{oid}")
def edit_option(oid: int, body: dict, user=Depends(require("approver"))):
    conn = connect()
    f = [k for k in ("value", "sort_order", "is_active") if k in body]
    undo_id = None
    if f:
        from . import rowundo as RU
        b0 = RU.row(conn, "option_items", {"id": oid}) or {}
        conn.execute(f"UPDATE option_items SET {','.join(k+'=?' for k in f)} WHERE id=?",
                     (*[body[k] for k in f], oid))
        conn.commit()
        log(conn, user["id"], "option_edit", "option", oid, json.dumps(body, ensure_ascii=False))
        a0 = RU.row(conn, "option_items", {"id": oid}) or {}
        undo_id = RU.done(conn, user["id"], "option", f"선택 항목 수정: {b0.get('value')}",
                            [RU.upd("option_items", {"id": oid}, {k: b0.get(k) for k in f}, {k: a0.get(k) for k in f})])
    return {"ok": True, **(undo_id or {})}


@app.delete("/api/master/options/{oid}")
def del_option(oid: int, user=Depends(require("approver"))):
    conn = connect()
    r = conn.execute("SELECT * FROM option_items WHERE id=?", (oid,)).fetchone()
    if not r:
        raise HTTPException(404, "없는 항목")
    col = {"grade": "grade", "field": "field"}.get(r["kind"])
    used = 0
    if col:
        used = conn.execute(f"SELECT COUNT(*) c FROM species_master WHERE {col}=?",
                            (r["value"],)).fetchone()["c"]
    elif r["kind"] == "site_type":
        used = conn.execute("SELECT COUNT(*) c FROM site_master WHERE site_type=?",
                            (r["value"],)).fetchone()["c"]
    from . import rowundo as RU
    if used:
        conn.execute("UPDATE option_items SET is_active=0 WHERE id=?", (oid,))
        conn.commit()
        log(conn, user["id"], "option_disable", "option", oid, f"{r['value']} 사용중 {used}건")
        return {"ok": True, "mode": "disabled", "used": used,
                **RU.done(conn, user["id"], "option", f"선택 항목 숨김: {r['value']}",
                                     [RU.upd("option_items", {"id": oid}, {"is_active": r["is_active"]}, {"is_active": 0})])}
    conn.execute("DELETE FROM option_items WHERE id=?", (oid,))
    conn.commit()
    log(conn, user["id"], "option_delete", "option", oid, f"{r['kind']}={r['value']}")
    return {"ok": True, "mode": "deleted",
            **RU.done(conn, user["id"], "option", f"선택 항목 삭제: {r['value']}", [RU.dele("option_items", {"id": oid}, dict(r))])}


# ---------- 감사 로그 ----------
@app.get("/api/audit")
def list_audit(limit: int = 100, user=Depends(require("approver"))):
    conn = connect()
    return [dict(r) for r in conn.execute(
        "SELECT a.*, u.display_name FROM audit_log a LEFT JOIN users u ON u.id=a.user_id"
        " ORDER BY a.id DESC LIMIT ?", (limit,)).fetchall()]


# ---------- 실행 ----------
@app.get("/api/videos/scan")
def scan_folder(path: str = "", user=Depends(current_user)):
    p = (path or "").strip() or str(cfg.video_root)
    vids = P.list_videos(p)
    return {"path": str(p), "used_default": not (path or "").strip(),
            "exists": Path(p).exists(), "count": len(vids),
            "sample": [v.name for v in vids[:10]]}


@app.get("/api/videos/roots")
def video_roots(user=Depends(current_user)):
    """0831: [작업 선택]에서 고를 수 있는 입력 폴더 후보(관리자가 [설정 → 시스템]에서 지정).
    서버 배포에서 작업자가 임의 경로를 넣지 못하게 하려고, 화면은 이 목록만 라디오로 보여준다.
    영상 개수는 폴더가 클 수 있어 여기서 세지 않는다(화면이 /api/videos/scan 으로 따로 물어봄)."""
    return {"roots": [{**r, "exists": Path(r["path"]).exists()}
                      for r in cfg.video_roots()]}


def _root_of(folder: str):
    """0831: folder 가 허용된 입력 폴더(또는 그 하위)면 그 뿌리를, 아니면 None."""
    try:
        q = Path(folder).resolve()
    except Exception:
        return None
    for r in cfg.video_roots():
        try:
            root = Path(r["path"]).resolve()
        except Exception:
            continue
        if q == root or root in q.parents:
            return r
    return None


@app.get("/api/deps")
def api_deps(user=Depends(current_user)):
    d = P.check_deps()
    d["mock_config"] = cfg.mock_pipeline
    d["default_frame_mode"] = cfg.default_frame_mode   # 0826: config 로 정한 기본값
    return d


class RunBody(BaseModel):
    model_id: int
    input_dir: str
    frame_mode: str = "first"     # first = 0번 프레임만 / all
    fps_sample: float = 1


@app.post("/api/runs")
def create_run(body: RunBody, user=Depends(current_user)):
    if runner.status()["run_id"]:
        raise HTTPException(400, "이미 실행 중입니다")
    folder = (body.input_dir or "").strip() or str(cfg.video_root)
    # 0831: 화면(라디오)만이 아니라 서버에서도 막는다. 지정 폴더 밖은 실행 불가.
    if not _root_of(folder):
        raise HTTPException(403, "허용되지 않은 폴더입니다."
                                 " [설정 → 시스템]에서 지정한 영상 폴더만 실행할 수 있습니다.")
    p = Path(folder)
    if not p.exists():
        raise HTTPException(400, f"입력 폴더가 없습니다: {folder}")
    vids = P.list_videos(folder)
    if not vids:
        raise HTTPException(400, f"영상 파일이 없습니다: {folder}")
    conn = connect()
    dup = conn.execute("SELECT id FROM runs WHERE folder_path=? AND status='done'"
                       " ORDER BY id DESC LIMIT 1", (folder,)).fetchone()
    rid = runner.start_run(user["id"], body.model_id, folder,
                           {"frame_mode": body.frame_mode, "fps_sample": body.fps_sample})
    return {"run_id": rid, "total": len(vids), "folder": folder,
            "duplicate_of": dup["id"] if dup else None}


@app.get("/api/runs")
def list_runs(limit: int = 30, user=Depends(current_user)):
    conn = connect()
    rows = conn.execute(
        "SELECT r.*, u.display_name AS starter, m.name AS model_name, m.version AS model_version"
        " FROM runs r LEFT JOIN users u ON u.id=r.started_by"
        " LEFT JOIN models m ON m.id=r.model_id ORDER BY r.id DESC LIMIT ?", (limit,)).fetchall()
    out = [dict(r) for r in rows]
    names = pathview.run_names(conn, [r["id"] for r in out])     # S5a: 화면은 folder_name 만 쓴다
    for r in out:
        r["folder_name"] = names.get(r["id"], "")
    return pathview.hide_all(out, user)


# ---------- 기존 결과 가져오기 ----------
@app.get("/api/import/inspect")
def import_inspect(path: str = "", user=Depends(current_user)):
    """가져오기 전 결과 폴더 검사"""
    return importer.inspect(path)


class ImportBody(BaseModel):
    path: str


@app.post("/api/import")
def import_result(body: ImportBody, user=Depends(current_user)):
    info = importer.inspect(body.path)
    if not info["exists"]:
        raise HTTPException(400, "폴더가 없습니다")
    if not info["summary"]:
        raise HTTPException(400, "summary.json 이 없습니다")
    if info.get("error"):
        raise HTTPException(400, info["error"])
    try:
        return importer.do_import(body.path, user["id"])
    except Exception as e:
        raise HTTPException(400, f"가져오기 실패: {e}")


@app.get("/api/runs/current")
def current_run(user=Depends(current_user)):
    st_ = runner.status()
    if not st_["run_id"]:
        return {"running": False}
    conn = connect()
    r = conn.execute("SELECT * FROM runs WHERE id=?", (st_["run_id"],)).fetchone()
    d = dict(r) if r else {}
    if r:
        d["folder_name"] = pathview.run_names(conn, [r["id"]]).get(r["id"], "")
    return {"running": True, "message": st_["message"], **pathview.hide(d, user)}


@app.post("/api/runs/cancel")
def cancel_run(user=Depends(current_user)):
    runner.cancel()
    return {"ok": True}


# ---------- 결과 ----------
# 0813: anomaly_json(영상당 평균 20KB, 실행당 수십 MB)을 매 호출마다 읽고 파싱하면
# 973건 기준 ~1초가 걸린다. 홈·검토·보류·내보내기 모두 이 API를 부르니 메뉴 전환이
# 그만큼 굼떠진다. 실행이 끝난 뒤에는 바뀌지 않는 파생값이므로 프로세스 캐시에 둔다.
# (검토 상태·확정 종 등 바뀌는 값은 캐시하지 않고 매번 가벼운 컬럼으로 읽는다)
_VID_DERIVED = {}   # video_id -> {counts, folder, rel_dir, multi_*, n_anomalies, ...}


def _load_video_derived(conn, ids, run_root):
    """anomaly_json 등 무거운 컬럼에서 불변 파생값을 계산해 캐시에 채운다."""
    for i in range(0, len(ids), 500):          # SQLite 변수 개수 한도(999) 대비
        chunk = ids[i:i + 500]
        rows = conn.execute(
            "SELECT id, count_json, anomaly_json, src_path FROM videos"
            f" WHERE id IN ({','.join('?' * len(chunk))})", chunk).fetchall()
        for r in rows:
            d = {}
            try: d["counts"] = canon_counts(json.loads(r["count_json"] or "{}"))
            except Exception: d["counts"] = {}
            # 원본이 들어있던 폴더 = 사람이 미리 나눠 둔 정답 카테고리.
            sp_norm = (r["src_path"] or "").replace("\\", "/")
            parts = sp_norm.split("/")
            d["folder"] = parts[-2] if len(parts) >= 2 else None
            # 실행 루트 아래 어느 하위 폴더인지 ("" = 루트 바로 아래). 트리 표시용.
            if run_root and sp_norm.lower().startswith(run_root.lower() + "/"):
                d["rel_dir"] = "/".join(sp_norm[len(run_root) + 1:].split("/")[:-1])
            else:
                d["rel_dir"] = d["folder"] or ""
            try:
                meta = json.loads(r["anomaly_json"] or "{}")
            except Exception:
                meta = {}
            # '다종 공존' 은 영상 어딘가에 두 종이 있는 것이 아니라
            # 한 프레임 안에 두 종이 같이 잡힌 것을 뜻해야 검토에 쓸모가 있다.
            multi = [f.get("idx") for f in (meta.get("frames") or [])
                     if len({b.get("cls") for b in (f.get("boxes") or []) if b.get("cls")}) >= 2]
            d["multi_frames"] = len(multi)
            d["multi_first"] = multi[0] if multi else None
            anos = meta.get("items", [])
            d["n_anomalies"] = len(anos)
            d["anomaly_species"] = sorted({display(a.get("species"), a.get("species_ko"))
                                           for a in anos if a.get("species") or a.get("species_ko")})
            d["max_count"] = max(d["counts"].values(), default=0)
            _VID_DERIVED[r["id"]] = d


@app.get("/api/runs/{run_id}/videos")
def run_videos(run_id: int, response: Response, status: str = "", species: str = "",
               max_confidence: float = 0, limit: int = 0, offset: int = 0, user=Depends(current_user)):
    """S4: limit · offset(없으면 0831 처럼 전체) — 총 개수는 X-Total-Count 헤더.
    행마다 종별 썸네일(thumbs) · 카메라 · 자동 처리 가능(auto_ok)을 덧붙인다."""
    conn = connect()
    species = canon(species) or ""        # S2: 옛 이름으로 걸어도 같은 종으로
    # 0812: 좌측 폴더 트리용 — 실행 루트 기준 상대 경로를 함께 내려준다
    run_row = conn.execute("SELECT folder_path FROM runs WHERE id=?", (run_id,)).fetchone()
    run_root = ((run_row["folder_path"] or "") if run_row else "").replace("\\", "/").rstrip("/")
    q = ("SELECT id,filename,dominant,category,confidence,n_frames,peak_frame,"
         "status,final_species,final_count,reviewed_by,reviewed_at,shot_at"
         " FROM videos WHERE run_id=?")
    args = [run_id]
    if status:
        if status == "pending":
            q += " AND (status IS NULL OR status='pending')"
        else:
            q += " AND status=?"; args.append(status)
    if max_confidence:
        q += " AND confidence<=?"; args.append(max_confidence)
    q += " ORDER BY confidence ASC, filename"
    rows = conn.execute(q, args).fetchall()

    missing = [r["id"] for r in rows if r["id"] not in _VID_DERIVED]
    if missing:
        _load_video_derived(conn, missing, run_root)

    users = {u["id"]: u["display_name"] for u in conn.execute("SELECT id,display_name FROM users")}
    out = []
    for r in rows:
        d = dict(r)
        d.update(_VID_DERIVED.get(d["id"], {}))
        d["dominant_ko"] = video_name(d["dominant"])
        d["status"] = d.get("status") or "pending"
        d["species_final"] = d.get("final_species") or d["dominant_ko"]
        if d["final_count"] is None:
            d["count_final"] = (d.get("counts") or {}).get(d["species_final"])
        else:
            d["count_final"] = d["final_count"]
        d["reviewer"] = users.get(d.get("reviewed_by"))
        if species and d["species_final"] != species:
            continue
        out.append(d)
    # ---- S4: 페이지 · 썸네일 · 카메라 · 자동 처리 가능 ----
    response.headers["X-Total-Count"] = str(len(out))
    if limit and limit > 0:
        out = out[max(offset, 0): max(offset, 0) + limit]
    if out:
        from . import lists, rules
        ctx = rules.context(conn)
        th = lists._thumbs(conn, [d["id"] for d in out])
        extra = {r["id"]: r for r in conn.execute(
            f"SELECT id, camera_id, count_json, media_kind FROM videos WHERE id IN ({','.join('?' * len(out))})",
            [d["id"] for d in out])}
        cams = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}
        for d in out:
            e = extra.get(d["id"])
            d["thumbs"] = th.get(d["id"], [])
            d["camera_id"] = e["camera_id"] if e else None
            d["camera"] = cams.get(d["camera_id"])
            d["media_kind"] = (e["media_kind"] if e else None) or "video"
            d["auto_ok"] = rules.auto_eligible({"status": d["status"], "dominant": d["dominant"],
                                                "confidence": d["confidence"],
                                                "count_json": e["count_json"] if e else "{}"}, ctx)
    return out


@app.on_event("startup")
def _prewarm_video_cache():
    """서버 기동 직후 백그라운드에서 파생값 캐시를 채운다 — 첫 메뉴 클릭부터 빠르게."""
    import threading

    def work():
        try:
            conn = connect()
            for run in conn.execute("SELECT id, folder_path FROM runs").fetchall():
                root = (run["folder_path"] or "").replace("\\", "/").rstrip("/")
                ids = [r["id"] for r in conn.execute(
                    "SELECT id FROM videos WHERE run_id=?", (run["id"],)).fetchall()
                    if r["id"] not in _VID_DERIVED]
                if ids:
                    _load_video_derived(conn, ids, root)
        except Exception:
            pass                     # 캐시는 어차피 첫 호출 때 채워진다

    threading.Thread(target=work, daemon=True).start()


@app.get("/api/videos/{video_id}")
def video_detail(video_id: int, user=Depends(current_user)):
    conn = connect()
    r = conn.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    if not r:
        raise HTTPException(404, "없는 영상")
    d = dict(r)
    try: d["counts"] = canon_counts(json.loads(d.pop("count_json") or "{}"))
    except Exception: d["counts"] = {}
    meta = {}
    try: meta = json.loads(d.pop("anomaly_json") or "{}")
    except Exception: pass
    d["anomalies"] = meta.get("items", [])
    d["frames"] = meta.get("frames", [])
    for f in d["frames"]:                 # S2: 판독 당시의 옛 이름을 새 이름으로
        for b in (f.get("boxes") or []):
            if b.get("cls") or b.get("cls_ko"):
                b["cls_ko"] = display(b.get("cls"), b.get("cls_ko"))
    for a in d["anomalies"]:
        if a.get("species") or a.get("species_ko"):
            a["species_ko"] = display(a.get("species"), a.get("species_ko"))
    d["sub"] = meta.get("sub", "")

    # ---- 화면의 '이동' 버튼용 ----------------------------------------
    # frame_counts 가 없는 예전 실행은 frames 에서 직접 센다.
    counts = meta.get("frame_counts") or [len(f.get("boxes") or [])
                                          for f in d["frames"]]
    d["frame_counts"] = counts
    if counts:
        d["peak_frame"] = int(max(range(len(counts)), key=lambda i: counts[i]))
        d["peak_boxes"] = int(counts[d["peak_frame"]])
    else:
        d["peak_frame"] = d.get("peak_frame") or 0
        d["peak_boxes"] = 0

    # 우세종이 아닌 종이 나온 프레임 (확신도 높은 순)
    dom_ko = video_name(d["dominant"])
    jumps = []
    for a in d["anomalies"]:
        hits = a.get("hits")
        if not hits:
            if a.get("frame") is None:      # 가져온 결과는 위치 정보가 없다
                continue
            hits = [{"frame": a["frame"], "box": a.get("box"), "conf": a.get("conf")}]
        jumps.append({"species": a.get("species"),
                      "species_ko": display(a.get("species"), a.get("species_ko")),
                      "hits": hits, "n_frames": a.get("n_frames") or len(hits)})
    d["jumps"] = jumps
    d["dominant_ko_for_jump"] = dom_ko
    # -----------------------------------------------------------------
    d["dominant_ko"] = video_name(d["dominant"])
    from . import boxes                    # S4: 박스에 det_id · 최종 종 · 삭제 표시, 사람이 그린 박스
    boxes.overlay_frames(conn, video_id, d["frames"])
    d["error"] = meta.get("error")
    d["imported"] = bool(meta.get("imported"))
    d["name_count"] = meta.get("name_count")   # 파일명 끝 _N (사람 검수 마리수)
    from .records import active_observations   # 0927: 확정 결과(세부 종) — 상세 창 박스 라벨을 세부 종으로
    d["final"] = [{"species": o["species"], "count": o["count"], "sub": o.get("sub_ktsn"), "sub_name": o.get("sub_name")}
                  for o in active_observations(conn, video_id)]
    return pathview.hide(d, user)               # S5a: 관리자가 아니면 경로 칸은 파일 이름만


@app.get("/frames/{sub}/{name}/{fname}")
def frame_image(sub: str, name: str, fname: str, request: Request):
    if cfg.is_server:          # C3: 인터넷에 열린 서버 — 프레임도 로그인해야 본다
        current_user(request)
    if sub.startswith("ext"):
        # 가져온 결과: 원본 폴더의 frames/ 를 그대로 서빙
        try:
            rid = int(sub[3:])
        except ValueError:
            raise HTTPException(404, "이미지 없음")
        conn = connect()
        r = conn.execute("SELECT import_path FROM runs WHERE id=?", (rid,)).fetchone()
        if not r or not r["import_path"]:
            raise HTTPException(404, "이미지 없음")
        root = (cfg.import_root(r["import_path"]) / "frames").resolve()
        p = (root / name / fname).resolve()
        if not str(p).startswith(str(root)) or not p.exists():
            raise HTTPException(404, "이미지 없음")
        return FileResponse(p)
    p = cfg.frames_dir / sub / name / fname
    if not p.exists():
        from .archive import virtual_frame        # C3: 서버 판독 프레임은 보관소에
        p = virtual_frame(f"{name}/{fname}")
        if p is None:
            raise HTTPException(404, "이미지 없음")
        return FileResponse(p, media_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=31536000, immutable"})
    return FileResponse(p)


# ---------- 내보내기 ----------
class ExportBody(BaseModel):
    run_id: int
    out_dir: str
    pattern: str = "{종}_{번호}"
    start_index: int = 0
    pad: int = 0
    group_by_species: bool = True
    include_background: bool = False
    mode: str = "copy"


@app.post("/api/export/preview")
def export_preview(body: ExportBody, user=Depends(current_user)):
    plan = runner.preview_export(body.run_id, body.dict())
    return {"total": len(plan),
            "will_export": sum(1 for p in plan if not p.get("skip")),
            "skipped": sum(1 for p in plan if p.get("skip")),
            "items": pathview.hide_all(plan[:200], user, ("src",))}   # S5a: 원본 경로는 관리자만


@app.post("/api/export")
def export_run(body: ExportBody, user=Depends(current_user)):
    if not body.out_dir.strip():
        raise HTTPException(400, "출력 폴더를 지정하세요")
    return runner.do_export(body.run_id, body.out_dir, body.dict(), user["id"])


# ---------- 보고서(엑셀) ----------
@app.get("/api/runs/{run_id}/report/preview")
def report_preview(run_id: int, user=Depends(current_user)):
    d = report.build_rows(run_id, only_confirmed=True)
    return {"headers": report.HEADERS, "rows": d["rows"][:100],
            "count": d["count"], "warnings": d["warnings"]}


class ReportBody(BaseModel):
    run_id: int
    out_path: str


@app.post("/api/report")
def make_report(body: ReportBody, user=Depends(current_user)):
    if not body.out_path.strip():
        raise HTTPException(400, "저장 경로를 지정하세요")
    r = report.write_file(body.run_id, body.out_path.strip())
    conn = connect()
    log(conn, user["id"], "report", "run", body.run_id, f"{r['path']} ({r['count']}건)")
    return r


# ---------- 폴더 탐색 ----------
# 0831: 서버 파일시스템을 통째로 훑는 API 라 관리자로 제한한다.
#   작업자는 [작업 선택]의 라디오(= /api/videos/roots)로만 폴더를 고른다.
@app.get("/api/browse")
def api_browse(path: str = "", user=Depends(require("admin"))):
    return browse.listdir(path)


@app.get("/api/dialog/folder")
def api_dialog_folder(start: str = "", user=Depends(require("admin"))):
    """0826: 서버(같은 PC)에서 윈도우 기본 폴더 선택창을 띄운다. 윈도우가 아니면 supported=false.
    0831: 서버 배포에서는 창이 서버 콘솔에 떠서 쓸 수 없다 → 관리자 전용."""
    from . import windlg
    return windlg.pick_folder(start or None)


@app.get("/api/dialog/origin")
def api_dialog_origin(title: str = "", start: str = "", multi: int = 0, user=Depends(current_user)):
    """0927b(사용자 17:54 #12): 조사원 PC 프로그램(mode agent)만 — 그 PC 에서 윈도우 폴더 선택창을 띄워 원본 폴더를 고른다
    (창이 그 사람 화면에 뜬다). 서버 · 한 PC 모드는 없음(404 — 서버 콘솔에 창이 뜨는 /api/dialog/folder 는 관리자 전용 그대로)"""
    if not cfg.is_agent:
        raise HTTPException(404, "Not Found")
    from . import windlg
    return windlg.pick_folder(start or None, (title or "원본 영상 폴더 선택")[:60], bool(multi))   # 0928(04:51) multi = 올릴 폴더 여러 개


@app.get("/api/browse/sites")
def api_browse_sites(root: str, user=Depends(require("admin"))):
    return browse.subfolders_with_videos(root)


# ---------- 마스터: 종 ----------
@app.get("/api/master/species")
def list_species(detail: int = 0, user=Depends(current_user)):
    conn = connect()
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM species_master ORDER BY is_active DESC, sort_order, name_ko").fetchall()]
    from . import ksl                          # 0926: 표준 목록 대조 · 세부 종 수
    subn = ksl.counts(conn)
    for r in rows:
        r["sub_count"] = subn.get(r["code"]) if r["code"] in ksl.SUB_SCOPE else None
        r["ksl"] = ksl.check(conn, r)
    opt = master.options(conn)
    extra = _species_detail(conn, rows) if detail else {}
    return {"items": rows, **extra, "grades": opt.get("grade", []), "fields": opt.get("field", []),
            "ksl": ksl.meta(conn),
            "site_types": opt.get("site_type", []),
            # 0921: 화면 세 곳에 흩어져 있던 보호종 목록을 여기서 한 번에 내려준다
            "protected": master.protected_map(conn),
            "freq": ksl.freq_species(conn, user["id"])}        # 0927 #10: 종 창 맨 위 「자주 고른 종」


def _species_detail(conn, rows) -> dict:
    """0927b(사용자 17:54 #11): 설정 › 종 목록 — AI 모델이 아는 종(model) · 모르는 종을 나누고, 종 목록에 없이 조사기록에만
    있는 이름(검수 때 「기타 (직접 입력)」로 넣은 종)도 보여 준다. 모델 = 지금 GPU 서버에 올라온 모델의 클래스(없으면 모델 클래스명 칸)"""
    known = None
    try:
        from .inference.engine import ops as _ops
        o = _ops()
        if o is not None and o.status().get("ready"):
            known = set(o.classes())
    except Exception:
        known = None
    for r in rows:
        r["model"] = bool((r["code"] and r["code"] in known) or r["name_ko"] in known) if known is not None else bool(r["code"])
    names = {r["name_ko"] for r in rows}
    free = []
    for r in conn.execute("SELECT species, COUNT(*) n, MAX(sci_name) sci_name, MAX(grade) grade, MAX(natmon) natmon,"
                          " MAX(field) field FROM observations WHERE free_name=1 AND retracted_at IS NULL"
                          " GROUP BY species ORDER BY n DESC, species"):
        if r["species"] and r["species"] not in names:
            free.append({"name_ko": r["species"], "n": r["n"], "sci_name": r["sci_name"], "grade": r["grade"],
                         "natmon": r["natmon"] or 0, "field": r["field"]})
    return {"free": free, "model_live": known is not None}


@app.post("/api/master/species")
def add_species(body: dict, user=Depends(require("approver"))):
    conn = connect()
    if not body.get("name_ko"):
        raise HTTPException(400, "종명을 입력하세요")
    cur = conn.execute(
        "INSERT INTO species_master(code,name_ko,sci_name,grade,field,sort_order,updated_by,updated_at,natmon,ksl_code)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (body.get("code") or None, body["name_ko"], body.get("sci_name"),
         body.get("grade", "해당없음"), body.get("field", "포유류"),
         int(body.get("sort_order", 999)), user["id"], now(), 1 if body.get("natmon") else 0,
         body.get("ksl_code") or None))
    conn.commit()
    log(conn, user["id"], "species_add", "species", cur.lastrowid, body["name_ko"])
    from .species import set_names_from     # S4
    set_names_from(conn)
    from . import rowundo as RU
    k = {"id": cur.lastrowid}
    return {"ok": True, "id": cur.lastrowid, **RU.done(conn, user["id"], "species", f"종 추가: {body['name_ko']}",
                                                                   [RU.ins("species_master", k, RU.row(conn, "species_master", k))])}


@app.patch("/api/master/species/{sid}")
def edit_species(sid: int, body: dict, user=Depends(require("approver"))):
    """S4: 이름을 바꾸면 검수 중인 값(영상 확정 종 · 개체수 표 · 베스트 컷 · 썸네일 · 박스 · 학습 후보)도
    정확히 같은 이름끼리 함께 바꾼다(조사기록은 스냅샷이라 그대로, 바꾸기 전 DB 사본). 응답에 renamed 추가."""
    from . import masteredit, rowundo as RU
    conn = connect()
    b0 = RU.row(conn, "species_master", {"id": sid})
    try:
        out = masteredit.edit_species(conn, sid, body, user["id"])
    except masteredit.MasterError as e:
        raise HTTPException(e.status, str(e))
    a0 = RU.row(conn, "species_master", {"id": sid})
    ks = [k for k in body if b0 and a0 and k in a0 and b0.get(k) != a0.get(k)]
    if ks:                                     # 0928(03:07): 되돌리기 = 같은 함수로 전 값(이름을 바꿨으면 검수 값도 함께 되돌림)
        name = f"{b0['name_ko']} → {a0['name_ko']}" if "name_ko" in ks else a0["name_ko"]
        what = "숨김" if ks == ["is_active"] and not a0["is_active"] else ("다시 사용" if ks == ["is_active"] else "수정")
        out.update(RU.done(conn, user["id"], "species", f"종 목록 {what}: {name}",
                                   [{"t": "call", "fn": "species_edit", "sid": sid, "before": {k: b0[k] for k in ks},
                                     "after": {k: a0[k] for k in ks}}]))
    return out


@app.delete("/api/master/species/{sid}")
def del_species(sid: int, user=Depends(require("approver"))):
    conn = connect()
    r = conn.execute("SELECT * FROM species_master WHERE id=?", (sid,)).fetchone()
    if not r:
        raise HTTPException(404, "없는 종")
    used = conn.execute("SELECT COUNT(*) c FROM videos WHERE final_species=?",
                        (r["name_ko"],)).fetchone()["c"]
    from . import rowundo as RU
    if used or r["code"]:
        conn.execute("UPDATE species_master SET is_active=0 WHERE id=?", (sid,))
        conn.commit()
        why = f"검수 기록 {used}건" if used else "모델 클래스와 연결됨"
        log(conn, user["id"], "species_disable", "species", sid, f"{r['name_ko']} ({why})")
        from .species import set_names_from   # S4
        set_names_from(conn)
        return {"ok": True, "mode": "disabled", "reason": why,
                **RU.done(conn, user["id"], "species", f"종 목록 숨김: {r['name_ko']}",
                                     [RU.upd("species_master", {"id": sid}, {"is_active": r["is_active"]}, {"is_active": 0})])}
    conn.execute("DELETE FROM species_master WHERE id=?", (sid,))
    conn.commit()
    log(conn, user["id"], "species_delete", "species", sid, r["name_ko"])
    from .species import set_names_from
    set_names_from(conn)
    return {"ok": True, "mode": "deleted",
            **RU.done(conn, user["id"], "species", f"종 목록 삭제: {r['name_ko']}", [RU.dele("species_master", {"id": sid}, dict(r))])}


# ---------- 마스터: 조사지점 ----------
@app.get("/api/master/sites")
def list_sites(user=Depends(current_user)):
    conn = connect()
    return [dict(r) for r in conn.execute(
        "SELECT * FROM site_master ORDER BY is_active DESC, folder_name").fetchall()]


@app.post("/api/master/sites")
def add_site(body: dict, user=Depends(current_user)):
    """0927(사용자 17:54) · 0928(03:09): 조사지점 추가 · 고치기 · 숨기기 · 삭제는 모든 계정"""
    conn = connect()
    body = {**body, "folder_name": str(body.get("folder_name") or "").strip(), "site_code": str(body.get("site_code") or "").strip()}
    if not body.get("folder_name") or not body.get("site_code"):
        raise HTTPException(400, "폴더명과 대상지코드는 필수입니다")
    if conn.execute("SELECT 1 FROM site_master WHERE folder_name=?", (body["folder_name"],)).fetchone():
        raise HTTPException(409, f"「{body['folder_name']}」은(는) 이미 있는 조사지점입니다")
    try:
        cur = conn.execute(
            "INSERT INTO site_master(folder_name,site_code,site_type,pos_x,pos_y,note,updated_by,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (body["folder_name"], body["site_code"], body.get("site_type", "탐방로"),
             body.get("pos_x"), body.get("pos_y"), body.get("note"), user["id"], now()))
    except Exception as e:
        raise HTTPException(400, f"등록 실패(중복 폴더명?): {e}")
    conn.commit()
    log(conn, user["id"], "site_add", "site", cur.lastrowid, body["folder_name"])
    from . import rowundo as RU
    k = {"id": cur.lastrowid}
    return {"ok": True, "id": cur.lastrowid, **RU.done(conn, user["id"], "site", f"조사지점 추가: {body['folder_name']}",
                                                                   [RU.ins("site_master", k, RU.row(conn, "site_master", k))])}


@app.patch("/api/master/sites/{sid}")
def edit_site(sid: int, body: dict, user=Depends(current_user)):     # 0928(사용자 03:09): 고치기 · 숨기기도 모든 계정
    from . import rowundo as RU
    conn = connect()
    allow = ["folder_name", "site_code", "site_type", "pos_x", "pos_y", "note", "is_active"]
    f = [k for k in allow if k in body]
    if not f:
        return {"ok": True}
    b0 = RU.row(conn, "site_master", {"id": sid})
    if not b0:
        raise HTTPException(404, "없는 지점")
    if "folder_name" in f:
        nm = str(body.get("folder_name") or "").strip()
        if not nm:
            raise HTTPException(400, "폴더명은 필수입니다")
        if conn.execute("SELECT 1 FROM site_master WHERE folder_name=? AND id!=?", (nm, sid)).fetchone():
            raise HTTPException(409, f"「{nm}」은(는) 이미 있는 조사지점입니다")
        body = {**body, "folder_name": nm}
    conn.execute(f"UPDATE site_master SET {','.join(k+'=?' for k in f)},"
                 " updated_by=?, updated_at=? WHERE id=?",
                 (*[body[k] for k in f], user["id"], now(), sid))
    conn.commit()
    log(conn, user["id"], "site_edit", "site", sid, None)
    a0 = RU.row(conn, "site_master", {"id": sid})
    ks = [k for k in f if b0.get(k) != a0.get(k)]
    what = ("숨김" if not a0["is_active"] else "다시 사용") if ks == ["is_active"] else "수정"
    return {"ok": True, **(RU.done(conn, user["id"], "site", f"조사지점 {what}: {b0['folder_name']}",
                                   [RU.upd("site_master", {"id": sid}, {k: b0[k] for k in ks}, {k: a0[k] for k in ks})]) if ks else {})}


@app.post("/api/master/sites/import")
def import_sites(file: UploadFile = File(...), dry_run: bool = Form(True), user=Depends(current_user)):
    """S4 C-9 [조사지점 엑셀 등록] — 폴더명 · 대상지코드 · 대상지구분 · 위치_X · 위치_Y · 비고.
    dry_run(기본) = 미리보기(새 지점 · 바뀔 칸 · 오류), false = 적용(audit_log · 기존 지점을 고치면 DB 사본).
    0927: 관리자가 아니면 새 지점만 더한다 — 있는 지점을 바꿀 줄은 skipped(관리자만 고침)"""
    from . import masteredit
    conn = connect()
    try:
        items = masteredit.parse_sites(file.file.read(), file.filename)
        plan = masteredit.plan_sites(conn, items)
    except masteredit.MasterError as e:
        raise HTTPException(e.status, str(e))
    plan["skipped"] = []                   # 0928(사용자 03:09): 있는 지점 고치기도 모든 계정
    out = {"rows": len(items), **plan}
    if not dry_run:
        if plan["errors"]:
            raise HTTPException(400, {"message": "오류가 있는 줄을 고친 뒤 다시 올려 주세요", **out})
        from . import rowundo as RU
        before = {e["id"]: RU.row(conn, "site_master", {"id": e["id"]}) for e in plan["update"]}
        out.update(masteredit.apply_sites(conn, plan, user["id"]))
        ops = []                               # 0928(03:07): 엑셀 등록도 한 번에 되돌리기
        for e in plan["new"]:
            r = conn.execute("SELECT id FROM site_master WHERE folder_name=?", (e["folder_name"],)).fetchone()
            if r:
                ops.append(RU.ins("site_master", {"id": r["id"]}, RU.row(conn, "site_master", {"id": r["id"]})))
        for e in plan["update"]:
            b0, a0 = before[e["id"]], RU.row(conn, "site_master", {"id": e["id"]})
            ks = [k for k in a0 if k not in RU.SKIP_CMP and b0.get(k) != a0.get(k)]
            if ks:
                ops.append(RU.upd("site_master", {"id": e["id"]}, {k: b0[k] for k in ks}, {k: a0[k] for k in ks}))
        out.update(RU.done(conn, user["id"], "site", f"조사지점 엑셀 등록: 새 {len(plan['new'])} · 고침 {len(plan['update'])}", ops))
    return out


@app.delete("/api/master/sites/{sid}")
def del_site(sid: int, user=Depends(current_user)):                     # 0928(사용자 #3 · 03:09): 추가 · 고치기 · 숨기기 · 삭제 모두 모든 계정
    """0927(사용자 17:54): 조사지점 삭제 — 0928 #3 부터 모든 계정. 그 지점으로 남은 조사기록 · 검수 안 한 영상이 있으면 지우지 않고 409 —
    detail {message, observations, videos, camera_id, name}: 화면이 「조사기록에서 대상지를 바꾸세요」 + 바로가기(그 카메라만)를 띄운다.
    없으면 지점 · 별칭 · 설치 기록을 지운다(숨기기는 PATCH is_active)"""
    from . import masteredit, rowundo as RU
    conn = connect()
    k = {"camera_id": sid}                     # 0928(03:07): 되돌리기 — 별칭 · 설치 기록까지 다시 넣는다
    ops = [RU.dele("camera_alias", {"alias": x["alias"]}, x) for x in RU.rows(conn, "camera_alias", k)] + \
          [RU.dele("camera_deployments", {"id": x["id"]}, x) for x in RU.rows(conn, "camera_deployments", k)]
    site = RU.row(conn, "site_master", {"id": sid})
    try:
        out = masteredit.delete_site(conn, sid, user["id"])
    except masteredit.MasterError as e:
        raise HTTPException(e.status, e.detail or str(e))
    out.update(RU.done(conn, user["id"], "site", f"조사지점 삭제: {site['folder_name']}",
                               ops + [RU.dele("site_master", {"id": sid}, site)]))
    return out


# ---------- 마스터: 기관 ----------
@app.get("/api/master/org")
def get_org(user=Depends(current_user)):
    return master.org(connect())


@app.put("/api/master/org")
def set_org(body: dict, user=Depends(require("approver"))):
    from . import rowundo as RU
    conn = connect()
    before = {k: RU.row(conn, "org_settings", {"key": k}) for k in body}
    for k, v in body.items():
        conn.execute("INSERT INTO org_settings(key,value) VALUES(?,?)"
                     " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(v)))
    conn.commit()
    log(conn, user["id"], "org_edit", "org", None, json.dumps(body, ensure_ascii=False))
    ops = []
    for k in body:
        a0 = RU.row(conn, "org_settings", {"key": k})
        b0 = before[k]
        if b0 is None:
            ops.append(RU.ins("org_settings", {"key": k}, a0))
        elif b0 != a0:
            ops.append(RU.upd("org_settings", {"key": k}, {"value": b0["value"]}, {"value": a0["value"]}))
    return {"ok": True, **RU.done(conn, user["id"], "org", "기관 정보 수정", ops)}


# ---------- 검토(확인/보류/수정) ----------
class ReviewBody(BaseModel):
    status: str | None = None          # confirmed / hold / pending
    species: str | None = None         # 종명(한국어)
    count: int | None = None
    shot_at: str | None = None
    note: str | None = None
    # ---- S2: 추가만 (없으면 0831 과 똑같이 동작) ----
    items: list[dict] | None = None    # 여러 종 확정 [{"species":..,"count":..}] — 야장은 종마다 한 행
    source: str | None = None          # manual(기본) | batch | scan | import
    batch_id: str | None = None        # 일괄 처리 묶음 — 묶음 단위 되돌리기(N-2)
    hold_reason: str | None = None     # codes.HOLD_REASONS 의 키. 없으면 note 「사유 · 메모」에서 읽는다
    # ---- S4: 추가만 ----
    hold_memo: str | None = None       # 보류 메모(R-31 선택 창). 없으면 note 에서 읽는다


def _apply_review(conn, v, body: ReviewBody, user) -> dict:
    """영상 한 편의 검수 결과 저장 + S2 기록(조사기록 · 변경 이력 · 보류 요청).
    S4: 본체는 app/reviewing.py(동작 하나 = 되돌리기 묶음 하나, 응답에 undo_id 추가).
    커밋은 부르는 쪽에서 한다 — 영상 UPDATE 와 기록이 한 트랜잭션."""
    from . import reviewing
    try:
        return reviewing.apply_review(
            conn, v, user["id"], status=body.status, species=body.species, count=body.count,
            shot_at=body.shot_at, note=body.note, items=body.items, source=body.source,
            batch_id=body.batch_id, hold_reason=body.hold_reason, hold_memo=body.hold_memo)
    except reviewing.ReviewError as e:
        raise HTTPException(400, str(e))


@app.patch("/api/videos/{video_id}/review")
def review_video(video_id: int, body: ReviewBody, user=Depends(current_user)):
    conn = connect()
    v = conn.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    if not v:
        raise HTTPException(404, "없는 영상")
    try:
        extra = _apply_review(conn, v, body, user)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"ok": True, **extra}


class BulkBody(BaseModel):
    run_id: int
    min_confidence: float = 0.8
    species: str | None = None     # 특정 종만
    only_pending: bool = True


@app.post("/api/review/bulk-confirm")
def bulk_confirm(body: BulkBody, user=Depends(current_user)):
    from . import records, reviewing
    conn = connect()
    q = "SELECT * FROM videos WHERE run_id=? AND confidence>=?"
    args = [body.run_id, body.min_confidence]
    if body.only_pending:
        q += " AND (status IS NULL OR status='pending')"
    rows = conn.execute(q, args).fetchall()
    n = 0
    want = canon(body.species) if body.species else None
    batch_id = f"bulk-{now().replace('-', '').replace(':', '')}-{user['id']}"
    try:
        for r in rows:
            sp = video_name(r["dominant"])
            if want and sp != want:
                continue
            if is_empty(sp):              # 0831 과 같이 빈영상은 이 경로로 확정하지 않는다
                continue
            cnt = None
            try:
                cnt = canon_counts(json.loads(r["count_json"] or "{}")).get(sp)
            except Exception:
                pass
            grp = records.new_grp()                 # S4: 영상마다 되돌리기 묶음(묶음 전체는 batch_id)
            before = reviewing.snapshot(conn, r["id"])
            conn.execute("UPDATE videos SET status='confirmed', final_species=?, final_count=?,"
                         " reviewed_by=?, reviewed_at=? WHERE id=?",
                         (sp, cnt, user["id"], now(), r["id"]))
            nv = conn.execute("SELECT * FROM videos WHERE id=?", (r["id"],)).fetchone()
            if (r["status"] or "pending") == "hold":
                records.resolve_hold(conn, r["id"], user["id"], "confirmed", grp=grp)
            records.record_confirm(conn, nv, records.default_items(nv, sp, cnt), user["id"],
                                   "batch", batch_id, nv["review_note"], grp=grp)
            reviewing.log_review(conn, r["id"], before, user["id"], batch_id, grp)
            n += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    log(conn, user["id"], "bulk_confirm", "run", body.run_id,
        f"신뢰도>={body.min_confidence} {body.species or '전체'} → {n}건")
    return {"ok": True, "confirmed": n, "batch_id": batch_id}


@app.get("/api/runs/{run_id}/summary")
def run_summary(run_id: int, user=Depends(current_user)):
    conn = connect()
    rows = conn.execute(
        "SELECT status, COUNT(*) c FROM videos WHERE run_id=? GROUP BY status", (run_id,)).fetchall()
    st = {"pending": 0, "hold": 0, "confirmed": 0}
    for r in rows:
        st[(r["status"] or "pending")] = r["c"]
    total = sum(st.values())
    sp = conn.execute(
        "SELECT COALESCE(final_species, dominant) s, COUNT(*) c, AVG(confidence) a"
        " FROM videos WHERE run_id=? GROUP BY s ORDER BY c DESC", (run_id,)).fetchall()
    # S2: 확정 종(한국어)과 AI 판정(영문 코드)이 같은 종이면 한 줄로 합친다
    #     (0831 에서는 「오리」가 확정분 · 미확정분 두 줄로 나왔다)
    merged = {}
    for r in sp:
        name = any_name(r["s"])
        e = merged.setdefault(name, {"species": name, "count": 0, "_w": 0.0})
        e["count"] += r["c"]; e["_w"] += (r["a"] or 0) * r["c"]
    species = [{"species": e["species"], "count": e["count"],
                "avg_conf": round(e["_w"] / e["count"], 3) if e["count"] else 0}
               for e in sorted(merged.values(), key=lambda x: -x["count"])]
    from . import rules
    return {"total": total, **st, "species": species,
            "progress": round(st["confirmed"] / total * 100) if total else 0,
            "auto": rules.count(conn, "run_id=?", (run_id,))["auto"]}   # S4


# ---------- 누적 통계 (홈 대시보드) ----------
@app.get("/api/stats/overview")
def stats_overview(user=Depends(current_user)):
    """실행(폴더) 전체를 아우르는 누적 현황 — 홈 대시보드 전용, 읽기만 한다."""
    conn = connect()

    # 실행 목록 + 실행별 검토 진행률
    runs = [dict(r) for r in conn.execute(
        "SELECT id, folder_path, status, total, started_at, finished_at"
        " FROM runs ORDER BY id DESC LIMIT 30").fetchall()]
    prog = {}
    for r in conn.execute(
            "SELECT run_id, COALESCE(status,'pending') s, COUNT(*) c"
            " FROM videos GROUP BY run_id, s").fetchall():
        prog.setdefault(r["run_id"], {"pending": 0, "hold": 0, "confirmed": 0})[r["s"]] = r["c"]
    for r in runs:
        p = prog.get(r["id"], {"pending": 0, "hold": 0, "confirmed": 0})
        r["n_videos"] = sum(p.values())
        r["confirmed"] = p["confirmed"]; r["hold"] = p["hold"]; r["pending"] = p["pending"]
        r["progress"] = round((p["confirmed"] + p["hold"]) / r["n_videos"] * 100) if r["n_videos"] else 0
    names = pathview.run_names(conn, [r["id"] for r in runs])      # S5a: 업로드 실행은 올린 폴더 이름
    for r in runs:
        r["folder_name"] = names.get(r["id"], "")
        pathview.hide(r, user)

    # 전체 검토 상태
    status = {"pending": 0, "hold": 0, "confirmed": 0}
    for r in conn.execute(
            "SELECT COALESCE(status,'pending') s, COUNT(*) c FROM videos GROUP BY s").fetchall():
        status[r["s"]] = r["c"]
    total = sum(status.values())

    # 종별 누적 발견 (사람이 확정한 종 우선, 없으면 AI 판정)
    species = {}
    for r in conn.execute(
            "SELECT final_species, dominant, COALESCE(status,'pending') st, COUNT(*) c"
            " FROM videos GROUP BY final_species, dominant, st").fetchall():
        name = r["final_species"] or video_name(r["dominant"])
        e = species.setdefault(name, {"species": name, "count": 0, "confirmed": 0})
        e["count"] += r["c"]
        if r["st"] == "confirmed":
            e["confirmed"] += r["c"]
    sp_list = sorted(species.values(), key=lambda x: -x["count"])

    # 월별 영상 건수 — 촬영일(shot_at)이 있는 영상만 센다.
    # 등록일(created_at)로 메꾸면 일괄 등록한 달(예: 2026-07)에 수백 건이 몰려 왜곡됨.
    monthly = [{"month": r["m"], "count": r["c"], "animal": r["animal"]}
               for r in conn.execute(
                   "SELECT substr(shot_at,1,7) m, COUNT(*) c,"
                   " SUM(CASE WHEN dominant IS NOT NULL THEN 1 ELSE 0 END) animal"
                   " FROM videos WHERE shot_at IS NOT NULL"
                   " GROUP BY m ORDER BY m").fetchall() if r["m"]][-12:]

    from . import rules                     # S4: 미검수 수치는 어디서나 총 미검수 + 자동 처리 가능
    return {"videos_total": total, "runs_total": len(runs), "status": status,
            "species": sp_list, "monthly": monthly, "runs": runs,
            "halves": _half_stats(conn), "rare": _rare_trend(conn),
            "review": rules.count(conn)}


# 0921: 보호종 목록은 species_master.grade 단일 출처다.
# 하드코딩하던 RARE_KO 는 삭제했다 — master.protected_map(conn) 을 쓴다.


def _half_key(iso):
    """'2026-03-04…' → '2026 상반기' (없으면 None)"""
    if not iso or len(iso) < 7:
        return None
    try:
        y, m = int(iso[:4]), int(iso[5:7])
    except ValueError:
        return None
    return f"{y} {'상' if m <= 6 else '하'}반기"


def _half_rows(conn):
    """반기 × 종 × 건수 (촬영일 우선, 없으면 등록일. 빈영상 제외)"""
    out = {}
    for r in conn.execute(
            "SELECT substr(COALESCE(shot_at, created_at),1,7) ym,"
            " final_species, dominant, COUNT(*) c FROM videos"
            " GROUP BY ym, final_species, dominant").fetchall():
        half = _half_key(r["ym"])
        if not half:
            continue
        name = r["final_species"] or video_name(r["dominant"])
        if is_empty(name):
            continue
        out.setdefault(half, {})
        out[half][name] = out[half].get(name, 0) + r["c"]
    return out


def _half_stats(conn):
    """홈 [반기별 동물 현황] — 반기마다 어떤 종이 몇 건 나왔는지 전부."""
    data = _half_rows(conn)
    prot = master.protected_map(conn)
    halves = sorted(data.keys())          # "2025 상반기" < "2025 하반기" < "2026 …" (문자 정렬 일치)
    return [{"half": h,
             "total": sum(data[h].values()),
             "species": [{"name": k, "count": v, "rare": k in prot}
                         for k, v in sorted(data[h].items(), key=lambda x: -x[1])]}
            for h in halves]


def _rare_trend(conn):
    """홈 [희귀 동물 현황] — 보호종의 반기별 추이 (증가/감소/신규)."""
    data = _half_rows(conn)
    halves = sorted(data.keys())
    out = []
    for sp, grade in master.protected_map(conn).items():
        counts = [data.get(h, {}).get(sp, 0) for h in halves]
        if not any(counts):
            continue
        # 상태: 직전 반기 대비. 처음 등장한 반기가 마지막 반기면 '신규'
        first = next(i for i, c in enumerate(counts) if c)
        cur, prev = (counts[-1] if counts else 0), (counts[-2] if len(counts) >= 2 else 0)
        if first == len(halves) - 1:
            status = "new"
        elif cur > prev:
            status = "up"
        elif cur < prev:
            status = "down"
        else:
            status = "same"
        out.append({"species": sp, "grade": grade, "halves": halves,
                    "counts": counts, "delta": cur - prev, "status": status})
    out.sort(key=lambda x: -(x["counts"][-1] if x["counts"] else 0))
    return out


# ---------- 공지사항 연동 (무등산 KNPS) ----------
_NOTICE_URL = ("https://mudeung.knps.or.kr/front/portal/open/pnewsList.do"
               "?pnewsGrpCd=PNE01&menuNo=8000517&searchParkId=122000")
_NOTICE_DETAIL = ("https://mudeung.knps.or.kr/front/portal/open/pnewsDtl.do"
                  "?menuNo=8000517&pnewsId=")
_NOTICE_CACHE_TTL = 6 * 3600     # 6시간마다 다시 가져온다


def _notice_cache_path():
    return cfg.work_dir / "notices_cache.json"


def _fetch_notices():
    """공단 페이지에서 공지 목록을 긁어온다. 실패하면 예외."""
    import re as _re
    import urllib.request
    req = urllib.request.Request(_NOTICE_URL, headers={"User-Agent": "Mozilla/5.0"})
    html = urllib.request.urlopen(req, timeout=10).read().decode("utf-8", "ignore")
    # 목록 행: goDetail('PNEWSM…')> 제목 </a> … <td>사무소</td><td>조회수</td><td>날짜</td>
    rows = _re.findall(
        r"goDetail\('([^']+)'\)\">\s*(.*?)\s*</a>\s*</td>\s*"
        r"<td>([^<]*)</td>\s*<td>[^<]*</td>\s*<td>([^<]*)</td>", html, _re.S)
    items = []
    for pid, title, office, date in rows[:10]:
        title = _re.sub(r"\s+", " ", title).strip()
        items.append({"id": pid, "title": title, "office": office.strip(),
                      "date": date.strip(), "url": _NOTICE_DETAIL + pid})
    if not items:
        raise RuntimeError("공지 목록을 찾지 못했습니다 (페이지 구조 변경 가능)")
    return items


@app.get("/api/notices")
def api_notices(user=Depends(current_user)):
    """무등산 공단 공지 — 6시간 캐시, 실패 시 마지막 성공본을 그대로 보여준다."""
    import time as _t
    p = _notice_cache_path()
    cache = None
    try:
        cache = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    if cache and _t.time() - cache.get("ts", 0) < _NOTICE_CACHE_TTL:
        return {"items": cache["items"], "fetched_at": cache.get("at"),
                "stale": False, "source": _NOTICE_URL}
    try:
        items = _fetch_notices()
        data = {"ts": _t.time(), "at": now(), "items": items}
        try:
            p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        return {"items": items, "fetched_at": data["at"], "stale": False, "source": _NOTICE_URL}
    except Exception as e:
        if cache:      # 인터넷이 안 되면 마지막으로 성공했던 목록
            return {"items": cache["items"], "fetched_at": cache.get("at"),
                    "stale": True, "source": _NOTICE_URL}
        return {"items": [], "error": str(e), "stale": True, "source": _NOTICE_URL}


# ---------- 날씨 (무등산 · open-meteo, 인증키 불필요) ----------
_WEATHER_CACHE = {"ts": 0, "data": None}


@app.get("/api/weather")
def api_weather(user=Depends(current_user)):
    """무등산(35.134, 126.989) 날씨 — 30분 캐시."""
    import time as _t
    import urllib.request
    if _WEATHER_CACHE["data"] and _t.time() - _WEATHER_CACHE["ts"] < 1800:
        return _WEATHER_CACHE["data"]
    url = ("https://api.open-meteo.com/v1/forecast?latitude=35.134&longitude=126.989"
           "&current=temperature_2m,weather_code"
           "&hourly=temperature_2m,precipitation_probability,weather_code"
           "&daily=temperature_2m_min,temperature_2m_max,weather_code,precipitation_probability_max"
           "&timezone=Asia%2FSeoul&forecast_days=7")
    try:
        raw = json.loads(urllib.request.urlopen(url, timeout=5).read())   # 0826: 8→5초
        data = {"ok": True, "at": now(),
                "current": raw.get("current"),
                "hourly": raw.get("hourly"), "daily": raw.get("daily")}
        _WEATHER_CACHE.update(ts=_t.time(), data=data)
        return data
    except Exception as e:
        if _WEATHER_CACHE["data"]:
            return _WEATHER_CACHE["data"]
        return {"ok": False, "error": str(e)}


# ---------- 생생 포토 (AI 추천 베스트 컷) ----------
def _best_photo_table(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS best_photos ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " video_id INTEGER UNIQUE REFERENCES videos(id) ON DELETE CASCADE,"
        " run_id INTEGER, half TEXT, species TEXT, img TEXT,"
        " score REAL, picked_at TEXT)")
    conn.commit()


def _sharpness(path):
    """선명도(라플라시안 분산).

    0921(B7): cv2 는 뷰어 exe 의 spec excludes 에 들어 있어 배포본에서는 늘 없다.
    그대로 두면 선명도가 항상 None 이 되어 베스트 컷이 신뢰도만으로 뽑히고
    흐린 프레임이 올라온다. cv2 → PIL 순으로 시도하고 둘 다 없을 때만 None.

    두 방식의 값 크기는 서로 다르다. 한 번의 호출 안에서는 모든 후보가 같은
    방식을 쓰므로 순위 비교에는 문제가 없다 — 절대값으로 쓰지 말 것.
    """
    p = str(path)
    try:
        import cv2, numpy as np
        im = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)   # S4: 한글 경로에서도
        if im is not None:
            return float(cv2.Laplacian(im, cv2.CV_64F).var())
    except Exception:
        pass
    try:
        from PIL import Image, ImageFilter, ImageStat
        im = Image.open(p).convert("L")
        im.thumbnail((1024, 1024))          # 4K 원본에서 비용이 튀지 않게
        # 커널 합이 0이라 scale 을 직접 준다. offset 128 로 음수 응답까지 살린다
        lap = im.filter(ImageFilter.Kernel(
            (3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), scale=1, offset=128))
        return float(ImageStat.Stat(lap).var[0])
    except Exception:
        return None


def _frame_disk_path(sub, rel):
    """frames URL 조각(sub, '이름/파일.jpg') → 실제 파일 경로"""
    if sub.startswith("ext"):
        conn = connect()
        r = conn.execute("SELECT import_path FROM runs WHERE id=?", (int(sub[3:]),)).fetchone()
        if not r or not r["import_path"]:
            return None
        return cfg.import_root(r["import_path"]) / "frames" / rel
    p = cfg.frames_dir / sub / rel
    if not p.exists():
        from .archive import virtual_frame        # C3
        p = virtual_frame(rel) or p
    return p


def _peak_frame_img(meta, peak, clean_only=False):
    """anomaly_json 프레임 목록에서 대표(최다 검출) 프레임 이미지 상대경로"""
    frames = meta.get("frames") or []
    pick = None
    for f in frames:
        if f.get("idx") == peak:
            pick = f
            break
    if pick is None and frames:
        pick = frames[len(frames) // 2]
    if not pick:
        return None
    if clean_only:                       # 0826: 생생포토는 박스·라벨이 안 그려진 깨끗한 프레임(C)만
        return pick.get("C")
    return pick.get("C") or pick.get("R") or pick.get("L")


PHOTOS_PER_HALF = 6     # 반기마다 뽑아 두는 장수 — 새 반기 데이터가 들어오면 그만큼 확장
# 생생 포토에서 제외할 반기. 0921(B3): 기본은 「제외 없음」이다.
# 예전에 "2026 하반기"가 박혀 있어 현재 데이터가 통째로 빠져 사진첩이 늘 비어 있었다.
# 특정 반기를 빼야 할 일이 생기면 여기에 값만 넣는다.
PHOTOS_EXCLUDE_HALVES = set()


@app.get("/api/photos/best")
def api_best_photos(user=Depends(current_user)):
    """AI 추천 생생 포토.
    반기별로 '희귀종(삵·담비 등) 우선 + 신뢰도 높은 + 선명한' 프레임을
    PHOTOS_PER_HALF 장씩 뽑아 저장해 둔다. 이미 뽑은 것은 유지하고
    (사진첩이 갈리지 않게), 새 반기 영상이 들어오면 그 반기 몫만 새로 뽑는다."""
    conn = connect()
    _best_photo_table(conn)
    prot = master.protected_map(conn)      # 0921: 보호종 판정 단일 출처

    # 반기별 후보: 보호종 → 그 외 동물, 신뢰도 내림차순
    rows = conn.execute(
        "SELECT id, run_id, filename, dominant, final_species, confidence,"
        " peak_frame, anomaly_json, src_path, substr(COALESCE(shot_at, created_at),1,7) ym"
        " FROM videos WHERE dominant IS NOT NULL AND confidence IS NOT NULL"
        " ORDER BY confidence DESC").fetchall()
    by_half = {}
    for r in rows:
        if is_empty(r["final_species"] or video_name(r["dominant"])):
            continue                  # S2: AI 가 background 로 판정한 영상은 후보가 아니다
        half = _half_key(r["ym"])
        if half and half not in PHOTOS_EXCLUDE_HALVES:
            by_half.setdefault(half, []).append(r)

    # S4: [베스트 컷에서 삭제](H-46)한 영상은 자리를 차지하지 않는다 — 다음 선별에서 빈자리를 채운다.
    #     행은 남겨 두어(have) 같은 영상이 다시 뽑히지 않는다.
    picked = {r["half"]: r["c"] for r in conn.execute(
        "SELECT half, COUNT(*) c FROM best_photos WHERE excluded_at IS NULL GROUP BY half").fetchall()}
    have = {r["video_id"] for r in conn.execute("SELECT video_id FROM best_photos").fetchall()}

    for half, cands in by_half.items():
        need = PHOTOS_PER_HALF - picked.get(half, 0)
        if need <= 0:
            continue
        # 희귀종 우선 정렬 (신뢰도 0.6 이상만 후보)
        def key(r):
            name = r["final_species"] or video_name(r["dominant"])
            return (0 if name in prot else 1, -(r["confidence"] or 0))
        scored = []
        no_clean = 0        # 0921(B8): 깨끗한 프레임(C)이 없어 빠진 편수
        for r in sorted(cands, key=key):
            if r["id"] in have or (r["confidence"] or 0) < 0.6:
                continue
            try:
                meta = json.loads(r["anomaly_json"] or "{}")
            except Exception:
                continue
            rel = _peak_frame_img(meta, r["peak_frame"], clean_only=True)
            sub = meta.get("sub") or f"run{r['run_id']}"
            if not rel:
                # S3(B8 근본 해결): 깨끗한 프레임이 없으면 원본 영상에서 같은 프레임을 다시 뽑는다
                from .thumbs import clean_frame
                cf = clean_frame(conn, r)
                if not cf:
                    no_clean += 1
                    continue
                sub, rel = cf[0], cf[1]
            disk = _frame_disk_path(sub, rel)
            if not disk or not disk.exists():
                continue
            sharp = _sharpness(disk)
            name = r["final_species"] or video_name(r["dominant"])
            score = (r["confidence"] or 0) + (2 if name in prot else 0) \
                + (min(sharp, 2000) / 2000 * 0.5 if sharp is not None else 0)
            scored.append((score, r, name, f"{sub}/{rel}", sharp))
            if len(scored) >= need * 4:    # 선명도 계산 비용 제한
                break
        # 0921(B8): 박스가 구워진 프레임(R·L)으로는 대신하지 않는다 — 베스트 컷 화면은
        # 깨끗한 프레임 위에 박스를 따로 겹쳐 그리므로 박스가 이중으로 보인다.
        # S3: 원본 영상에서 다시 뽑아 채운다(thumbs.clean_frame). 원본도 없을 때만 빠진다.
        if no_clean:
            logging.getLogger("camtrap.photos").info(
                "베스트 컷 %s: 깨끗한 프레임이 없고 원본 영상도 없어 후보에서 빠진 영상 %d편"
                " (깨끗한 프레임 저장 기능 이전 결과이고 원본도 옮긴 경우)",
                half, no_clean)
        scored.sort(key=lambda x: -x[0])
        for score, r, name, img, sharp in scored[:need]:
            conn.execute(
                "INSERT OR IGNORE INTO best_photos"
                " (video_id, run_id, half, species, img, score, picked_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (r["id"], r["run_id"], half, name, img, round(score, 3), now()))
            have.add(r["id"])
        conn.commit()

    out = []
    cams = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}
    for r in conn.execute(
            "SELECT b.*, v.filename, v.confidence, v.shot_at, v.camera_id, v.is_night, v.duration_sec,"
            " v.media_kind, t.hash thumb_hash FROM best_photos b"
            " LEFT JOIN videos v ON v.id=b.video_id"
            " LEFT JOIN video_thumbs t ON t.video_id=b.video_id AND t.species=b.species"
            " WHERE b.excluded_at IS NULL"
            " ORDER BY b.half DESC, b.score DESC").fetchall():
        if r["half"] in PHOTOS_EXCLUDE_HALVES:
            continue
        out.append({"video_id": r["video_id"], "half": r["half"],
                    "species": r["species"], "img": "/frames/" + r["img"],
                    "score": r["score"], "filename": r["filename"],
                    "confidence": r["confidence"],
                    "rare": r["species"] in prot,
                    "grade": prot.get(r["species"]),
                    # S4: 베스트 컷은 영상 — 재생 주소 · 썸네일 · 촬영 정보(H-18 · H-44 · H-49)
                    "media": f"/api/videos/{r['video_id']}/media",
                    "thumb": f"/thumbs/{r['thumb_hash']}.webp" if r["thumb_hash"] else None,
                    "shot_at": r["shot_at"], "camera": cams.get(r["camera_id"]), "is_night": r["is_night"],
                    "duration_sec": r["duration_sec"], "media_kind": r["media_kind"] or "video"})
    halves = []
    for it in out:
        if not halves or halves[-1]["half"] != it["half"]:
            halves.append({"half": it["half"], "items": []})
        halves[-1]["items"].append(it)
    return {"halves": halves, "per_half": PHOTOS_PER_HALF}


# ---------- 벡터 후보 (능동학습) ----------
class StageBody(BaseModel):
    frame_idx: int
    box: int
    species: str
    note: str = ""


@app.post("/api/videos/{video_id}/stage")
def stage_submit(video_id: int, body: StageBody, user=Depends(current_user)):
    """검토 담당: 프레임의 박스를 벡터 DB 후보로 제출"""
    return staging.submit(user["id"], video_id, body.frame_idx, body.box,
                          body.species, body.note)


@app.get("/api/videos/{video_id}/tracks")
def video_tracks(video_id: int, user=Depends(current_user)):
    """프레임별 박스를 개체 단위 트랙으로 묶어 돌려준다 (검토 화면 v2)."""
    conn = connect()
    r = conn.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    if not r:
        raise HTTPException(404, "없는 영상")
    d = tracks.of_video(r)
    from . import boxes                    # S4: 트랙 표본에 det_id · 최종 종 · 삭제 표시
    boxes.overlay_tracks(conn, video_id, d["tracks"])
    d["video"] = {"id": r["id"], "filename": r["filename"],
                  "folder": (r["src_path"] or "").replace("\\", "/").split("/")[-2:-1],
                  "dominant": r["dominant"], "dominant_ko": video_name(r["dominant"]),
                  "confidence": r["confidence"], "status": r["status"] or "pending",
                  "final_species": r["final_species"], "final_count": r["final_count"],
                  "note": r["review_note"]}
    return d


class StageManualBody(BaseModel):
    """사람이 직접 그린 박스 (_revised0807). 좌표는 원본 프레임 픽셀 기준."""
    frame_idx: int
    x: float
    y: float
    w: float
    h: float
    species: str
    note: str = ""


@app.post("/api/videos/{video_id}/stage-manual")
def stage_submit_manual(video_id: int, body: StageManualBody, user=Depends(current_user)):
    """검토 담당: AI 가 놓친 개체를 직접 그려 벡터 DB 후보로 제출"""
    return staging.submit_manual(
        user["id"], video_id, body.frame_idx,
        {"x": body.x, "y": body.y, "w": body.w, "h": body.h},
        body.species, body.note)


@app.get("/api/videos/{video_id}/manual-boxes")
def manual_boxes(video_id: int, frame_idx: int, user=Depends(current_user)):
    """그 프레임에 직접 그려 제출한 박스 목록"""
    return staging.list_manual(video_id, frame_idx)


@app.get("/api/staged")
def staged_list(status: str = "", user=Depends(current_user)):
    return staging.list_staged(status)


@app.get("/api/staged/summary")
def staged_summary(user=Depends(current_user)):
    return staging.summary()


@app.get("/api/staged/species-options")
def staged_species_options(model_id: int = None, user=Depends(current_user)):
    return staging.species_options(model_id)


class DecideBody(BaseModel):
    action: str                 # approve / reject / reset
    species: str = None         # 승인하며 종을 고칠 수 있음
    note: str = ""


@app.post("/api/staged/{staged_id}/decide")
def staged_decide(staged_id: int, body: DecideBody, user=Depends(require("admin"))):
    # S4: AI 관리는 관리자(개발자)만 — 배포 계정(작업자 · 작업자 (승인))은 들어갈 수 없다
    return staging.decide(user["id"], staged_id, body.action, body.species, body.note)


@app.delete("/api/staged/{staged_id}")
def staged_delete(staged_id: int, user=Depends(current_user)):
    return staging.remove(user, staged_id)


@app.get("/api/staged/merge-preview")
def staged_merge_preview(model_id: int, user=Depends(current_user)):
    return staging.merge_preview(model_id)


class MergeBody(BaseModel):
    version: str
    note: str = ""


@app.post("/api/models/{model_id}/merge-staged")
def model_merge_staged(model_id: int, body: MergeBody, user=Depends(require("admin"))):
    # S4: AI 관리(학습 · 새 버전)는 관리자만
    """승인 담당: 승인된 크롭을 기존 모델에 추가한 새 버전 생성"""
    return staging.merge(user["id"], model_id, body.version, body.note)


# ---------- 프로그램 종료 (0813) ----------
@app.post("/api/system/shutdown")
def system_shutdown(user=Depends(current_user)):
    """창 없는(exe windowed) 모드에서 앱을 끝내는 길 — 사이드바 [종료] 버튼이 호출한다.
    응답이 브라우저에 도착할 시간을 준 뒤 프로세스를 통째로 끝낸다."""
    if cfg.is_server:          # C1: 서버는 여러 사람이 함께 쓴다 — 화면에서 끄지 않는다(관리자는 /v1/admin/restart)
        raise HTTPException(409, "서버에서는 프로그램을 종료할 수 없습니다 — 브라우저 탭을 닫으세요")
    import threading, os
    threading.Timer(0.6, lambda: os._exit(0)).start()
    return {"ok": True}


# ---------- 0928(사용자 03:00): 프로그램 창을 [X]로 닫으면 알림(app/closewatch.py) ----------
def _local_page(request: Request) -> bool:
    return cfg.is_agent and bool(request.client) and request.client.host in ("127.0.0.1", "::1", "localhost")


@app.post("/api/system/alive")
def system_alive(request: Request):
    """프로그램 창이 켜져 있음(2초마다) — 로그인 전 화면도 보낸다(이 PC 에서만)"""
    if _local_page(request):
        from . import closewatch
        closewatch.alive()
    return {"ok": True}


@app.post("/api/system/closing")
def system_closing(request: Request, recv: int = 0):
    """프로그램 창이 닫히는 중(pagehide · sendBeacon) — 잠시 뒤 어느 창도 살아 있지 않으면 「창만 사라집니다」 알림.
    recv=1 = 끌어다 놓은 파일을 받는 중이었음(받기는 화면이 하므로 멈춤 — 알림에 덧붙임)"""
    if _local_page(request):
        from . import closewatch
        closewatch.closing(bool(recv))
    return {"ok": True}


# ---------- S3: 업로드 (app/api_uploads.py) ----------
from .api_uploads import router as _uploads_router
app.include_router(_uploads_router)

# ---------- S4: 검수 · 작업 · 이력 (app/api_review.py) ----------
from .api_review import router as _review_router
app.include_router(_review_router)

# ---------- S4: 조사기록 · 통계 (app/api_records.py) ----------
from .api_records import router as _records_router
app.include_router(_records_router)


# ---------- 0926: 국가 표준 종목록 · 세부 종 (app/api_ksl.py) ----------
from .api_ksl import router as _ksl_router
app.include_router(_ksl_router)


# ---------- S5e: 개인화 설정 · 홈 · 베스트 컷 A급 · AI 성장 기록 · 설정 정보 (app/api_s5e.py) ----------
from .api_s5e import router as _s5e_router
app.include_router(_s5e_router)


# ---------- S6: AI 관리(관리자) — 학습 후보 · 학습 · 검증 · 적용 (app/api_ai.py) ----------
from .api_ai import router as _ai_router
app.include_router(_ai_router)


# ---------- C1: 수신(서버 모드) · 보관소 프레임 · 공간 (app/api_ingest.py) ----------
from .api_ingest import router as _ingest_router, common as _ingest_common
app.include_router(_ingest_common)
if cfg.is_server:
    app.include_router(_ingest_router)


# ---------- 0928(사용자 #27): 프로그램 업데이트(app/api_update.py) ----------
from .api_update import router as _update_router
app.include_router(_update_router)


# ---------- 임시(0928 사용자 22:22): AI 성능 · 처리 시간 평가(app/evalstat.py) — 배포 전에 뺀다 ----------
from .evalstat import router as _eval_router
app.include_router(_eval_router)


# ---------- 정적 파일 ----------
app.mount("/static", StaticFiles(directory=str(WEB / "static")), name="static")
