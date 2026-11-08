"""S4: 변경 이력 조회와 되돌리기 — change_log 한 표가 이력 · 되돌리기 · 감사를 겸한다.

되돌리기 규칙(2026-09-24 결정 — 두 층):
- 즉시: 알림 띠 [되돌리기] · Ctrl+Z = 내 이번 로그인의 최근 동작부터(목록 GET /api/changes?mine=1&since_login=1)
- 나중에: 변경 이력 · 자동 처리 묶음에서 기한 없이. 단 **그 뒤 같은 영상에 다른 변경이 있으면 막는다**
  (남의 작업을 덮지 않게 — 「나중 변경부터 되돌리세요」)
- 남의 변경은 승인자만 되돌린다.
- 되돌리는 단위 = grp(사람의 동작 하나). 자동 처리는 batch_id 로 묶음 전체.

대상별 처리
- video(review · verify): 전후 스냅샷(app/reviewing.py)으로 영상 판정 · 조사기록 전체 행 · 보류를 원래대로.
  새로 생겼던 조사기록 행은 지우지 않고 취소 표시(동기화 때 삭제도 전해야 하므로).
- observation(verify): 사후 확인 표시를 지운다. (confirm · retract 행은 같은 grp 의 video 행이 처리)
- hold(edit): 사유 · 메모를 원래대로. (request · resolve 는 같은 grp 의 video 행이 처리)
- detection(cls · delete · add): 박스 종 · 삭제 표시 원래대로, 사람이 추가한 박스는 지운다.
- best_photo(exclude): 베스트 컷 제외 취소.
- shot: S3 의 uploads.undo_change 그대로(저장 폴더 이동까지 원복).
- row(0928): 기준정보 · 설정 변경 — app/rowundo.py(조사지점 · 종 목록 · 선택 항목 · 기관 정보 · 통계 조건 · 개인 설정 · 베스트 컷 기준 …).
부작용: 같은 grp 로 모인 학습 후보는 대기 중이면 지우고 선정 뒤면 제외 표시 · 보류 해제를 되돌리면 요청자에게 알림.
"""
import json

from .db import now
from . import records

ROLE_LEVEL = {"worker": 1, "approver": 2, "admin": 3}


class UndoError(Exception):
    def __init__(self, msg, status=400, detail=None):
        super().__init__(msg)
        self.status = status
        self.detail = detail


def _j(s):
    try:
        return json.loads(s) if s else None
    except Exception:
        return None


# ---------------------------------------------------------------- 되돌리기 가능 여부
def _group(conn, row):
    if row["grp"]:
        return conn.execute("SELECT * FROM change_log WHERE grp=? ORDER BY id", (row["grp"],)).fetchall()
    return [row]


def conflicts(conn, rows) -> list:
    """이 묶음 뒤에 같은 영상에 남은(되돌리지 않은) 다른 변경"""
    vids = sorted({r["video_id"] for r in rows if r["video_id"]})
    if not vids:
        return []
    top = max(r["id"] for r in rows)
    grp = rows[0]["grp"]
    q = ",".join("?" * len(vids))
    later = conn.execute(
        f"SELECT id, entity, field, actor, at, video_id FROM change_log WHERE video_id IN ({q})"
        " AND id>? AND undone_at IS NULL AND (grp IS NULL OR grp!=?) ORDER BY id",
        (*vids, top, grp or "")).fetchall()
    return [dict(r) for r in later]


def _can_touch(user, actor):
    if actor is None or actor == user["id"]:
        return True
    return ROLE_LEVEL.get(user["role"], 0) >= ROLE_LEVEL["approver"]


# ---------------------------------------------------------------- 대상별 원복
def restore_video(conn, vid, snap, actor):
    """reviewing.snapshot() 으로 뜬 상태로 영상 · 조사기록 · 보류를 되돌린다"""
    t = now()
    v = snap.get("video")
    if v:
        conn.execute(f"UPDATE videos SET {','.join(k + '=?' for k in v)} WHERE id=?", (*v.values(), vid))
    before = {o["id"]: o for o in snap.get("observations") or []}
    for cur in conn.execute("SELECT id FROM observations WHERE video_id=?", (vid,)).fetchall():
        o = before.get(cur["id"])
        if o:
            vals = {k: o[k] for k in o if k != "id"}
            vals.update(synced_at=None, updated_at=t)
            conn.execute(f"UPDATE observations SET {','.join(k + '=?' for k in vals)} WHERE id=?",
                         (*vals.values(), cur["id"]))
        else:                                   # 이 동작으로 새로 생긴 행 → 취소 표시
            conn.execute("UPDATE observations SET retracted_by=?, retracted_at=?, synced_at=NULL, updated_at=?"
                         " WHERE id=? AND retracted_at IS NULL", (actor, t, t, cur["id"]))
    cur_h = records.open_hold(conn, vid)
    sh = snap.get("hold")
    if cur_h and (not sh or cur_h["id"] != sh["id"]):
        conn.execute("UPDATE hold_requests SET resolved_by=?, resolved_at=?, resolution='canceled' WHERE id=?",
                     (actor, t, cur_h["id"]))
    if sh and (not cur_h or cur_h["id"] != sh["id"]):
        conn.execute("UPDATE hold_requests SET resolved_by=NULL, resolved_at=NULL, resolution=NULL,"
                     " reason=?, memo=? WHERE id=?", (sh["reason"], sh["memo"], sh["id"]))


def _undo_row(conn, r, actor, has_video_row):
    e, f = r["entity"], r["field"]
    b = _j(r["before"])
    if e == "video":
        restore_video(conn, r["video_id"], b or {}, actor)
    elif e == "observation" and f == "verify":
        for oid, vv in (b or {}).items():
            conn.execute("UPDATE observations SET verified_by=?, verified_at=?, updated_at=? WHERE id=?",
                         (vv.get("verified_by"), vv.get("verified_at"), now(), int(oid)))
    elif e in ("observation", "hold") and f in ("confirm", "retract", "request", "resolve"):
        if not has_video_row:
            raise UndoError("S4 이전 방식으로 남은 기록이라 되돌릴 수 없습니다")
    elif e == "hold" and f == "edit":
        conn.execute("UPDATE hold_requests SET reason=?, memo=? WHERE id=?",
                     (b.get("reason"), b.get("memo"), r["entity_id"]))
    elif e == "detection":
        if f == "add":
            conn.execute("DELETE FROM detections WHERE id=? AND added_by IS NOT NULL", (r["entity_id"],))
        else:
            conn.execute("UPDATE detections SET final_cls=?, deleted_by=?, deleted_at=? WHERE id=?",
                         (b.get("final_cls"), b.get("deleted_by"), b.get("deleted_at"), r["entity_id"]))
            if "final_sub" in b:              # 0927: 박스 세부 종(옛 기록엔 칸이 없음 — 그때는 건드리지 않는다)
                conn.execute("UPDATE detections SET final_sub=? WHERE id=?", (b.get("final_sub"), r["entity_id"]))
    elif e == "best_photo":
        conn.execute("UPDATE best_photos SET excluded_by=?, excluded_at=? WHERE id=?",
                     (b.get("excluded_by"), b.get("excluded_at"), r["entity_id"]))
    elif e == "row":                          # 0928(사용자 03:07): 기준정보 · 설정 변경(app/rowundo.py)
        from . import rowundo
        try:
            rowundo.undo(conn, r, actor)
        except rowundo.RowUndoError as ex:
            raise UndoError(str(ex), 409)
    else:
        raise UndoError("이 변경은 되돌릴 수 없습니다")


UNDO_HOOKS = []      # (conn, rows, user) — 학습 후보 · 알림 등 부작용 정리(각 모듈이 등록)


def undo_group(conn, cid, user, commit=True) -> dict:
    r = conn.execute("SELECT * FROM change_log WHERE id=?", (cid,)).fetchone()
    if not r:
        raise UndoError("변경 이력이 없습니다", 404)
    if r["undone_at"]:
        raise UndoError("이미 되돌렸습니다", 409)
    if not _can_touch(user, r["actor"]):
        raise UndoError("다른 사람의 변경은 승인 권한이 있는 계정만 되돌릴 수 있습니다", 403)
    if r["entity"] == "shot":
        from . import uploads as U
        try:
            return U.undo_change(conn, cid, user["id"])
        except U.UploadError as e:
            raise UndoError(str(e), 409 if "나중" in str(e) else 400)
    rows = [x for x in _group(conn, r) if not x["undone_at"]]
    later = conflicts(conn, rows)
    if later:
        raise UndoError("이 영상은 그 뒤에 다시 바뀌었습니다 — 나중 변경부터 되돌리세요", 409,
                        {"later": later[:20]})
    has_video = any(x["entity"] == "video" for x in rows)
    from . import train, holds              # noqa: F401 — 학습 후보 정리 · 알림 훅 등록
    t = now()
    try:
        for x in sorted(rows, key=lambda x: -x["id"]):
            _undo_row(conn, x, user["id"], has_video)
        for h in UNDO_HOOKS:
            h(conn, rows, user)
        conn.executemany("UPDATE change_log SET undone_by=?, undone_at=? WHERE id=?",
                         [(user["id"], t, x["id"]) for x in rows])
        if commit:
            conn.commit()
    except Exception:
        if commit:
            conn.rollback()
        raise
    return {"ok": True, "undone": [x["id"] for x in rows],
            "video_ids": sorted({x["video_id"] for x in rows if x["video_id"]})}


def undo_batch(conn, batch_id, user) -> dict:
    """자동 처리 묶음 되돌리기(N-2). 그 뒤 따로 고친 영상은 건너뛰고 목록으로 알려 준다."""
    heads = conn.execute(
        "SELECT grp, MAX(id) id FROM change_log WHERE batch_id=? AND undone_at IS NULL AND grp IS NOT NULL"
        " GROUP BY grp ORDER BY MAX(id) DESC", (batch_id,)).fetchall()
    if not heads:
        if conn.execute("SELECT 1 FROM change_log WHERE batch_id=?", (batch_id,)).fetchone():
            raise UndoError("이미 되돌렸거나 되돌릴 수 없는 묶음입니다", 409)
        raise UndoError("자동 처리 묶음이 없습니다", 404)
    done, skipped = 0, []
    for h in heads:
        try:
            undo_group(conn, h["id"], user)
            done += 1
        except UndoError as e:
            v = conn.execute("SELECT c.video_id, v.filename FROM change_log c LEFT JOIN videos v ON v.id=c.video_id"
                             " WHERE c.id=?", (h["id"],)).fetchone()
            skipped.append({"video_id": v["video_id"] if v else None,
                            "filename": v["filename"] if v else None, "reason": str(e)})
    from . import rules
    return {"ok": True, "undone": done, "skipped": skipped, "review": rules.count(conn)}


# ---------------------------------------------------------------- 조회
def _brief_video(s):
    if not s:
        return None
    v = s.get("video") or {}
    obs = [o for o in (s.get("observations") or []) if not o.get("retracted_at")]
    return {"status": v.get("status") or "pending",
            "items": [{"species": o["species"], "count": o["count"]} for o in obs],
            "final_species": v.get("final_species"), "final_count": v.get("final_count"),
            "note": v.get("review_note"), "shot_at": v.get("shot_at"),
            "hold": (s.get("hold") or {}).get("reason"),
            **({"site": s.get("site")} if "site" in s else {})}          # 0927b: 대상지 변경


def _text(r, b, a):
    e, f = r["entity"], r["field"]
    if e == "row":                               # 0928(03:07): 기준정보 · 설정
        return (b or {}).get("label") or "설정 변경"
    from .codes import HOLD_REASONS
    if e == "video" and f == "delete":           # 0928 #14: 조사기록 선택 삭제
        return f"조사기록 삭제 {(b or {}).get('deleted') or ''}행".replace(" 행", "")
    if e == "video" and f == "site":             # 0927b #28: 조사기록 대상지 바꾸기
        return f"대상지 변경: {(b or {}).get('site') or '미지정'} → {(a or {}).get('site') or ''}"
    if e == "video":
        bs, as_ = (b or {}).get("status"), (a or {}).get("status")
        items = " · ".join(f"{i['species']} {i['count']}" for i in (a or {}).get("items") or [])
        if as_ == "confirmed" and bs != "confirmed":
            return f"확정: {items}" if items else "확정"
        if as_ == "confirmed":
            return f"수정: {items}"
        if as_ == "hold":
            return "보류 요청: " + HOLD_REASONS.get((a or {}).get("hold") or "", "")
        if bs == "confirmed":
            return "확정 취소"
        if bs == "hold":
            return "보류 해제"
        return "검수 상태 변경"
    if e == "observation" and f == "verify":
        return "확인"
    if e == "hold" and f == "edit":
        return "보류 사유 변경: " + HOLD_REASONS.get((a or {}).get("reason") or "", "")
    if e == "detection":
        return {"cls": "개체 종 수정", "sub": "개체 세부 종", "delete": "개체 삭제", "add": "개체 추가"}.get(f, "개체 변경")
    if e == "best_photo":
        return "베스트 컷에서 삭제"
    if e == "shot":
        return "촬영 일시 수정" if f == "video" else "폴더 날짜 보정"
    return f"{e} {f}"


LISTED = ("video", "observation:verify", "hold:edit", "detection", "best_photo", "shot", "row")


def list_changes(conn, user, video_id=None, entity=None, actor=None, batch_id=None, since=None,
                 undoable=False, limit=50, offset=0) -> dict:
    """이력(F-8 · S-8) — 화면에 보일 줄만: 동작 하나에 한 줄(영상 판정은 video 행이 대표)"""
    w = ["(c.entity IN ('video','detection','best_photo','shot','row') OR (c.entity='observation' AND c.field='verify')"
         " OR (c.entity='hold' AND c.field='edit'))"]
    a = []
    if video_id:
        w.append("c.video_id=?"); a.append(video_id)
    if entity:
        w.append("c.entity=?"); a.append(entity)
    if actor:
        w.append("c.actor=?"); a.append(actor)
    if batch_id:
        w.append("c.batch_id=?"); a.append(batch_id)
    if since:
        w.append("c.at>=?"); a.append(since)
    if undoable:
        w.append("c.undone_at IS NULL")
    where = " AND ".join(w)
    total = conn.execute(f"SELECT COUNT(*) c FROM change_log c WHERE {where}", a).fetchone()["c"]
    users = {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}
    rows = conn.execute(
        f"SELECT c.*, v.filename FROM change_log c LEFT JOIN videos v ON v.id=c.video_id WHERE {where}"
        " ORDER BY c.id DESC LIMIT ? OFFSET ?", (*a, int(limit), int(offset))).fetchall()
    out = []
    for r in rows:
        b, af = _j(r["before"]), _j(r["after"])
        if r["entity"] == "video":
            b, af = _brief_video(b), _brief_video(af)
        elif r["entity"] == "row":                   # 0928: 되돌리기용 행 자료는 화면에 보내지 않는다(글만)
            b, af = {"label": (b or {}).get("label")}, None
        can = not r["undone_at"] and _can_touch(user, r["actor"])
        if can and r["entity"] != "shot":
            can = not conflicts(conn, [x for x in _group(conn, r) if not x["undone_at"]])
        out.append({"id": r["id"], "entity": r["entity"], "field": r["field"], "video_id": r["video_id"],
                    "filename": r["filename"], "at": r["at"], "actor": users.get(r["actor"]),
                    "actor_id": r["actor"], "batch_id": r["batch_id"], "text": _text(r, b, af),
                    "before": b, "after": af, "undone_at": r["undone_at"],
                    "undone_by": users.get(r["undone_by"]), "can_undo": bool(can)})
    return {"total": total, "items": out}
