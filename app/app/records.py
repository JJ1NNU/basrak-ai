"""S2: 조사기록(observations) · 변경 이력(change_log) · 보류 요청(hold_requests) 기록.

확정 경로(PATCH /api/videos/{id}/review · POST /api/review/bulk-confirm)가 여기만 부른다.
함수들은 커밋하지 않는다 — 영상 UPDATE 와 같은 트랜잭션으로 묶도록 부르는 쪽에서 커밋한다.

- 확정(confirmed 가 됨 · 확정 상태에서 종/개체수/비고 변경): 종마다 observations 1행 UPSERT,
  빠진 종의 행은 취소 표시, change_log 1행(field='confirm', 확정 전후 스냅샷).
- 확정 취소(confirmed → pending/hold): observations 를 지우지 않고 retracted_* 표시 +
  change_log 1행(field='retract'). 동기화 때 서버에도 삭제를 전해야 하므로 행은 남긴다.
- 보류 요청/해제: hold_requests 1행 + change_log(entity='hold').
"""
import json, re
from pathlib import Path

from .db import now
from .codes import OBS_SOURCES, HOLD_REASONS, HOLD_REASONS_LEGACY
from .species import canon, is_empty, kor, EMPTY_SP, canon_counts, video_name
from . import master


def _j(v):
    return json.dumps(v, ensure_ascii=False) if v is not None else None


def change(conn, entity, entity_id, video_id, field, before, after, actor, batch_id=None, at=None,
           grp=None):
    """변경 이력 1행. grp = 사람의 동작 하나(S4) — 한 동작이 여러 행을 남기면 같은 grp 로 묶어
    되돌리기가 묶음째 되돌린다(app/changes.py)."""
    cur = conn.execute(
        "INSERT INTO change_log(entity,entity_id,video_id,field,before,after,actor,at,batch_id,grp)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (entity, entity_id, video_id, field, _j(before), _j(after), actor, at or now(), batch_id, grp))
    return cur.lastrowid


def new_grp() -> str:
    import uuid
    return uuid.uuid4().hex[:16]


# ---------------------------------------------------------------- 스냅샷
def _video_snapshot(conn, v):
    """영상 → 지점 · 촬영 스냅샷 (확정 순간 값)"""
    folder = v["site_folder"] or Path((v["src_path"] or "").replace("\\", "/")).parent.name or None
    cam = v["camera_id"] if "camera_id" in v.keys() else None
    site = None
    if cam:
        r = conn.execute("SELECT * FROM site_master WHERE id=?", (cam,)).fetchone()
        site = dict(r) if r else None
    if site is None and folder:
        site = master.site_for(conn, folder)
        if site and not cam:
            cam = site["id"]
    site = site or {}
    shot = v["shot_at"]
    keys = v.keys()
    return {
        "run_id": v["run_id"], "filename": v["filename"], "camera_id": cam,
        "site_folder": site.get("folder_name") or folder,
        "site_code": site.get("site_code"), "site_type": site.get("site_type"),
        "pos_x": site.get("pos_x"), "pos_y": site.get("pos_y"),
        "shot_at": shot,
        "shot_date": shot[:10] if shot and len(shot) >= 10 else None,
        "shot_time": shot[11:16] if shot and len(shot) >= 16 else None,
        "shot_src": v["shot_src"] if "shot_src" in keys else None,
        "is_night": v["is_night"] if "is_night" in keys else None,
        "sat_mean": v["sat_mean"] if "sat_mean" in keys else None,
    }


def _species_snapshot(conn, name, sub=None):
    """확정 순간의 종 스냅샷. sub = 세부 종 KTSN(상위 분류군에서 사람이 고른 것) —
    있으면 학명 · 등급 · 천연기념물은 세부 종 값, 종 이름(species)은 상위 분류군 그대로.
    0926: 종 목록에 없는 이름은 국가 표준 종목록에서 찾아 학명 · 등급을 채운다(「기타」 입력)."""
    name = canon(name) or EMPTY_SP
    none = {"sub_ktsn": None, "sub_name": None}
    if is_empty(name):
        return {"species": EMPTY_SP, "species_code": None, "free_name": 0,
                "sci_name": None, "field": None, "grade": None, "natmon": 0, **none}
    from . import ksl
    info = master.species_by_name(conn).get(name)
    if not info:                               # 「기타(직접 입력)」 — 마스터에 없는 이름
        k = ksl.by_name(conn, name)
        return {"species": name, "species_code": None, "free_name": 1,
                "sci_name": k["sci_name"] if k else None, "field": k["cls"] if k else None,
                "grade": k["grade"] if k else None, "natmon": k["natmon"] if k else 0, **none}
    out = {"species": name, "species_code": info.get("code"), "free_name": 0,
           "sci_name": info.get("sci_name"), "field": info.get("field"),
           "grade": info.get("grade"), "natmon": info.get("natmon") or 0, **none}
    k = ksl.get(conn, sub) if sub and ksl.scope_of(conn, name) else None
    if k:
        out.update(sub_ktsn=k["ktsn"], sub_name=k["name_ko"], sci_name=k["sci_name"],
                   grade=k["grade"], natmon=k["natmon"])
    return out


def item_parts(it):
    """확정 항목 (종, 개체수[, 세부 종]) → (종, 개체수, 세부 종). 세부 종 None = 전의 값 유지, '' = 지움"""
    return it[0], it[1], (it[2] if len(it) > 2 else None)


_OBS_BRIEF = ("id", "species", "count", "source", "confirmed_by", "confirmed_at", "note", "sub_ktsn", "sub_name")


def active_observations(conn, video_id):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM observations WHERE video_id=? AND retracted_at IS NULL ORDER BY id",
        (video_id,)).fetchall()]


def _brief(rows):
    return [{k: r.get(k) for k in _OBS_BRIEF} for r in rows] or None


# ---------------------------------------------------------------- 확정 · 취소
def default_items(v, species=None, count=None):
    """PATCH 가 종 · 개체수 하나만 보낸 경우 → [(종, 개체수)]"""
    sp = canon(species) if species else None
    if not sp:
        sp = v["final_species"] or video_name(v["dominant"])
    sp = canon(sp)
    if is_empty(sp):
        return [(EMPTY_SP, 0)]
    if count is None:
        count = v["final_count"]
    if count is None:
        try:
            count = canon_counts(json.loads(v["count_json"] or "{}")).get(sp)
        except Exception:
            count = None
    return [(sp, 1 if count is None else int(count))]


def record_confirm(conn, v, items, actor, source="manual", batch_id=None, note=None,
                   at=None, log_change=True, grp=None):
    """영상 v(videos 행)의 확정 결과를 조사기록에 반영. 반환 (observation id 목록, change_log id)

    at · log_change 는 기존 확정분을 옮길 때(migrations)만 쓴다 — 확정 시각은 원래 값,
    사람의 동작이 아니므로 변경 이력은 남기지 않는다."""
    if source not in OBS_SOURCES:
        raise ValueError(f"잘못된 확정 방식: {source}")
    t = at or now()
    before = active_observations(conn, v["id"])
    snap = _video_snapshot(conn, v)
    merged = {}
    prev_sub = {}                              # 종 → 전의 세부 종들(0927: 한 종에 세부 종이 여럿일 수 있다)
    for r in before:
        prev_sub.setdefault(r["species"], []).append(r.get("sub_ktsn") or "")
    for it in items:                           # 같은 (종, 세부 종)이 두 번 오면 합치지 않고 뒤의 값
        sp, cnt, sub = item_parts(it)
        if sub is None:                        # 세부 종을 말하지 않은 확정(일괄 처리 · 개체수만 고침) → 전의 값이 하나면 그것
            ps = prev_sub.get(canon(sp)) or []
            sub = ps[0] if len(ps) == 1 else ""
        s = _species_snapshot(conn, sp, sub or None)
        merged[(s["species"], s["sub_ktsn"] or "")] = (s, 0 if s["species"] == EMPTY_SP else cnt)
    if any(k[0] == EMPTY_SP for k in merged) and len(merged) > 1:  # 동물이 있으면 빈영상 행은 두지 않는다
        merged = {k: x for k, x in merged.items() if k[0] != EMPTY_SP}
    ids = []
    verified = (actor, t) if source == "manual" else (None, None)   # 사람이 직접 본 확정
    for (name, subk), (s, cnt) in merged.items():
        row = {**snap, **s, "count": cnt, "confirmed_by": actor, "confirmed_at": t,
               "source": source, "batch_id": batch_id, "note": note,
               "verified_by": verified[0], "verified_at": verified[1],
               "retracted_by": None, "retracted_at": None, "synced_at": None, "updated_at": t}
        old = conn.execute("SELECT id FROM observations WHERE video_id=? AND species=? AND COALESCE(sub_ktsn,'')=?",
                           (v["id"], name, subk)).fetchone()
        if old:
            conn.execute(f"UPDATE observations SET {','.join(k + '=?' for k in row)} WHERE id=?",
                         (*row.values(), old["id"]))
            ids.append(old["id"])
        else:
            row["video_id"] = v["id"]
            cur = conn.execute(
                f"INSERT INTO observations({','.join(row)}) VALUES({','.join('?' * len(row))})",
                tuple(row.values()))
            ids.append(cur.lastrowid)
    for r in before:                           # 이번 확정에서 빠진 (종, 세부 종) → 취소 표시
        if (r["species"], r.get("sub_ktsn") or "") not in merged:
            conn.execute("UPDATE observations SET retracted_by=?, retracted_at=?, synced_at=NULL,"
                         " updated_at=? WHERE id=?", (actor, t, t, r["id"]))
    if not log_change:
        return ids, None
    after = active_observations(conn, v["id"])
    cid = change(conn, "observation", ids[0] if ids else None, v["id"], "confirm",
                 _brief(before), _brief(after), actor, batch_id, t, grp=grp)
    return ids, cid


def record_retract(conn, video_id, actor, batch_id=None, grp=None):
    """확정 취소 — 살아 있는 행이 없으면 아무것도 남기지 않는다(None)"""
    before = active_observations(conn, video_id)
    if not before:
        return None
    t = now()
    conn.execute("UPDATE observations SET retracted_by=?, retracted_at=?, synced_at=NULL, updated_at=?"
                 " WHERE video_id=? AND retracted_at IS NULL", (actor, t, t, video_id))
    return change(conn, "observation", before[0]["id"], video_id, "retract",
                  _brief(before), None, actor, batch_id, t, grp=grp)


# ---------------------------------------------------------------- 보류
_LABEL_TO_CODE = {v: k for k, v in HOLD_REASONS.items()}
_LABEL_TO_CODE["기타(메모로 설명)"] = "other"  # S2 가안 문구(2026-09-22 「메모 없음」으로 확정)


def parse_hold_note(note):
    """0831 화면의 보류 비고 「사유 · 메모」 → (사유 코드, 메모)"""
    t = (note or "").strip()
    if not t:
        return "other", None
    head, _, rest = t.partition(" · ")
    head = head.strip()
    code = HOLD_REASONS_LEGACY.get(head) or _LABEL_TO_CODE.get(head) or \
        (head if head in HOLD_REASONS else None)
    if code is None:
        return "other", t
    memo = rest.strip() or None
    if code == "other" and head not in ("기타", "메모 없음", "기타(메모로 설명)", "other"):
        memo = head + (" · " + memo if memo else "")   # 「종 판정 불가」 등 원래 사유를 메모로 보존
    return code, memo


def open_hold(conn, video_id):
    return conn.execute("SELECT * FROM hold_requests WHERE video_id=? AND resolved_at IS NULL"
                        " ORDER BY id DESC LIMIT 1", (video_id,)).fetchone()


def record_hold(conn, video_id, actor, reason=None, memo=None, note=None, at=None, grp=None):
    """보류 요청 1행. reason 이 없으면 비고(「사유 · 메모」)에서 읽는다."""
    if reason not in HOLD_REASONS:
        reason, memo2 = parse_hold_note(note)
        memo = memo if memo is not None else memo2
    t = at or now()
    cur = conn.execute("INSERT INTO hold_requests(video_id,reason,memo,requested_by,requested_at)"
                       " VALUES(?,?,?,?,?)", (video_id, reason, memo, actor, t))
    hid = cur.lastrowid
    change(conn, "hold", hid, video_id, "request", None,
           {"reason": reason, "memo": memo}, actor, None, t, grp=grp)
    return hid


def resolve_hold(conn, video_id, actor, resolution, grp=None):
    h = open_hold(conn, video_id)
    if not h:
        return None
    t = now()
    conn.execute("UPDATE hold_requests SET resolved_by=?, resolved_at=?, resolution=? WHERE id=?",
                 (actor, t, resolution, h["id"]))
    change(conn, "hold", h["id"], video_id, "resolve", {"reason": h["reason"]},
           {"resolution": resolution}, actor, None, t, grp=grp)
    return h["id"]
