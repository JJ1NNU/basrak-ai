"""C2: 올리기 도구 ↔ 서버 — 로그인은 서버 계정으로, 카메라 목록은 서버 것으로 맞춘다.

로그인: 이 PC 의 로그인 창에 넣은 아이디 · 비밀번호를 서버 /api/login 으로 확인한다(계정의 원본은 서버).
확인되면 이 PC DB 에 같은 이름의 사용자를 만들거나 고치고(역할 · 표시 이름), 이 PC 세션에 서버 토큰을
함께 적어 둔다(sessions.server_token) — 전송은 올린 사람의 서버 토큰으로 한다(누가 올렸는지 서버에 남음).
서버가 꺼져 있으면 로그인할 수 없다(결정: 서버가 꺼지면 시스템 전체를 못 씀).
"""
import secrets
import traceback

from ..config import cfg
from ..db import connect, hash_password, now, log
from ..inference.remote import ServerUnavailable
from .client import ServerAuth, ServerClient, ServerRejected


def client(token=None) -> ServerClient:
    a = cfg.agent
    return ServerClient(a["server_url"], token, a["timeout_sec"])


def login(username, password) -> dict:
    """auth.login 과 같은 모양 {token, id, username, …} 또는 {error}"""
    c = client()
    try:
        su, stoken = c.login(username, password)
    except ServerUnavailable as e:
        return {"error": f"서버에 연결할 수 없어 로그인할 수 없습니다 — {e}"}
    except ServerAuth as e:
        return {"error": str(e) or "아이디 또는 비밀번호가 올바르지 않습니다"}
    except ServerRejected as e:
        return {"error": str(e)}
    conn = connect()
    ph, salt = hash_password(password)
    row = conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
    if row:
        uid = row["id"]
        conn.execute("UPDATE users SET display_name=?, role=?, password_hash=?, salt=?, must_change_pw=?,"
                     " is_active=1, fail_count=0, locked_until=NULL, last_login=? WHERE id=?",
                     (su["display_name"], su["role"], ph, salt, int(bool(su.get("must_change_pw"))), now(), uid))
    else:
        uid = conn.execute(
            "INSERT INTO users(username,display_name,password_hash,salt,role,created_at,must_change_pw,last_login)"
            " VALUES(?,?,?,?,?,?,?,?)", (username, su["display_name"], ph, salt, su["role"], now(),
                                        int(bool(su.get("must_change_pw"))), now())).lastrowid
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions(token,user_id,created_at,server_token) VALUES(?,?,?,?)",
                 (token, uid, now(), stoken))
    conn.commit()
    log(conn, uid, "login", detail="서버 계정")
    try:
        sync_cameras(conn, stoken)
    except Exception:
        traceback.print_exc()             # 카메라 목록을 못 받아도 로그인은 된다(04 에서 다시)
    return {"token": token, "id": uid, "username": username, "display_name": su["display_name"],
            "role": su["role"], "role_label": su.get("role_label"), "title": su.get("title"),
            "must_change_pw": bool(su.get("must_change_pw"))}


def signup(username, display_name, password) -> dict:
    """0927(사용자 17:54): 회원가입 — 계정의 원본인 서버에 만든다(로그인은 그 뒤 평소처럼 /api/login)"""
    from fastapi import HTTPException
    try:
        return client().post("/api/signup", {"username": username, "display_name": display_name, "password": password},
                             retry=False)
    except ServerRejected as e:
        d = e.detail
        raise HTTPException(e.code, d if isinstance(d, str) else (d or {}).get("message") or str(e))
    except ServerUnavailable as e:
        raise HTTPException(503, f"서버에 연결할 수 없어 가입할 수 없습니다 — {e}")


def server_token(conn, user_id):
    """그 사용자의 가장 최근 서버 토큰(로그아웃 · 만료되면 없음)"""
    r = conn.execute("SELECT server_token FROM sessions WHERE user_id=? AND server_token IS NOT NULL"
                     " ORDER BY created_at DESC LIMIT 1", (user_id,)).fetchone()
    return r["server_token"] if r else None


def change_password(user_id, old_pw, new_pw):
    """비밀번호 변경은 서버에서(원본). 서버는 바꾸면 세션을 지우므로 새 비밀번호로 다시 로그인해 토큰을 받는다"""
    conn = connect()
    u = conn.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
    tok = server_token(conn, user_id)
    if not tok:
        raise ServerAuth("서버 로그인이 끊겼습니다 — 다시 로그인하세요")
    client(tok).post("/api/me/password", {"old_password": old_pw, "new_password": new_pw})
    su, stoken = client().login(u["username"], new_pw)
    ph, salt = hash_password(new_pw)
    conn.execute("UPDATE users SET password_hash=?, salt=?, must_change_pw=0 WHERE id=?", (ph, salt, user_id))
    conn.execute("UPDATE sessions SET server_token=? WHERE user_id=?", (stoken, user_id))
    conn.commit()
    return True


def sync_cameras(conn, token) -> int:
    """서버 카메라(site_master) → 이 PC. 이름(folder_name)으로 맞추고, 이 PC 에만 있는 것은 쓰지 않음으로"""
    rows = client(token).get("/api/master/sites")
    names = set()
    for s in rows:
        names.add(s["folder_name"])
        cur = conn.execute("SELECT id FROM site_master WHERE folder_name=?", (s["folder_name"],)).fetchone()
        vals = (s.get("site_code") or "", s.get("site_type"), s.get("pos_x"), s.get("pos_y"), s.get("note"),
                int(s.get("is_active", 1) or 0), now())
        if cur:
            conn.execute("UPDATE site_master SET site_code=?, site_type=?, pos_x=?, pos_y=?, note=?, is_active=?,"
                         " updated_at=? WHERE id=?", (*vals, cur["id"]))
        else:
            conn.execute("INSERT INTO site_master(site_code, site_type, pos_x, pos_y, note, is_active, updated_at,"
                         " folder_name) VALUES(?,?,?,?,?,?,?,?)", (*vals, s["folder_name"]))
    if names:
        q = ",".join("?" * len(names))
        conn.execute(f"UPDATE site_master SET is_active=0 WHERE folder_name NOT IN ({q})", tuple(names))
    conn.commit()
    return len(names)
