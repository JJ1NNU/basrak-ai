"""S4: 영상 한 편의 검수 결과 저장 — 확정 · 수정 · 보류 · 보류 해제 · 확정 취소가 모두 여기로 모인다.

부르는 곳: PATCH /api/videos/{id}/review · POST /api/review/bulk-confirm(0831) ·
일괄 처리(auto-confirm) · 조사기록 수정 · 보류 해제 · 결과 일람.

S2 의 기록(조사기록 · 변경 이력 · 보류 요청)에 더해, 동작 하나마다 영상 상태 전체의 전후 스냅샷을
change_log(entity='video', field='review') 한 행으로 남긴다. 되돌리기(app/changes.py)는 이 행 하나로
영상 · 조사기록 · 보류를 한꺼번에 원래대로 돌린다. 같은 동작이 남긴 행은 모두 같은 grp.
커밋은 부르는 쪽 — 영상 UPDATE 와 기록이 한 트랜잭션.
"""
import json

from .db import now
from . import records
from .codes import OBS_SOURCES
from .species import canon, EMPTY_SP

VIDEO_FIELDS = ("status", "final_species", "final_count", "review_note", "reviewed_by", "reviewed_at", "shot_at")


class ReviewError(ValueError):
    """화면에 그대로 보여 줄 수 있는 거절 사유(API 가 400 으로 바꾼다)"""


def snapshot(conn, vid) -> dict:
    """되돌리기용 영상 상태 — videos 판정 칸 · 조사기록 전체 행(취소분 포함) · 열린 보류"""
    v = conn.execute(f"SELECT {','.join(VIDEO_FIELDS)} FROM videos WHERE id=?", (vid,)).fetchone()
    obs = [dict(r) for r in conn.execute("SELECT * FROM observations WHERE video_id=? ORDER BY id", (vid,))]
    h = records.open_hold(conn, vid)
    return {"video": dict(v) if v else None, "observations": obs,
            "hold": {"id": h["id"], "reason": h["reason"], "memo": h["memo"]} if h else None}


def log_review(conn, vid, before, actor, batch_id=None, grp=None, field="review"):
    """스냅샷 전후를 change_log 한 행으로. 반환 = 그 행 id (= 되돌리기 id)"""
    after = snapshot(conn, vid)
    return records.change(conn, "video", vid, vid, field, before, after, actor, batch_id, grp=grp)


def _items(raw):
    if not raw:
        return None
    try:
        out = []
        for x in raw:
            n = x.get("count")
            sub = x.get("sub")                 # 0926: 세부 종 KTSN — 없으면 None(전의 값), '' = 지움
            out.append((canon(str(x.get("species") or "")) or EMPTY_SP, None if n is None else int(n),
                        None if sub is None else str(sub).strip()))
        return out
    except (AttributeError, TypeError, ValueError):
        raise ReviewError("items 형식이 잘못되었습니다")


def apply_review(conn, v, actor, status=None, species=None, count=None, shot_at=None, note=None,
                 items=None, source=None, batch_id=None, hold_reason=None, hold_memo=None,
                 grp=None, log=True) -> dict:
    """v: videos 행. 반환: S2 응답 칸(observation_ids · change_id · hold_id) + undo_id · grp.
    바뀐 것이 없으면 {}."""
    source = source or "manual"
    if source not in OBS_SOURCES:
        raise ReviewError("잘못된 확정 방식")
    its = _items(items)
    sets, vals = [], []
    t = now()
    if status:
        if status not in ("confirmed", "hold", "pending"):
            raise ReviewError("잘못된 상태")
        sets += ["status=?"]; vals += [status]
        if status == "confirmed":
            sets += ["reviewed_by=?", "reviewed_at=?"]; vals += [actor, t]
    sp, cnt = species, count
    if its and sp is None:                     # 여러 종이면 개체수가 가장 많은 종을 영상 대표로
        sp, cnt = max(its, key=lambda x: (x[1] or 0))[:2]
    for col, val in (("final_species", sp), ("final_count", cnt), ("shot_at", shot_at),
                     ("review_note", note)):
        if col == "final_species" and val is not None:
            val = canon(val)                   # S2: 옛 이름 · 「배경」 입력도 새 이름으로 저장
        if val is not None:
            sets += [f"{col}=?"]; vals += [val]
    if not sets:
        return {}
    grp = grp or records.new_grp()
    before = snapshot(conn, v["id"]) if log else None
    prev = v["status"] or "pending"
    conn.execute(f"UPDATE videos SET {','.join(sets)} WHERE id=?", (*vals, v["id"]))
    nv = conn.execute("SELECT * FROM videos WHERE id=?", (v["id"],)).fetchone()
    cur = nv["status"] or "pending"
    out = {}
    if cur == "hold" and prev != "hold":
        out["hold_id"] = records.record_hold(conn, v["id"], actor, hold_reason, hold_memo, note, grp=grp)
    elif prev == "hold" and cur != "hold":
        records.resolve_hold(conn, v["id"], actor, "confirmed" if cur == "confirmed" else "released", grp=grp)
    touched = any(x is not None for x in (species, count, note, its, shot_at))
    if cur == "confirmed" and (prev != "confirmed" or touched):
        rows = its or records.default_items(nv, sp, cnt)
        ids, cid = records.record_confirm(conn, nv, rows, actor, source, batch_id, nv["review_note"], grp=grp)
        out.update(observation_ids=ids, change_id=cid)
    elif prev == "confirmed" and cur != "confirmed":
        cid = records.record_retract(conn, v["id"], actor, batch_id, grp=grp)
        if cid:
            out["change_id"] = cid
    if log:
        out["undo_id"] = log_review(conn, v["id"], before, actor, batch_id, grp)
        out["grp"] = grp
    if cur == "confirmed" or prev == "confirmed":            # S4: 학습 후보 자동 수집(다시 계산)
        from . import train
        train.on_change(conn, v["id"], grp)
    return out
