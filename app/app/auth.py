import re, secrets
from datetime import datetime, timedelta
from fastapi import Request, HTTPException, Depends
from .db import connect, hash_password, now, log

ROLE_LEVEL = {"worker": 1, "approver": 2, "admin": 3}
ROLE_KO = {"worker": "작업자", "approver": "작업자 (승인)", "admin": "관리자"}
# S4(2026-09-24 결정): 화면 표기. 승인자는 「승인 권한이 있는 작업자」 — 작업자 일을 모두 하고
#   종 목록 · 조사지점 · 선택 항목 · 기관 정보 · 기본 통계 템플릿을 바꿀 수 있다.
#   관리자(AI 관리 · 계정 관리 · 모델 · 백업)는 개발자 계정이며 배포 계정 2개는 들어갈 수 없다.
ROLE_LABEL = {"worker": "작업자", "approver": "작업자 (승인)", "admin": "관리자"}

SESSION_HOURS = 12          # 세션 유효시간
MAX_FAIL = 5                # 연속 실패 허용
LOCK_MINUTES = 3            # 잠금 시간
MIN_PW_LEN = 6


def check_password_rule(pw: str):
    if len(pw or "") < MIN_PW_LEN:
        raise HTTPException(400, f"비밀번호는 {MIN_PW_LEN}자 이상이어야 합니다")
    if re.fullmatch(r"\d+", pw):
        raise HTTPException(400, "숫자만으로는 사용할 수 없습니다")


def login(username: str, password: str):
    from .config import cfg
    if cfg.is_agent:                  # C2: 올리기 도구 — 계정의 원본은 서버(서버 /api/login 으로 확인)
        from .agent import link
        return link.login(username, password)
    conn = connect()
    row = conn.execute(
        "SELECT * FROM users WHERE username=? AND is_active=1", (username,)).fetchone()
    if not row:
        return {"error": "아이디 또는 비밀번호가 올바르지 않습니다"}

    lock = row["locked_until"]
    if lock and lock > now():
        left = max(1, int((datetime.fromisoformat(lock) - datetime.now()).total_seconds() // 60) + 1)
        return {"error": f"로그인 시도가 많아 잠겼습니다. {left}분 후 다시 시도하세요"}

    h, _ = hash_password(password, row["salt"])
    if h != row["password_hash"]:
        fc = (row["fail_count"] or 0) + 1
        lk = (datetime.now() + timedelta(minutes=LOCK_MINUTES)).isoformat(timespec="seconds") \
            if fc >= MAX_FAIL else None
        conn.execute("UPDATE users SET fail_count=?, locked_until=? WHERE id=?", (fc, lk, row["id"]))
        conn.commit()
        left = MAX_FAIL - fc
        msg = "아이디 또는 비밀번호가 올바르지 않습니다"
        if lk:
            msg = f"{MAX_FAIL}회 실패로 {LOCK_MINUTES}분간 잠겼습니다"
        elif left <= 2:
            msg += f" ({left}회 남음)"
        return {"error": msg}

    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)",
                 (token, row["id"], now()))
    conn.execute("UPDATE users SET fail_count=0, locked_until=NULL, last_login=? WHERE id=?",
                 (now(), row["id"]))
    conn.commit()
    log(conn, row["id"], "login")
    return {"token": token, "id": row["id"], "username": row["username"],
            "display_name": row["display_name"], "role": row["role"],
            "role_label": ROLE_LABEL.get(row["role"], row["role"]),
            "title": row["title"] if "title" in row.keys() else None,     # S5a: 사이드바 직급 배지
            "must_change_pw": bool(row["must_change_pw"])}


def logout(token: str):
    conn = connect()
    r = conn.execute("SELECT user_id FROM sessions WHERE token=?", (token,)).fetchone()
    if r:
        log(conn, r["user_id"], "logout")
    conn.execute("DELETE FROM sessions WHERE token=?", (token,))
    conn.commit()


def user_from_token(token: str):
    if not token:
        return None
    conn = connect()
    row = conn.execute(
        "SELECT u.id,u.username,u.display_name,u.role,u.must_change_pw,u.title,s.created_at"
        " FROM sessions s JOIN users u ON u.id=s.user_id"
        " WHERE s.token=? AND u.is_active=1", (token,)).fetchone()
    if not row:
        return None
    # 세션 만료 확인
    try:
        if datetime.fromisoformat(row["created_at"]) + timedelta(hours=SESSION_HOURS) < datetime.now():
            conn.execute("DELETE FROM sessions WHERE token=?", (token,))
            conn.commit()
            return None
    except Exception:
        pass
    d = dict(row); d.pop("created_at", None)
    d["must_change_pw"] = bool(d.get("must_change_pw"))
    d["role_label"] = ROLE_LABEL.get(d["role"], d["role"])
    return d


def change_password(user_id: int, old_pw: str, new_pw: str, by_admin=False):
    from .config import cfg
    if cfg.is_agent and not by_admin:   # C2: 비밀번호는 서버에서 바꾼다
        check_password_rule(new_pw)
        from .agent import link
        from .agent.client import ServerAuth, ServerRejected
        from .inference.remote import ServerUnavailable
        try:
            return link.change_password(user_id, old_pw, new_pw)
        except ServerRejected as e:
            raise HTTPException(e.code if e.code < 500 else 400, e.detail)
        except (ServerAuth, ServerUnavailable) as e:
            raise HTTPException(503, str(e))
    conn = connect()
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not row:
        raise HTTPException(404, "없는 사용자")
    if not by_admin:
        h, _ = hash_password(old_pw or "", row["salt"])
        if h != row["password_hash"]:
            raise HTTPException(400, "현재 비밀번호가 올바르지 않습니다")
    check_password_rule(new_pw)
    ph, salt = hash_password(new_pw)
    conn.execute("UPDATE users SET password_hash=?, salt=?, must_change_pw=? WHERE id=?",
                 (ph, salt, 1 if by_admin else 0, user_id))
    if not by_admin:
        conn.execute("DELETE FROM sessions WHERE user_id=? ", (user_id,))
    conn.commit()
    return True


# ---------------------------------------------------------------- 0927(사용자 17:54): 회원가입
SIGNUP_ROLE = "approver"            # 「만들면 자동으로 worker(승인O) 계정」 = 화면 이름 「작업자 (승인)」, 관리자 승인 없이 바로 사용
_USERNAME = re.compile(r"^[\w.\-]{3,30}$")
_signup_hits = {}                   # 접속 주소 → [시각] — 한 주소에서 1시간에 10개까지(무더기 가입 막기)


def signup(conn, username, display_name, password, ip=None) -> dict:
    """새 계정 = 작업자 (승인). 아이디 3~30자(글자 · 숫자 · . _ -) · 이름 1~20자(다른 사람과 겹치지 않게) · 비밀번호 규칙.
    첫 로그인 비밀번호 변경은 묻지 않는다(본인이 정한 비밀번호)"""
    import time as _t
    u = (username or "").strip()
    name = " ".join((display_name or "").split())
    if not _USERNAME.match(u):
        raise HTTPException(400, "아이디는 3~30자 — 글자 · 숫자 · 마침표(.) · 밑줄(_) · 빼기(-)만 쓸 수 있습니다")
    if not 1 <= len(name) <= 20:
        raise HTTPException(400, "이름은 1~20자로 넣어 주세요")
    check_password_rule(password)
    now_t = _t.time()
    hits = [x for x in _signup_hits.get(ip or "-", []) if now_t - x < 3600]
    if len(hits) >= 10:
        raise HTTPException(429, "가입 요청이 너무 많습니다 — 잠시 뒤 다시 해 주세요")
    if conn.execute("SELECT 1 FROM users WHERE username=?", (u,)).fetchone():
        raise HTTPException(409, "이미 있는 아이디입니다")
    if conn.execute("SELECT 1 FROM users WHERE display_name=? AND is_active=1", (name,)).fetchone():
        raise HTTPException(409, "같은 이름의 계정이 있습니다 — 이름을 조금 다르게 넣어 주세요(예: 홍길동2)")
    ph, salt = hash_password(password)
    cur = conn.execute("INSERT INTO users(username,display_name,password_hash,salt,role,created_at,must_change_pw)"
                       " VALUES(?,?,?,?,?,?,0)", (u, name, ph, salt, SIGNUP_ROLE, now()))
    conn.commit()
    _signup_hits[ip or "-"] = hits + [now_t]
    log(conn, cur.lastrowid, "signup", "user", cur.lastrowid, f"{u}/{SIGNUP_ROLE}" + (f" · {ip}" if ip else ""))
    return {"ok": True, "username": u, "display_name": name, "role": SIGNUP_ROLE, "role_label": ROLE_LABEL[SIGNUP_ROLE]}


def count_admins(conn) -> int:
    return conn.execute(
        "SELECT COUNT(*) c FROM users WHERE role='admin' AND is_active=1").fetchone()["c"]


def current_user(request: Request):
    token = request.cookies.get("token") or request.headers.get("X-Token")
    u = user_from_token(token)
    if not u:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다")
    return u


def require(min_role: str):
    need = ROLE_LEVEL[min_role]

    def _dep(user=Depends(current_user)):
        if ROLE_LEVEL.get(user["role"], 0) < need:
            raise HTTPException(status_code=403, detail="권한이 없습니다")
        return user
    return _dep
