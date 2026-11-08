"""S5a: 응답 · 화면에 서버 경로를 내보내지 않는다.

0831 부터 있던 응답(runs.folder_path · import_path, videos.src_path · orig_path · play_path)은
형식(칸 이름)을 그대로 두고, 관리자가 아닌 계정에는 값만 마지막 이름(폴더 이름 · 파일 이름)으로 바꾼다.
관리자(개발자)는 운영 · 점검 때문에 전체 경로를 그대로 본다.
"""
from __future__ import annotations

PATH_KEYS = ("folder_path", "import_path", "src_path", "orig_path", "play_path", "archive_rel")
DROP_PREFIX = "(끌어다 놓기)"          # 끌어다 놓은 파일은 원래 상대경로만 남아 있다(서버 경로 아님)
AGENT_PREFIX = "(올리기 도구"          # C1: 올린 PC 의 상대경로(서버 경로 아님)


def last_name(p) -> str:
    """경로의 마지막 이름. 윈도우 · 리눅스 구분자 모두"""
    if not p:
        return p or ""
    parts = [x for x in str(p).replace("\\", "/").split("/") if x]
    return parts[-1] if parts else ""


def is_admin(user) -> bool:
    return bool(user) and user.get("role") == "admin"


def hide(d: dict, user, keys=PATH_KEYS) -> dict:
    """d 안의 경로 칸을 (관리자가 아니면) 마지막 이름으로. d 를 고쳐서 돌려준다"""
    if is_admin(user) or not isinstance(d, dict):
        return d
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v and not v.startswith((DROP_PREFIX, AGENT_PREFIX)):
            d[k] = last_name(v)
    return d


def hide_all(rows, user, keys=PATH_KEYS):
    for r in rows or []:
        hide(r, user, keys)
    return rows


def run_names(conn, run_ids) -> dict:
    """실행 → 화면에 보일 이름. 업로드 실행은 올린 폴더 이름(src_label), 예전 실행은 폴더의 마지막 이름"""
    ids = [int(i) for i in run_ids if i is not None]
    if not ids:
        return {}
    q = ",".join("?" * len(ids))
    out = {r["id"]: last_name(r["folder_path"]) for r in
           conn.execute(f"SELECT id, folder_path FROM runs WHERE id IN ({q})", ids).fetchall()}
    try:
        for r in conn.execute(f"SELECT run_id, id, src_label, src_root FROM uploads WHERE run_id IN ({q}) ORDER BY id",
                              ids).fetchall():
            out[r["run_id"]] = r["src_label"] or last_name(r["src_root"]) or f"업로드 #{r['id']}"
    except Exception:                    # uploads 표가 없는 아주 옛 DB
        pass
    return out
