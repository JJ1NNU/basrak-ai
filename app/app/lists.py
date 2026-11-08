"""S4: 작업 · 검수 목록 — 실행(run)을 가리지 않고 「기간 · 카메라」 조건으로(결정 6).

- video_rows / video_list: 개별 검수(05) · 결과 일람(07) · 선별 검수 · 작업 표 칸을 누른 목록의 공통 원천
- work_summary: 홈 · 작업 탭 · 검수 탭의 「총 미검수 + 자동 처리 가능」 등 수치(어디서나 같은 규칙 rules.py)
- work_grid: 작업 탭 진행도(카메라 × 월 · 일) — 자동 처리 · 작업자 검수 · 미검수 · 보류
"""
import json

from . import rules, master, codes as C
from .ledger import _ints, _strs, cam_label
from .species import canon, canon_counts, video_name, is_empty, EMPTY_SP, KOR

_LIGHT = ("v.id, v.run_id, v.upload_id, v.filename, v.camera_id, v.shot_at, v.media_kind, v.duration_sec,"
          " v.is_night, COALESCE(v.status,'pending') status, v.dominant, v.confidence, v.count_json,"
          " v.final_species, v.final_count, v.reviewed_by, v.reviewed_at, v.created_at")
_NOT_ANIMAL = {EMPTY_SP, KOR["background"], KOR["heron_reflection"]}


def _names(r):
    """영상에 걸린 종 이름(AI 판정 · 개체수 표 · 확정 종)"""
    try:
        counts = canon_counts(json.loads(r["count_json"] or "{}"))
    except Exception:
        counts = {}
    ai = video_name(r["dominant"])
    names = ({ai} | set(counts)) - _NOT_ANIMAL
    if r["final_species"] and not is_empty(r["final_species"]):
        names.add(canon(r["final_species"]))
    return ai, counts, names


def sql_where(p: dict, alias="v"):
    """SQL 로 거를 수 있는 조건. p: from · to · camera · status · upload_id · run_id · q · media_kind · batch_id"""
    w, a = ["1=1"], []
    f, t = (p.get("from") or "").strip(), (p.get("to") or "").strip()
    if f:
        w.append(f"substr({alias}.shot_at,1,{len(f)}) >= ?"); a.append(f)
    if t:
        w.append(f"substr({alias}.shot_at,1,{len(t)}) <= ?"); a.append(t)
    cams = _ints(p.get("camera"))
    if cams:
        cond = f"{alias}.camera_id IN ({','.join('?' * len(cams))})"
        if 0 in cams:                             # 0 = 카메라 미지정
            cond = f"({cond} OR {alias}.camera_id IS NULL)"
        w.append(cond); a += cams
    st = (p.get("status") or "").strip()
    if st == "pending":
        w.append(f"({alias}.status IS NULL OR {alias}.status='pending')")
    elif st in ("hold", "confirmed"):
        w.append(f"{alias}.status=?"); a.append(st)
    elif st == "reviewed":
        w.append(f"{alias}.status IN ('hold','confirmed')")
    for key, col in (("upload_id", "upload_id"), ("run_id", "run_id")):
        ids = _ints(p.get(key))
        if ids:
            w.append(f"{alias}.{col} IN ({','.join('?' * len(ids))})"); a += ids
    if p.get("q"):
        w.append(f"{alias}.filename LIKE ?"); a.append(f"%{p['q']}%")
    if p.get("media_kind") in ("video", "photo"):
        w.append(f"COALESCE({alias}.media_kind,'video')=?"); a.append(p["media_kind"])
    if p.get("batch_id"):
        w.append(f"{alias}.id IN (SELECT video_id FROM observations WHERE batch_id=?)"); a.append(p["batch_id"])
    if p.get("ai_version"):                   # S5e: 16 AI 성장 기록 버전 행 → 07(비어 있으면 v1.0)
        w.append(f"COALESCE(NULLIF({alias}.ai_version,''),'v1.0')=?"); a.append(p["ai_version"])
    if p.get("ids"):
        ids = _ints(p.get("ids"))
        w.append(f"{alias}.id IN ({','.join('?' * len(ids))})" if ids else "0"); a += ids
    return " AND ".join(w), a


def _grade_rank(names, prot):
    ranks = [C.GRADE_RANK.get(prot[n], 9) for n in names if n in prot]
    return min(ranks) if ranks else 99


def video_rows(conn, p: dict, status_filter=True) -> list:
    """조건에 맞는 영상(가벼운 칸 + 판정 요약). 종 · 보호종 · 저신뢰 · 자동 처리 · 확정 방식은 파이썬에서 거른다"""
    q = dict(p)
    if not status_filter:
        q.pop("status", None)
    where, args = sql_where(q)
    ctx = rules.context(conn)
    prot = ctx["prot"]
    batch = {r["video_id"] for r in conn.execute(
        "SELECT DISTINCT video_id FROM observations WHERE retracted_at IS NULL AND source='batch'")}
    want_sp = {canon(x) for x in _strs(p.get("species"))}
    # 0926: 확정된 영상의 보호종 = 확정 기록(세부 종이면 그 등급 · 천연기념물) 기준
    from .ledger import is_prot_row
    obs_prot = {}
    for o in conn.execute("SELECT video_id, species, grade, natmon, sub_ktsn FROM observations WHERE retracted_at IS NULL"):
        obs_prot[o["video_id"]] = obs_prot.get(o["video_id"], False) or is_prot_row(dict(o), prot)
    out = []
    for r in conn.execute(f"SELECT {_LIGHT} FROM videos v WHERE {where}", args).fetchall():
        ai, counts, names = _names(r)
        d = {"r": r, "ai": ai, "counts": counts, "names": names,
             "protected": obs_prot[r["id"]] if (r["status"] == "confirmed" and r["id"] in obs_prot)
             else any(n in prot for n in names), "grade_rank": _grade_rank(names, prot),
             "empty": is_empty(ai) and not names,
             "how": ("auto" if r["id"] in batch else "human") if r["status"] == "confirmed" else None}
        d["low_conf"] = (not d["empty"]) and (r["confidence"] or 0) < C.AUTO_MIN_CONF
        d["auto_ok"] = rules.auto_eligible(r, ctx)
        if want_sp and not (names & want_sp or (EMPTY_SP in want_sp and d["empty"])):
            continue
        if p.get("protected") and not d["protected"]:
            continue
        if p.get("low_conf") and not (d["low_conf"] and r["status"] == "pending"):
            continue
        if p.get("auto") and not d["auto_ok"]:
            continue
        if p.get("how") in ("auto", "human") and d["how"] != p["how"]:
            continue
        out.append(d)
    return out


SORTS = {
    # 검수 필요 순(R-3): 보호종 · 여러 종 · AI 확신 낮은 순, 빈영상은 뒤
    "need": lambda d: (not d["protected"], len(d["names"]) < 2, d["empty"], d["r"]["confidence"] or 0,
                       d["r"]["shot_at"] or "9"),
    "shot": lambda d: (d["r"]["shot_at"] is None, d["r"]["shot_at"] or "", d["r"]["filename"]),   # W-2 오래된 촬영부터
    "conf": lambda d: (d["empty"], d["r"]["confidence"] or 0, d["r"]["shot_at"] or ""),          # K-15 확신 낮은 순
    "grade": lambda d: (d["grade_rank"], d["r"]["shot_at"] or ""),                                 # H-12 등급 높은 순
    "recent": lambda d: (d["r"]["reviewed_at"] or "", d["r"]["id"]),
    "name": lambda d: (d["r"]["filename"], d["r"]["id"]),
}


def _thumbs(conn, vids):
    out = {}
    if not vids:
        return out
    for i in range(0, len(vids), 500):
        ch = vids[i:i + 500]
        for t in conn.execute(f"SELECT * FROM video_thumbs WHERE video_id IN ({','.join('?' * len(ch))})"
                              " ORDER BY video_id, ai_conf IS NULL, ai_conf DESC", ch):
            try:
                boxes = json.loads(t["boxes"] or "[]")
            except Exception:
                boxes = []
            out.setdefault(t["video_id"], []).append({
                "species": t["species"], "url": f"/thumbs/{t['hash']}.webp" if t["hash"] else None,
                "lqip": t["lqip"], "boxes": boxes, "ai_count": t["ai_count"],
                "ai_conf": None if t["species"] == EMPTY_SP else t["ai_conf"]})
    return out


def brief(conn, ds, users=None, cams=None, with_obs=True) -> list:
    """목록 행(가상 스크롤 한 줄): 판정 요약 + 종별 썸네일"""
    users = users if users is not None else {r["id"]: r["display_name"] for r in
                                             conn.execute("SELECT id, display_name FROM users")}
    cams = cams if cams is not None else {r["id"]: r["folder_name"] for r in
                                          conn.execute("SELECT id, folder_name FROM site_master")}
    vids = [d["r"]["id"] for d in ds]
    th = _thumbs(conn, vids)
    obs, holds = {}, {}
    if vids and with_obs:
        for i in range(0, len(vids), 500):
            ch = vids[i:i + 500]
            q = ",".join("?" * len(ch))
            for o in conn.execute(f"SELECT video_id, species, count, source, verified_at, sub_ktsn, sub_name,"
                                  f" grade, natmon FROM observations"
                                  f" WHERE retracted_at IS NULL AND video_id IN ({q}) ORDER BY id", ch):
                obs.setdefault(o["video_id"], []).append(o)
            for h in conn.execute(f"SELECT * FROM hold_requests WHERE resolved_at IS NULL AND video_id IN ({q})", ch):
                holds[h["video_id"]] = h
    out = []
    for d in ds:
        r = d["r"]
        o = obs.get(r["id"]) or []
        h = holds.get(r["id"])
        out.append({
            "id": r["id"], "run_id": r["run_id"], "upload_id": r["upload_id"], "filename": r["filename"],
            "camera_id": r["camera_id"], "camera": cams.get(r["camera_id"]), "shot_at": r["shot_at"],
            "media_kind": r["media_kind"] or "video", "duration_sec": r["duration_sec"], "is_night": r["is_night"],
            "status": r["status"],
            "ai": {"species": d["ai"], "conf": None if d["empty"] else r["confidence"], "counts": d["counts"]},
            "final": [{"species": x["species"], "count": x["count"], "sub": x["sub_ktsn"], "sub_name": x["sub_name"],
                       "grade": x["grade"], "natmon": bool(x["natmon"])} for x in o] or
                     ([{"species": canon(r["final_species"]), "count": r["final_count"]}]
                      if r["final_species"] else []),
            "species": sorted(d["names"]) or [EMPTY_SP], "multi": len(d["names"]) > 1,
            "protected": d["protected"], "low_conf": d["low_conf"], "auto_ok": d["auto_ok"], "how": d["how"],
            "verified": all(x["source"] != "batch" or x["verified_at"] for x in o) if o else None,
            "reviewer": users.get(r["reviewed_by"]), "reviewed_at": r["reviewed_at"],
            "hold": {"id": h["id"], "reason": h["reason"], "reason_label": C.HOLD_REASONS.get(h["reason"]),
                     "memo": h["memo"], "requested_by": users.get(h["requested_by"]),
                     "requested_at": h["requested_at"]} if h else None,
            "thumbs": th.get(r["id"], []),
        })
    return out


def video_list(conn, p: dict, sort="need", limit=100, offset=0) -> dict:
    """GET /api/videos — 조건 목록 + 상태별 수(원형 차트 R-7) + 촬영 날짜 묶음(R-13)"""
    scope = video_rows(conn, p, status_filter=False)
    st = (p.get("status") or "").strip()
    if st == "pending":
        ds = [d for d in scope if d["r"]["status"] == "pending"]
    elif st in ("hold", "confirmed"):
        ds = [d for d in scope if d["r"]["status"] == st]
    elif st == "reviewed":
        ds = [d for d in scope if d["r"]["status"] != "pending"]
    else:
        ds = scope
    ds.sort(key=SORTS.get(sort, SORTS["need"]), reverse=(sort == "recent"))
    counts = {"total": len(scope), "pending": 0, "auto": 0, "hold": 0, "confirmed": 0,
              "confirmed_auto": 0, "confirmed_human": 0}
    dates = {}
    for d in scope:
        s = d["r"]["status"]
        counts[s] = counts.get(s, 0) + 1
        if s == "pending" and d["auto_ok"]:
            counts["auto"] += 1
        if s == "confirmed":
            counts["confirmed_" + d["how"]] += 1
        k = (d["r"]["shot_at"] or "")[:10] or None
        e = dates.setdefault(k, {"date": k, "n": 0, "pending": 0, "hold": 0, "confirmed": 0})
        e["n"] += 1; e[s] += 1
    page = ds[offset: offset + limit]
    return {"total": len(ds), "items": brief(conn, page), "counts": counts,
            "dates": sorted(dates.values(), key=lambda e: (e["date"] is None, e["date"] or ""))}


# ---------------------------------------------------------------- 수치 · 작업 표
def work_summary(conn, user=None) -> dict:
    """홈 · 작업 · 검수 공통 수치 — 총 미검수 = 자동 처리 가능 + 직접 검수(H-7 · W-9 · W-40 · R-4)"""
    c = rules.count(conn)
    ds = video_rows(conn, {"status": "pending"})
    hold = conn.execute("SELECT COUNT(*) c FROM videos WHERE status='hold'").fetchone()["c"]
    out = {"total": c["total"], "pending": c["pending"], "auto": c["auto"], "direct": c["pending"] - c["auto"],
           "hold": hold, "protected_pending": sum(1 for d in ds if d["protected"]),
           "lowconf_pending": sum(1 for d in ds if d["low_conf"]),
           "confirmed": conn.execute("SELECT COUNT(*) c FROM videos WHERE status='confirmed'").fetchone()["c"]}
    if user:
        u = conn.execute("SELECT last_video_id, last_review_ctx FROM users WHERE id=?", (user["id"],)).fetchone()
        ctx = None
        try:
            ctx = json.loads(u["last_review_ctx"]) if u and u["last_review_ctx"] else None
        except Exception:
            pass
        out["last"] = {"video_id": u["last_video_id"] if u else None, "ctx": ctx}
        if ctx and isinstance(ctx, dict) and ctx.get("params"):
            scope = video_rows(conn, ctx["params"], status_filter=False)
            out["last"]["total"] = len(scope)
            out["last"]["reviewed"] = sum(1 for d in scope if d["r"]["status"] != "pending")
    return out


def work_grid(conn, date_from=None, date_to=None, unit="month") -> dict:
    """작업 탭 진행도(W-10 · 11 · 12 · 16 · 18) — 카메라 × 월(또는 일).
    칸: n · 자동 처리(일괄 확정) · 작업자 검수 · 미검수(그중 자동 처리 가능) · 보류 · 사진 · 판독 중"""
    n = 10 if unit == "day" else 7
    ds = video_rows(conn, {"from": date_from, "to": date_to}, status_filter=False)
    names = {r["id"]: r["folder_name"] for r in conn.execute(
        "SELECT id, folder_name FROM site_master WHERE is_active=1 ORDER BY folder_name")}
    busy = set()
    for u in conn.execute("SELECT cameras_json FROM uploads WHERE status IN"
                          " ('transferring','organizing','queued','inferring')"):
        busy |= set(json.loads(u["cameras_json"] or "[]"))

    def cell():
        return {"n": 0, "auto": 0, "human": 0, "pending": 0, "auto_ok": 0, "hold": 0, "photos": 0}
    grid, keys = {}, set()
    for d in ds:
        r = d["r"]
        k = (r["shot_at"] or "")[:n] or None
        keys.add(k)
        for kk in (k, "total"):
            e = grid.setdefault(r["camera_id"], {}).setdefault(kk, cell())
            e["n"] += 1
            if r["status"] == "confirmed":
                e["auto" if d["how"] == "auto" else "human"] += 1
            elif r["status"] == "hold":
                e["hold"] += 1
            else:
                e["pending"] += 1
                e["auto_ok"] += 1 if d["auto_ok"] else 0
            if (r["media_kind"] or "video") == "photo":
                e["photos"] += 1
    cols = sorted(k for k in keys if k) + ([None] if None in keys else [])
    cams = list(names) + sorted(c for c in grid if c not in names and c is not None) + \
        ([None] if None in grid else [])
    rows = []
    for cid in cams:
        g = grid.get(cid, {})
        rows.append({"camera_id": cid, "camera": names.get(cid) or ("미지정" if cid is None else f"#{cid}"),
                     "inferring": cid in busy,
                     "cells": [{"key": k, **g.get(k, cell())} for k in cols], "total": g.get("total", cell())})
    tot = {}
    for k in cols + ["total"]:
        e = cell()
        for cid in cams:
            for f, v in grid.get(cid, {}).get(k, {}).items():
                e[f] += v
        tot[k or "없음"] = e
    return {"unit": unit, "cols": cols, "rows": rows, "totals": tot}


def upload_extra(conn, uid) -> dict:
    """최근 업로드 표(W-41) 한 줄에 붙일 값 — 카메라 표기 · 미검수 · 자동 처리 가능"""
    u = conn.execute("SELECT cameras_json FROM uploads WHERE id=?", (uid,)).fetchone()
    ids = json.loads(u["cameras_json"] or "[]") if u else []
    names = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}
    return {"camera_label": cam_label([names.get(i) for i in ids]), "review": rules.count(conn, "upload_id=?", (uid,))}


def upload_result(conn, uid) -> dict:
    """S5a · N-11(04-1) 판독 완료 알림의 요약 — 카메라 · 촬영 기간 · 편수(사진) · 빈영상/동물 영상 ·
    AI 판정 종별 영상 수(많은 순, 2종 영상은 종마다) · 자동 처리 가능 / 직접 검수"""
    u = conn.execute("SELECT id, status, cameras_json FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        return None
    prot = master.protected_map(conn)
    ds = video_rows(conn, {"upload_id": uid}, status_filter=False)
    per, empty, photos, smin, smax = {}, 0, 0, None, None
    for d in ds:
        r = d["r"]
        ai_names = ({d["ai"]} | set(d["counts"])) - _NOT_ANIMAL
        if not ai_names:
            empty += 1
        for n in ai_names:
            per[n] = per.get(n, 0) + 1
        if (r["media_kind"] or "video") == "photo":
            photos += 1
        if r["shot_at"]:
            smin = min(smin or r["shot_at"], r["shot_at"]); smax = max(smax or r["shot_at"], r["shot_at"])
    rc = rules.count(conn, "upload_id=?", (uid,))
    ex = upload_extra(conn, uid)
    return {"upload_id": uid, "status": u["status"], "camera_label": ex["camera_label"],
            "shot_from": smin, "shot_to": smax, "total": len(ds), "photos": photos,
            "empty": empty, "animal": len(ds) - empty,
            "species": [{"name": n, "n": c, "protected": n in prot}
                        for n, c in sorted(per.items(), key=lambda x: (-x[1], x[0]))],
            "pending": rc["pending"], "auto": rc["auto"], "direct": max(rc["pending"] - rc["auto"], 0)}
