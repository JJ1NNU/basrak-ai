"""S4: 보류함(09 · 10) · 회신 · 보류 해제 · 앱 안 알림.

보류 = 다른 검수자에게 「확인 요청」. 요청은 검수 저장(PATCH /api/videos/{id}/review status=hold)이 만들고
여기서는 목록 · 사유 바꾸기(B-21) · 회신(B-24 · E-8 · D-9 계속 보류) · 판정 확정(E-7 · D-8)을 다룬다.
알림(notifications): 회신 · 보류 해제 · 해제 취소를 요청자에게, 판독 완료(N-11)는 runner 가 넣는다.
"""
from datetime import datetime

from . import records, reviewing, codes as C
from .db import now
from .lists import brief, video_rows


class HoldError(ValueError):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


# ---------------------------------------------------------------- 알림
def notify(conn, user_id, kind, body, link=None):
    if not user_id:
        return None
    return conn.execute("INSERT INTO notifications(user_id, kind, body, link, created_at) VALUES(?,?,?,?,?)",
                        (user_id, kind, body, link, now())).lastrowid


def notifications(conn, user, unread=False, limit=30, offset=0) -> dict:
    w, a = "user_id=?", [user["id"]]
    if unread:
        w += " AND read_at IS NULL"
    n_unread = conn.execute("SELECT COUNT(*) c FROM notifications WHERE user_id=? AND read_at IS NULL",
                            (user["id"],)).fetchone()["c"]
    rows = conn.execute(f"SELECT * FROM notifications WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?",
                        (*a, limit, offset)).fetchall()
    return {"unread": n_unread, "items": [dict(r) for r in rows]}


def mark_read(conn, user, nid=None) -> int:
    if nid is None:
        n = conn.execute("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL",
                         (now(), user["id"])).rowcount
    else:
        n = conn.execute("UPDATE notifications SET read_at=COALESCE(read_at, ?) WHERE id=? AND user_id=?",
                         (now(), nid, user["id"])).rowcount
        if not n:
            raise HoldError("알림이 없습니다", 404)
    conn.commit()
    return n


# ---------------------------------------------------------------- 보류함
def _hold(conn, hid):
    h = conn.execute("SELECT * FROM hold_requests WHERE id=?", (hid,)).fetchone()
    if not h:
        raise HoldError("보류 요청이 없습니다", 404)
    return h


def _days(t):
    try:
        return max(0, (datetime.now() - datetime.fromisoformat(t)).days)
    except Exception:
        return None


def list_holds(conn, user, p: dict, limit=50, offset=0) -> dict:
    """보류함 카드(B-14 사유별 · B-15 조회 범위) — 요청이 최근인 것부터"""
    w, a = ["h.resolved_at IS NULL"], []
    if p.get("reason") in C.HOLD_REASONS:
        w.append("h.reason=?"); a.append(p["reason"])
    if p.get("mine"):
        w.append("h.requested_by=?"); a.append(user["id"])
    for k, op in (("from", ">="), ("to", "<=")):
        v = (p.get(k) or "").strip()
        if v:
            w.append(f"substr(h.requested_at,1,{len(v)}) {op} ?"); a.append(v)
    where = " AND ".join(w)
    counts = {k: 0 for k in C.HOLD_REASONS}
    base_w = " AND ".join(x for x in w if not x.startswith("h.reason"))
    base_a = [x for x in a if x not in C.HOLD_REASONS]
    for r in conn.execute(f"SELECT h.reason, COUNT(*) c FROM hold_requests h WHERE {base_w} GROUP BY h.reason", base_a):
        counts[r["reason"]] = r["c"]
    total = conn.execute(f"SELECT COUNT(*) c FROM hold_requests h WHERE {where}", a).fetchone()["c"]
    rows = conn.execute(f"SELECT h.*, (SELECT COUNT(*) FROM hold_replies r WHERE r.hold_id=h.id) n_rep"
                        f" FROM hold_requests h WHERE {where} ORDER BY h.requested_at DESC, h.id DESC"
                        " LIMIT ? OFFSET ?", (*a, limit, offset)).fetchall()
    users = {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}
    vids = [r["video_id"] for r in rows]
    vb = {b["id"]: b for b in brief(conn, video_rows(conn, {"ids": ",".join(map(str, vids))}) if vids else [],
                                    users)}
    items = []
    for r in rows:
        last = conn.execute("SELECT * FROM hold_replies WHERE hold_id=? ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
        days = _days(r["requested_at"])
        items.append({"id": r["id"], "video": vb.get(r["video_id"]), "reason": r["reason"],
                      "reason_label": C.HOLD_REASONS.get(r["reason"]), "memo": r["memo"],
                      "requested_by": users.get(r["requested_by"]), "requested_by_id": r["requested_by"],
                      "requested_at": r["requested_at"], "days": days,
                      "stale": days is not None and days >= C.HOLD_STALE_DAYS, "replies": r["n_rep"],
                      "last_reply": {"by": users.get(last["user_id"]), "body": last["body"],
                                     "at": last["created_at"]} if last else None})
    return {"total": total, "counts": counts, "items": items}


def edit_hold(conn, hid, actor, reason=None, memo=None) -> dict:
    """B-21 보류 사유 바꾸기(메모도)"""
    h = _hold(conn, hid)
    if h["resolved_at"]:
        raise HoldError("이미 해제된 보류입니다", 409)
    if reason is not None and reason not in C.HOLD_REASONS:
        raise HoldError("잘못된 보류 사유")
    before = {"reason": h["reason"], "memo": h["memo"]}
    after = {"reason": reason if reason is not None else h["reason"], "memo": memo if memo is not None else h["memo"]}
    if before == after:
        return {"ok": True}
    conn.execute("UPDATE hold_requests SET reason=?, memo=? WHERE id=?", (after["reason"], after["memo"], hid))
    cid = records.change(conn, "hold", hid, h["video_id"], "edit", before, after, actor, grp=records.new_grp())
    conn.commit()
    return {"ok": True, "undo_id": cid, **after}


def replies(conn, hid) -> list:
    _hold(conn, hid)
    users = {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}
    return [{"id": r["id"], "by": users.get(r["user_id"]), "by_id": r["user_id"], "body": r["body"],
             "at": r["created_at"]} for r in conn.execute(
        "SELECT * FROM hold_replies WHERE hold_id=? ORDER BY id", (hid,))]


def add_reply(conn, hid, actor, body) -> dict:
    """B-24 · E-8 [회신 남기기] · D-9 [계속 보류] — 보류는 유지. 요청자 · 앞서 회신한 사람에게 알림"""
    h = _hold(conn, hid)
    body = (body or "").strip()
    if not body:
        raise HoldError("내용을 입력하세요")
    rid = conn.execute("INSERT INTO hold_replies(hold_id, user_id, body, created_at) VALUES(?,?,?,?)",
                       (hid, actor, body, now())).lastrowid
    fn = conn.execute("SELECT filename FROM videos WHERE id=?", (h["video_id"],)).fetchone()
    who = {h["requested_by"]} | {r["user_id"] for r in conn.execute(
        "SELECT DISTINCT user_id FROM hold_replies WHERE hold_id=?", (hid,))}
    name = conn.execute("SELECT display_name FROM users WHERE id=?", (actor,)).fetchone()
    for u in who - {actor, None}:
        notify(conn, u, "hold_reply", f"{fn['filename'] if fn else '영상'} 보류에 {name['display_name'] if name else ''}님이"
               f" 회신: {body[:60]}", f"#hold?id={hid}")
    conn.commit()
    return {"ok": True, "id": rid}


def resolve(conn, hid, actor, items=None, species=None, count=None, note=None) -> dict:
    """E-7 · D-8 [판정 확정] — 현재(또는 고친) 판정으로 확정하고 보류를 푼다 · 요청자에게 알림 · 다음 보류 영상"""
    h = _hold(conn, hid)
    if h["resolved_at"]:
        raise HoldError("이미 해제된 보류입니다", 409)
    v = conn.execute("SELECT * FROM videos WHERE id=?", (h["video_id"],)).fetchone()
    if not v:
        raise HoldError("영상이 없습니다", 404)
    res = reviewing.apply_review(conn, v, actor, status="confirmed", items=items, species=species, count=count,
                                 note=note, source="manual")
    obs = conn.execute("SELECT species, count, sub_name FROM observations WHERE video_id=? AND retracted_at IS NULL",
                       (v["id"],)).fetchall()
    what = " · ".join(f"{o['sub_name'] or o['species']} {o['count']}" for o in obs)
    if h["requested_by"] and h["requested_by"] != actor:
        notify(conn, h["requested_by"], "hold_resolved",
               f"{v['filename']} 보류를 해제했습니다 · 결과 확정: {what}", f"#video?id={v['id']}")
    conn.commit()
    nxt = conn.execute("SELECT id, video_id FROM hold_requests WHERE resolved_at IS NULL"
                       " ORDER BY requested_at DESC, id DESC LIMIT 1").fetchone()
    return {"ok": True, "undo_id": res.get("undo_id"), "result": what,
            "next": {"hold_id": nxt["id"], "video_id": nxt["video_id"]} if nxt else None,
            "left": conn.execute("SELECT COUNT(*) c FROM hold_requests WHERE resolved_at IS NULL").fetchone()["c"]}


def export_rows(conn, user, p: dict) -> list:
    """B-25 [보류 목록 내보내기]"""
    data = list_holds(conn, user, p, limit=100000)
    out = []
    for it in data["items"]:
        v = it["video"] or {}
        out.append({"영상": v.get("filename"), "카메라": v.get("camera"), "촬영일시": (v.get("shot_at") or "").replace("T", " "),
                    "AI 판정": " · ".join(v.get("species") or []), "사유": it["reason_label"], "메모": it["memo"] or "",
                    "요청자": it["requested_by"], "요청일시": (it["requested_at"] or "").replace("T", " "),
                    "경과(일)": it["days"], "회신": it["replies"]})
    return out


def _undo_hook(conn, rows, user):
    """보류 해제를 되돌리면 요청자에게 알린다(보류가 다시 열림)"""
    for r in rows:
        if r["entity"] == "hold" and r["field"] == "resolve":
            h = conn.execute("SELECT h.requested_by, v.filename FROM hold_requests h LEFT JOIN videos v"
                             " ON v.id=h.video_id WHERE h.id=?", (r["entity_id"],)).fetchone()
            if h and h["requested_by"] and h["requested_by"] != user["id"]:
                notify(conn, h["requested_by"], "hold_reopened",
                       f"{h['filename'] or '영상'} 보류 해제가 취소되어 다시 보류함에 있습니다", f"#hold?id={r['entity_id']}")


from . import changes as _ch                                   # noqa: E402
_ch.UNDO_HOOKS.append(_undo_hook)
