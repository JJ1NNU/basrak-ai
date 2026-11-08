"""S4: 일괄 처리(06) · 사후 확인(결과 일람 07 · 상세 08).

일괄 처리 — 「자동 처리 가능」(rules.auto_eligible)과 같은 규칙으로 대상을 고르고, 작업자가 뺀 영상을 제외해
AI 판정 그대로 확정한다. 여러 종 영상은 종마다 조사기록 한 행. 묶음 번호(batch_id)로 한꺼번에 되돌린다(N-2).
사후 확인 — 일괄 확정분(verified_* 비어 있음)을 사람이 보고 [확인]하면 채운다. 그때 학습 후보도 모은다.
"""
from datetime import datetime

from . import boxes, rules, records, reviewing
from .db import now
from .lists import video_rows, brief
from .species import EMPTY_SP

SORT_CONF = lambda d: (d["empty"], d["r"]["confidence"] or 0, d["r"]["shot_at"] or "")


def _params(p):
    return {"min_conf": float(p.get("min_conf", rules.C.AUTO_MIN_CONF)),
            "include_empty": str(p.get("include_empty", rules.C.AUTO_INCLUDE_EMPTY)).lower() not in ("0", "false"),
            "include_mammal": str(p.get("include_mammal", rules.C.AUTO_INCLUDE_MAMMAL)).lower() in ("1", "true")}


def candidates(conn, p: dict) -> list:
    kw = _params(p)
    ctx = rules.context(conn)
    scope = {k: p.get(k) for k in ("from", "to", "camera", "upload_id", "run_id") if p.get(k)}
    scope["status"] = "pending"
    out = []
    for d in video_rows(conn, scope):
        if rules.auto_eligible(d["r"], ctx, **kw):
            d["kind"] = "empty" if d["empty"] else (
                "mammal" if any(ctx["fields"].get(n) == "포유류" for n in d["names"]) else
                ("bird" if all(ctx["fields"].get(n) == "조류" for n in d["names"]) else "other"))
            out.append(d)
    out.sort(key=SORT_CONF)
    return out


def preview(conn, p: dict, limit=16, offset=0) -> dict:
    ds = candidates(conn, p)
    comp = {"bird": 0, "empty": 0, "mammal": 0, "other": 0}
    for d in ds:
        comp[d["kind"]] += 1
    pend = rules.count(conn)["pending"]
    items = brief(conn, ds[offset: offset + limit], with_obs=False)
    for it, d in zip(items, ds[offset: offset + limit]):
        it["kind"] = d["kind"]
    out = {"total": len(ds), "composition": comp, "pending": pend, "params": _params(p), "items": items}
    if str(p.get("groups", "")) in ("1", "true"):
        # 0927 #7: 자동 확정 전에 세부 종을 한 편씩 고를 영상 — AI 판정에 상위 분류군(맹금류 · 오리과 …)이 있는 대상 전부
        from .ksl import scope_of
        gs = {n for d in ds for n in d["names"] if scope_of(conn, n)}
        gd = [d for d in ds if any(n in gs for n in d["names"])]
        gi = brief(conn, gd, with_obs=False)
        for it, d in zip(gi, gd):
            it["groups"] = [{"species": n, "count": int(d["counts"].get(n) or 1)} for n in sorted(d["names"]) if n in gs]
        out["group_items"] = gi
    return out


def _ai_items(d):
    if d["empty"]:
        return [(EMPTY_SP, 0)]
    its = [(n, int(d["counts"].get(n) or 1)) for n in sorted(d["names"])]
    return its or [(d["ai"], 1)]


def _subs(conn, subs):
    """0927 #7: {영상 id: {상위 분류군: 세부 종 KTSN}} — 표준 목록에 있는 KTSN 만"""
    out = {}
    for vid, m in (subs or {}).items():
        if not isinstance(m, dict):
            raise ValueError("subs 형식이 잘못되었습니다")
        for sp, k in m.items():
            k = str(k or "").strip()
            if not k:
                continue
            if not conn.execute("SELECT 1 FROM ksl_species WHERE ktsn=?", (k,)).fetchone():
                raise ValueError(f"표준 목록에 없는 세부 종입니다: {k}")
            out.setdefault(int(vid), {})[str(sp)] = k
    return out


def _overrides(conn, items):
    """0927b(사용자 17:54 #19): 세부 종 고르기 창에서 박스를 고친 영상 — {영상 id: [{species, count, sub}]}(박스 기준 결과).
    그 영상은 AI 판정 대신 이 줄로 확정한다. 세부 종 KTSN 은 표준 목록에 있는 것만"""
    out = {}
    for vid, rows in (items or {}).items():
        if not isinstance(rows, list) or not rows:
            raise ValueError("items 형식이 잘못되었습니다")
        its = []
        for x in rows:
            if not isinstance(x, dict) or not str(x.get("species") or "").strip():
                raise ValueError("items 형식이 잘못되었습니다")
            k = str(x.get("sub") or "").strip()
            if k and not conn.execute("SELECT 1 FROM ksl_species WHERE ktsn=?", (k,)).fetchone():
                raise ValueError(f"표준 목록에 없는 세부 종입니다: {k}")
            its.append({"species": str(x["species"]).strip(), "count": int(x.get("count") or 0), **({"sub": k} if k else {})})
        out[int(vid)] = its
    return out


def _per(conn, rows, per):
    """06-1 종별 영상 수(세부 종을 골랐으면 세부 종 이름) — 영상마다 이름 한 번"""
    for name in {(_ksl_name(conn, x.get("sub")) or x["species"]) for x in rows}:
        per[name] = per.get(name, 0) + 1


def _ksl_name(conn, k):
    if not k:
        return None
    r = conn.execute("SELECT name_ko FROM ksl_species WHERE ktsn=?", (k,)).fetchone()
    return r["name_ko"] if r else None


def confirm(conn, p: dict, actor, exclude_ids=(), subs=None, items=None) -> dict:
    """K-19 [N건 자동 확정] — 미리보기와 같은 조건으로 다시 골라(그 사이 바뀐 영상은 자연히 빠진다) 확정.
    subs(0927) = 자동 확정 전에 고른 세부 종 {영상 id: {종: KTSN}} ·
    items(0927b) = 세부 종 고르기 창에서 박스를 고친 영상의 결과 {영상 id: [{species, count, sub}]} — 그 영상은 이 줄로.
    반환 per(0927b) = 종별 영상 수(06-1 — 화면이 확정한 영상 목록을 다시 받지 않게)"""
    ex = {int(x) for x in exclude_ids or ()}
    sm = _subs(conn, subs)
    om = _overrides(conn, items)
    ds = [d for d in candidates(conn, p) if d["r"]["id"] not in ex]
    batch_id = f"auto-{datetime.now().strftime('%Y%m%dT%H%M%S')}-{actor}"
    n, per = 0, {}
    try:
        for d in ds:
            v = conn.execute("SELECT * FROM videos WHERE id=?", (d["r"]["id"],)).fetchone()
            m = sm.get(d["r"]["id"]) or {}
            rows = om.get(d["r"]["id"]) or [{"species": s, "count": c, **({"sub": m[s]} if m.get(s) else {})}
                                             for s, c in _ai_items(d)]
            reviewing.apply_review(conn, v, actor, status="confirmed", items=rows,
                                   source="batch", batch_id=batch_id)
            _per(conn, rows, per)
            for sp_, k in m.items():            # 0927: 고른 세부 종을 그 종 박스(세부 종 없는 것)에도 — 라벨이 세부 종으로
                if k:
                    boxes.set_sub_where(conn, v["id"], sp_, None, k)
            n += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"ok": True, "batch_id": batch_id, "confirmed": n, "excluded": len(ex), "review": rules.count(conn),
            "per": per}


def verify(conn, video_ids, actor) -> dict:
    """[확인](S-14 현재 화면 일괄 확인 · D-7 · F-7) — 확정된 영상의 조사기록에 사후 확인 표시.
    이미 확인된 행(개별 확정은 확정 때 채워짐)은 건드리지 않는다. 한 번의 요청 = 되돌리기 묶음 하나."""
    ids = sorted({int(x) for x in video_ids or ()})
    if not ids:
        return {"ok": True, "verified": 0, "videos": 0}
    q = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT id, video_id, verified_by, verified_at FROM observations WHERE video_id IN ({q})"
                        " AND retracted_at IS NULL AND verified_at IS NULL", ids).fetchall()
    if not rows:
        return {"ok": True, "verified": 0, "videos": 0}
    grp, t = records.new_grp(), now()
    by_video = {}
    for r in rows:
        by_video.setdefault(r["video_id"], {})[str(r["id"])] = {"verified_by": None, "verified_at": None}
    for vid, before in by_video.items():
        conn.execute(f"UPDATE observations SET verified_by=?, verified_at=?, updated_at=?, synced_at=NULL"
                     f" WHERE id IN ({','.join('?' * len(before))})", (actor, t, t, *[int(k) for k in before]))
        records.change(conn, "observation", int(next(iter(before))), vid, "verify", before,
                       {k: {"verified_by": actor, "verified_at": t} for k in before}, actor, grp=grp)
        from . import train                 # 사람이 본 일괄 확정분 → 학습 후보에 넣는다
        train.on_change(conn, vid, grp)
    conn.commit()
    return {"ok": True, "verified": len(rows), "videos": len(by_video), "grp": grp,
            "undo_id": conn.execute("SELECT MAX(id) m FROM change_log WHERE grp=?", (grp,)).fetchone()["m"]}
