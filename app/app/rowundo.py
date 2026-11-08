"""0928(사용자 03:07 「Ctrl+Z 가 검수 결과에만 — 사용자의 모든 행동에 되돌리기(예: 조사지점 삭제)」):
기준정보 · 설정 변경도 change_log 한 줄(entity='row')로 남겨 Ctrl+Z · 알림 띠 [되돌리기] · 변경 이력에서 되돌린다.

한 줄 = 사람의 동작 하나 — before JSON = {"label": 화면에 보일 글, "ops": [...]}. 되돌리기는 ops 를 거꾸로:
- {"t": "ins", "table", "key": {열: 값}, "row": 넣은 행}      → 그 행을 지움(그 뒤 쓰였으면 막음 — 예: 새 조사지점으로 올린 영상)
- {"t": "del", "table", "key", "row": 지운 행}                → 그 행을 같은 번호로 다시 넣음
- {"t": "upd", "table", "key", "before": {열}, "after": {열}} → before 로(그 뒤 다른 사람이 또 고쳤으면 막음)
- {"t": "call", "fn": "species_edit" | "best_criteria", ...}  → 이름 바꾸기처럼 여러 표를 함께 바꾸는 동작은 그 함수로 되돌림
되돌리지 않는 것(확인 창에서 「되돌릴 수 없습니다」라고 묻는 동작): 업로드 완전 삭제 · 서버 기록 지우기 · AI 적용(따로 [되돌리기]).
"""
import json

from . import records

TABLES = {"site_master", "camera_alias", "camera_deployments", "species_master", "option_items", "org_settings",
          "stat_presets", "user_prefs", "users", "hold_replies"}
SKIP_CMP = {"updated_at", "updated_by"}


class RowUndoError(Exception):
    pass


def _where(key):
    return " AND ".join(f"{k}=?" for k in key), list(key.values())


def rows(conn, table, key) -> list:
    assert table in TABLES
    w, a = _where(key)
    return [dict(r) for r in conn.execute(f"SELECT * FROM {table} WHERE {w}", a).fetchall()]


def row(conn, table, key):
    r = rows(conn, table, key)
    return r[0] if r else None


def ins(table, key, r):
    return {"t": "ins", "table": table, "key": key, "row": r}


def dele(table, key, r):
    return {"t": "del", "table": table, "key": key, "row": r}


def upd(table, key, before, after):
    return {"t": "upd", "table": table, "key": key, "before": before, "after": after}


def record(conn, actor, kind, label, ops, grp=None, commit=True):
    """동작 하나를 남긴다 — 반환 = change_log 번호(알림 띠 [되돌리기] · undo_id)"""
    ops = [o for o in ops if o]
    if not ops:
        return None
    eid = next((v for o in ops for v in (o.get("key") or {}).values() if isinstance(v, int)), None)
    cid = records.change(conn, "row", eid, None, kind, {"label": label, "ops": ops}, None, actor, grp=grp)
    if commit:
        conn.commit()
    return cid


def _same(cur, want) -> bool:
    for k, v in (want or {}).items():
        if k in SKIP_CMP:
            continue
        a = cur.get(k) if cur else None
        if a != v and not (isinstance(a, (int, float)) and isinstance(v, (int, float)) and float(a) == float(v)):
            return False
    return True


def _used(conn, table, r) -> str:
    """새로 넣은 행을 되돌려 지울 때 — 그 뒤 쓰였으면 까닭(막음)"""
    if table == "site_master":
        from .masteredit import site_usage
        u = site_usage(conn, r["id"], r["folder_name"])
        if u["observations"] or u["videos"]:
            return f"「{r['folder_name']}」 조사지점으로 올린 영상 · 조사기록이 있습니다"
        if conn.execute("SELECT 1 FROM upload_folders WHERE camera_id=? LIMIT 1", (r["id"],)).fetchone():
            return f"「{r['folder_name']}」 조사지점으로 올린 업로드가 있습니다"
    if table == "species_master":
        n = conn.execute("SELECT COUNT(*) FROM videos WHERE final_species=?", (r["name_ko"],)).fetchone()[0] + \
            conn.execute("SELECT COUNT(*) FROM observations WHERE species=? AND retracted_at IS NULL", (r["name_ko"],)).fetchone()[0]
        if n:
            return f"「{r['name_ko']}」 종으로 검수한 기록이 있습니다"
    if table == "option_items":
        col = {"grade": "grade", "field": "field"}.get(r["kind"])
        n = conn.execute(f"SELECT COUNT(*) FROM species_master WHERE {col}=?", (r["value"],)).fetchone()[0] if col else \
            (conn.execute("SELECT COUNT(*) FROM site_master WHERE site_type=?", (r["value"],)).fetchone()[0]
             if r["kind"] == "site_type" else 0)
        if n:
            return f"「{r['value']}」 항목을 쓰는 곳이 있습니다"
    return ""


def undo(conn, r, actor):
    """change_log 한 줄(entity='row') 되돌리기 — 커밋은 부르는 쪽(changes.undo_group)"""
    d = json.loads(r["before"] or "{}")
    ops = d.get("ops") or []
    # 먼저 모두 살펴본 뒤(중간에 막히면 아무것도 바꾸지 않게) 거꾸로 되돌린다
    for o in ops:
        t = o["t"]
        if t == "ins":
            cur = row(conn, o["table"], o["key"])
            if cur and not _same(cur, o["row"]):
                raise RowUndoError("그 뒤에 다시 고쳐졌습니다 — 나중 변경부터 되돌리세요")
            why = _used(conn, o["table"], cur) if cur else ""
            if why:
                raise RowUndoError(why + " — 되돌릴 수 없습니다")
        elif t == "del":
            if row(conn, o["table"], o["key"]):
                raise RowUndoError("같은 번호의 항목이 이미 있습니다")
        elif t == "upd":
            cur = row(conn, o["table"], o["key"])
            if cur is None:
                raise RowUndoError("그 뒤에 지워졌습니다 — 나중 변경부터 되돌리세요")
            if not _same(cur, o["after"]):
                raise RowUndoError("그 뒤에 다시 고쳐졌습니다 — 나중 변경부터 되돌리세요")
        elif t == "call" and o["fn"] == "species_edit":
            cur = row(conn, "species_master", {"id": o["sid"]})
            if not cur or not _same(cur, o["after"]):
                raise RowUndoError("그 뒤에 다시 고쳐졌습니다 — 나중 변경부터 되돌리세요")
    for o in reversed(ops):
        t = o["t"]
        if t == "ins":
            w, a = _where(o["key"])
            conn.execute(f"DELETE FROM {o['table']} WHERE {w}", a)
        elif t == "del":
            cols = list(o["row"])
            try:
                conn.execute(f"INSERT INTO {o['table']}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                             [o["row"][c] for c in cols])
            except Exception as e:
                raise RowUndoError(f"다시 넣지 못했습니다(같은 이름이 이미 있음?): {e}")
        elif t == "upd":
            w, a = _where(o["key"])
            b = o["before"]
            conn.execute(f"UPDATE {o['table']} SET {','.join(k + '=?' for k in b)} WHERE {w}", [*b.values(), *a])
        elif t == "call" and o["fn"] == "species_edit":
            from . import masteredit
            masteredit.edit_species(conn, o["sid"], o["before"], actor)
        elif t == "call" and o["fn"] == "best_criteria":
            from . import best
            best.set_criteria(conn, o["before"], actor)
    if any(o.get("table") == "species_master" or o.get("fn") == "species_edit" for o in ops):
        from .species import set_names_from
        set_names_from(conn)


def label_of(r) -> str:
    try:
        return (json.loads(r["before"] or "{}").get("label")) or "설정 변경"
    except Exception:
        return "설정 변경"


def done(conn, actor, kind, label, ops, grp=None) -> dict:
    """응답에 붙일 {undo_id, undo_label} — 화면(api())이 이것을 보고 [되돌리기] 알림 띠를 띄운다. 바뀐 것이 없으면 {}"""
    cid = record(conn, actor, kind, label, ops, grp)
    return {"undo_id": cid, "undo_label": label} if cid else {}
