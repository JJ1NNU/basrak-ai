"""S4: 조사기록(야장) 조회 · 수정 — observations 가 야장의 원본(결정 7).

조건은 조사기록 화면(11)과 모니터링(13)이 같은 모양을 쓴다(stats.py 도 obs_where 를 쓴다).
  months      '2026-08,2026-09' — 왼쪽 기간(월) 체크(J-1). 여러 달이면 합친다
  from / to   '2026-08' 또는 '2026-08-15' — 빠른 기간 · 직접 지정(J-6)
  camera      '1,2'  (site_master.id = 카메라)
  species     '고라니,삵' — 종 직접 선택
  group       all | mammal | bird | protected — 분류(M-34 · J-14)
  confirmed_by '3,4' · how auto|human(일괄 확정 · 작업자 검수) · daynight day|night
  include_empty 빈영상 행 포함(기본: 야장은 빼고, 모니터링은 넣는다)
  hour        '04' — 2시간 칸(04:00~05:59, 모니터링 시간대 칸 M-23)
  taxon       '오리과' · '포유류' … — 분류군(모니터링 분류군 칸, 종 목록의 상위 분류군 → 분야, 없으면 '기타')
취소된 행(retracted_at)은 늘 뺀다.
"""
from .species import EMPTY_SP
from .db import now
from . import master


def _ints(v):
    if v is None or v == "":
        return []
    if isinstance(v, (list, tuple)):
        return [int(x) for x in v if str(x).strip()]
    return [int(x) for x in str(v).split(",") if x.strip()]


def _strs(v):
    if v is None or v == "":
        return []
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    return [x.strip() for x in str(v).split(",") if x.strip()]


FIELD_SQL = ("COALESCE(NULLIF(o.field,''), (SELECT m.field FROM species_master m WHERE m.name_ko=o.species"
             " ORDER BY m.is_active DESC LIMIT 1))")


def prot_sql(conn, alias="o"):
    """0926: 보호종 조건 — 세부 종을 고른 기록은 그 스냅샷(등급 · 천연기념물)만, 아니면 스냅샷 또는 종 목록"""
    snap = (f"(({alias}.grade IS NOT NULL AND {alias}.grade NOT IN ('','해당없음')) OR COALESCE({alias}.natmon,0)=1)")
    prot = list(master.protected_map(conn))
    nosub = f"({alias}.sub_ktsn IS NULL OR {alias}.sub_ktsn='')"
    if prot:
        return (f"({snap} OR ({nosub} AND {alias}.species IN ({','.join('?' * len(prot))})))", prot)
    return snap, []


def is_prot_row(d, prot):
    """조사기록 한 행(dict)이 보호종인지 — prot_sql 과 같은 규칙"""
    if d.get("grade") not in (None, "", "해당없음") or d.get("natmon"):
        return True
    return not d.get("sub_ktsn") and d.get("species") in prot


def obs_where(conn, p: dict, alias="o", dates=True):
    """조건 → (where, args). p 는 위 설명의 키를 가진 dict(없는 키는 조건 없음)"""
    w, a = [f"{alias}.retracted_at IS NULL"], []
    if not p.get("include_empty"):
        w.append(f"{alias}.species != ?"); a.append(EMPTY_SP)
    if dates:
        months = _strs(p.get("months"))
        if months:                          # 'none' = 촬영 날짜가 없는 기록(왼쪽 목록 맨 아래 「날짜 없음」)
            real = [m for m in months if m != "none"]
            cond = [f"substr({alias}.shot_date,1,7) IN ({','.join('?' * len(real))})"] if real else []
            if "none" in months:
                cond.append(f"({alias}.shot_date IS NULL OR {alias}.shot_date='')")
            w.append("(" + " OR ".join(cond) + ")"); a += real
        f, t = (p.get("from") or "").strip(), (p.get("to") or "").strip()
        if f:
            w.append(f"substr({alias}.shot_date,1,{len(f)}) >= ?"); a.append(f)
        if t:
            w.append(f"substr({alias}.shot_date,1,{len(t)}) <= ?"); a.append(t)
    cams = _ints(p.get("camera"))
    if cams:
        w.append(f"{alias}.camera_id IN ({','.join('?' * len(cams))})"); a += cams
    keep_empty = bool(p.get("include_empty"))

    def _or_empty(cond, cargs):
        if keep_empty:
            w.append(f"({cond} OR {alias}.species=?)"); a.extend(cargs + [EMPTY_SP])
        else:
            w.append(cond); a.extend(cargs)
    sps = _strs(p.get("species"))
    if sps:
        from .species import canon
        sps = [canon(x) for x in sps]
        q = ','.join('?' * len(sps))                    # 0927: 모니터링 종 축이 세부 종 이름 → 세부 종으로도 찾는다
        _or_empty(f"({alias}.species IN ({q}) OR {alias}.sub_name IN ({q}))", sps + sps)
    g = (p.get("group") or "all").strip()
    if g in ("mammal", "bird"):
        _or_empty(f"{FIELD_SQL.replace('o.', alias + '.')}=?", ["포유류" if g == "mammal" else "조류"])
    elif g == "protected":
        cond, cargs = prot_sql(conn, alias)
        _or_empty(cond, cargs)
    who = _ints(p.get("confirmed_by"))
    if who:
        w.append(f"{alias}.confirmed_by IN ({','.join('?' * len(who))})"); a += who
    how = (p.get("how") or "").strip()
    if how == "auto":
        w.append(f"{alias}.source='batch'")
    elif how == "human":
        w.append(f"{alias}.source!='batch'")
    hr = str(p.get("hour") or "").strip()
    if hr:
        if not hr.isdigit() or int(hr) % 2 or not 0 <= int(hr) <= 22:
            raise ValueError("hour 는 00 · 02 … 22")
        h0 = int(hr)
        w.append(f"substr({alias}.shot_time,1,2) IN (?,?)"); a += [f"{h0:02d}", f"{h0 + 1:02d}"]
    tx = (p.get("taxon") or "").strip()
    if tx:
        if tx == EMPTY_SP:
            w.append(f"{alias}.species=?"); a.append(EMPTY_SP)
        else:
            tsql = (f"COALESCE(NULLIF((SELECT m.taxon_group FROM species_master m WHERE m.name_ko={alias}.species"
                    f" AND m.is_active=1 LIMIT 1),''), NULLIF({alias}.field,''), (SELECT m.field FROM species_master m"
                    f" WHERE m.name_ko={alias}.species AND m.is_active=1 LIMIT 1))")
            if tx == "기타":
                w.append(f"({tsql} IS NULL AND {alias}.species!=?)"); a.append(EMPTY_SP)
            else:
                w.append(f"{tsql}=?"); a.append(tx)
    dn = (p.get("daynight") or "").strip()
    if dn in ("day", "night"):
        w.append(f"{alias}.is_night=?"); a.append(1 if dn == "night" else 0)
    # 0928(사용자 #14): 야장 표에서 체크한 행만 — ids(이 행들만) · exclude(이 행들 빼고)
    # 행이 많아도 SQLite 변수 수 제한에 걸리지 않게 숫자를 그대로 쓴다(_ints 가 정수만 남김)
    if p.get("ids") is not None:
        ids = _ints(p.get("ids"))
        w.append(f"{alias}.id IN ({','.join(str(int(x)) for x in ids)})" if ids else "0")   # 없으면 하나도 체크하지 않음
    ex = _ints(p.get("exclude"))
    if ex:
        w.append(f"{alias}.id NOT IN ({','.join(str(int(x)) for x in ex)})")
    return " AND ".join(w), a


SORTS = {
    "shot": "o.shot_at IS NULL, o.shot_at, o.filename, o.id",
    "site": "o.site_folder, o.shot_at, o.id",
    "species": "o.species, o.shot_at, o.id",
    "confirmed": "o.confirmed_at DESC, o.id DESC",
}


def cam_label(names) -> str:
    """['평두메1','평두메2','평두메3'] → '평두메1~3' (번호가 이어지는 같은 앞말만 줄인다)"""
    import re
    names = sorted({n for n in names if n}, key=lambda n: (re.sub(r"\d+$", "", n),
                                                           int((re.search(r"(\d+)$", n) or [0, 0])[1] or 0)))
    groups, out = {}, []
    for n in names:
        m = re.match(r"^(.*?)(\d+)$", n)
        if m:
            groups.setdefault(m.group(1), []).append(int(m.group(2)))
        else:
            out.append(n)
    for pre, nums in groups.items():
        nums = sorted(set(nums))
        runs, s = [], nums[0]
        for i in range(1, len(nums) + 1):
            if i == len(nums) or nums[i] != nums[i - 1] + 1:
                e = nums[i - 1]
                runs.append(f"{s}" if s == e else (f"{s},{e}" if e == s + 1 else f"{s}~{e}"))
                if i < len(nums):
                    s = nums[i]
        out.append(pre + ",".join(runs) if len(runs) == 1 else ", ".join(pre + r for r in runs))
    return ", ".join(out)


def _row(o, users, prot, thumbs):
    d = dict(o)
    grade = d.get("grade") or ("" if d.get("free_name") else None)
    return {
        "id": d["id"], "video_id": d["video_id"], "filename": d["filename"],
        "shot_at": d["shot_at"], "shot_date": (d["shot_date"] or "").replace("-", ""),
        "shot_time": d["shot_time"], "shot_src": d["shot_src"],
        "camera_id": d["camera_id"], "site": d["site_folder"], "site_code": d["site_code"],
        "site_type": d["site_type"], "pos_x": d["pos_x"], "pos_y": d["pos_y"],
        "species": d["species"], "sci_name": d["sci_name"], "field": d["field"],
        "sub_ktsn": d.get("sub_ktsn"), "sub_name": d.get("sub_name"),
        "name": d.get("sub_name") or d["species"], "natmon": bool(d.get("natmon")),
        "grade": grade or "해당없음", "protected": is_prot_row(d, prot), "free_name": bool(d["free_name"]),
        "count": d["count"], "is_night": d["is_night"],
        "confirmed_by": users.get(d["confirmed_by"]), "confirmed_by_id": d["confirmed_by"],
        "confirmed_at": d["confirmed_at"], "source": d["source"],
        "how": "auto" if d["source"] == "batch" else "human",
        "verified": bool(d["verified_at"]) or d["source"] != "batch",
        "note": d["note"], "has_video": d["video_id"] is not None and d.get("_vid") is not None,
        "thumb": thumbs.get((d["video_id"], d["species"])),
    }


def query(conn, p: dict, sort="shot", limit=100, offset=0) -> dict:
    """GET /api/observations — 야장 표 · 선택 요약 · 기간(월) 목록"""
    where, args = obs_where(conn, p)
    users = {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}
    prot = master.protected_map(conn)
    total = conn.execute(f"SELECT COUNT(*) c FROM observations o WHERE {where}", args).fetchone()["c"]
    rows = conn.execute(
        f"SELECT o.*, v.id _vid FROM observations o LEFT JOIN videos v ON v.id=o.video_id WHERE {where}"
        f" ORDER BY {SORTS.get(sort, SORTS['shot'])} LIMIT ? OFFSET ?",
        (*args, int(limit), int(offset))).fetchall()
    vids = sorted({r["video_id"] for r in rows if r["video_id"]})
    thumbs = {}
    if vids:
        q = ",".join("?" * len(vids))
        for t in conn.execute(f"SELECT video_id, species, hash FROM video_thumbs WHERE video_id IN ({q})", vids):
            thumbs[(t["video_id"], t["species"])] = f"/thumbs/{t['hash']}.webp" if t["hash"] else None
    items = []
    for i, r in enumerate(rows):
        d = _row(r, users, prot, thumbs)
        d["no"] = offset + i + 1
        items.append(d)
    s = conn.execute(
        f"SELECT COUNT(*) n, COUNT(DISTINCT CASE WHEN o.species!=? THEN o.species END) sp,"
        f" COALESCE(SUM(o.count),0) cnt, COUNT(DISTINCT o.camera_id) cams, MIN(o.shot_date) d0,"
        f" MAX(o.shot_date) d1 FROM observations o WHERE {where}", (EMPTY_SP, *args)).fetchone()
    pw, pa = obs_where(conn, {**p, "group": "protected"})
    np_ = conn.execute(f"SELECT COUNT(*) c FROM observations o WHERE {pw} AND o.species!=?",
                       (*pa, EMPTY_SP)).fetchone()["c"]
    return {"total": total, "items": items,
            "summary": {"rows": s["n"], "species_n": s["sp"], "count_sum": s["cnt"], "cameras_n": s["cams"],
                        "protected_rows": np_, "date_min": s["d0"], "date_max": s["d1"]},
            "months": months(conn, p)}


def months(conn, p: dict) -> list:
    """왼쪽 기간(월) 목록 — 날짜 조건만 빼고 같은 조건. 최근 달부터"""
    where, args = obs_where(conn, p, dates=False)
    names = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}
    out = {}
    for r in conn.execute(f"SELECT substr(o.shot_date,1,7) m, o.camera_id, COUNT(*) c FROM observations o"
                          f" WHERE {where} GROUP BY m, o.camera_id", args):
        e = out.setdefault(r["m"] or None, {"month": r["m"] or None, "n": 0, "cameras": []})
        e["n"] += r["c"]
        if r["camera_id"]:
            e["cameras"].append(names.get(r["camera_id"]))
    res = []
    for m in sorted([k for k in out if k], reverse=True) + [k for k in out if not k]:   # 날짜 없음은 맨 아래
        e = out[m]
        if not m:
            e["month"] = "none"
        e["camera_label"] = cam_label(e.pop("cameras"))
        res.append(e)
    return res


class LedgerError(ValueError):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def set_site(conn, actor, camera_id, video_ids) -> dict:
    """0927b(사용자 17:54 #28): 조사기록의 대상지(조사지점)를 바꾼다 — 대상지는 영상 단위라 그 영상의 조사기록 행 모두 ·
    영상의 카메라도 함께. 조사지점 삭제(#29) 전에 남은 기록을 다른 지점으로 옮길 때도 쓴다.
    영상마다 change_log(entity=video, field=site) 한 줄 · 한 번의 요청 = 되돌리기 묶음 하나(grp)."""
    from . import records, reviewing
    site = conn.execute("SELECT * FROM site_master WHERE id=?", (camera_id,)).fetchone()
    if not site or not site["is_active"]:
        raise LedgerError("사용 중인 조사지점이 아닙니다")
    vids = sorted({int(x) for x in video_ids or ()})
    if not vids:
        raise LedgerError("바꿀 기록이 없습니다")
    names = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}
    grp, t = records.new_grp(), now()
    n_v = n_o = 0
    last = None
    for vid in vids:
        v = conn.execute("SELECT id, camera_id, site_folder FROM videos WHERE id=?", (vid,)).fetchone()
        if not v:
            continue
        before = reviewing.snapshot(conn, vid)
        if before.get("video") is not None:
            before["video"].update(camera_id=v["camera_id"], site_folder=v["site_folder"])
        before["site"] = names.get(v["camera_id"]) or v["site_folder"]
        conn.execute("UPDATE videos SET camera_id=?, site_folder=? WHERE id=?", (site["id"], site["folder_name"], vid))
        cur = conn.execute(
            "UPDATE observations SET camera_id=?, site_folder=?, site_code=?, site_type=?, pos_x=?, pos_y=?,"
            " updated_at=?, synced_at=NULL WHERE video_id=? AND retracted_at IS NULL",
            (site["id"], site["folder_name"], site["site_code"], site["site_type"], site["pos_x"], site["pos_y"], t, vid))
        after = reviewing.snapshot(conn, vid)
        if after.get("video") is not None:
            after["video"].update(camera_id=site["id"], site_folder=site["folder_name"])
        after["site"] = site["folder_name"]
        last = records.change(conn, "video", vid, vid, "site", before, after, actor, grp=grp)
        n_v += 1
        n_o += cur.rowcount
    conn.commit()
    return {"ok": True, "videos": n_v, "rows": n_o, "site": site["folder_name"], "grp": grp, "undo_id": last}


def delete_rows(conn, actor, oids) -> dict:
    """0928(사용자 #14): 조사기록 선택 삭제 — 야장에서 체크한 행을 지운다(야장 · 엑셀 · 통계에서 빠짐).
    행은 「취소」로 남겨 되돌릴 수 있다(영상마다 change_log video/delete 한 줄 · 한 번 = 되돌리기 묶음 하나).
    영상의 검수 상태 · 박스는 그대로(다시 검수하려면 [재검수하기])."""
    from . import records, reviewing
    oids = sorted({int(x) for x in oids or ()})
    if not oids:
        raise LedgerError("지울 기록을 고르세요")
    rows = []
    for k in range(0, len(oids), 500):
        c = oids[k:k + 500]
        rows += conn.execute(f"SELECT id, video_id FROM observations WHERE retracted_at IS NULL AND id IN ({','.join('?' * len(c))})",
                             c).fetchall()
    if not rows:
        raise LedgerError("지울 기록이 없습니다(이미 지웠거나 취소된 기록)", 409)
    by_v = {}
    for r in rows:
        by_v.setdefault(r["video_id"], []).append(r["id"])
    grp, t = records.new_grp(), now()
    last, n = None, 0
    for vid, ids in by_v.items():
        before = reviewing.snapshot(conn, vid) if vid else None
        q = ",".join("?" * len(ids))
        n += conn.execute(f"UPDATE observations SET retracted_by=?, retracted_at=?, synced_at=NULL, updated_at=?"
                          f" WHERE id IN ({q}) AND retracted_at IS NULL", (actor, t, t, *ids)).rowcount
        if vid:
            after = reviewing.snapshot(conn, vid)
            before["deleted"] = after["deleted"] = len(ids)
            last = records.change(conn, "video", vid, vid, "delete", before, after, actor, grp=grp)
    conn.commit()
    return {"ok": True, "rows": n, "videos": len(by_v), "grp": grp, "undo_id": last}


def edit(conn, oid, actor, species=None, count=None, note=None, sub=None, grp=None) -> dict:
    """야장 표 · 상세 창에서 한 행 수정(J-3 · J-4 · F-7). 영상 단위 판정도 함께 맞춘다 —
    같은 영상의 살아 있는 행으로 종 목록을 다시 만들어 검수 저장 경로(reviewing)를 탄다.
    학명 · 등급은 종 목록에서 다시 채워진다."""
    from . import reviewing
    from .species import canon
    o = conn.execute("SELECT * FROM observations WHERE id=?", (oid,)).fetchone()
    if not o:
        raise LedgerError("기록이 없습니다", 404)
    if o["retracted_at"]:
        raise LedgerError("취소된 기록입니다", 409)
    v = conn.execute("SELECT * FROM videos WHERE id=?", (o["video_id"],)).fetchone() if o["video_id"] else None
    if not v:
        raise LedgerError("영상이 지워진 기록은 고칠 수 없습니다", 409)
    rows = conn.execute("SELECT id, species, count, sub_ktsn FROM observations WHERE video_id=? AND retracted_at IS NULL"
                        " ORDER BY id", (v["id"],)).fetchall()
    new_sp = canon(species) if species else o["species"]
    old_sub = o["sub_ktsn"] or ""
    new_sub = "" if new_sp != o["species"] else (old_sub if sub is None else (sub or "").strip())
    # 0927: 한 줄 = 영상 × 종 × 세부 종 — 같은 (종, 세부 종) 줄이 이미 있으면 거절
    if (new_sp, new_sub) != (o["species"], old_sub) and \
            any(r["id"] != oid and (r["species"], r["sub_ktsn"] or "") == (new_sp, new_sub) for r in rows):
        nm = new_sp if not new_sub else (conn.execute("SELECT name_ko FROM ksl_species WHERE ktsn=?", (new_sub,)).fetchone() or {"name_ko": new_sub})["name_ko"]
        raise LedgerError(f"이 영상에 이미 「{nm}」 기록이 있습니다", 409)
    items = []
    for r in rows:
        if r["id"] == oid:
            items.append({"species": new_sp, "count": o["count"] if count is None else int(count), "sub": new_sub})
        else:
            items.append({"species": r["species"], "count": r["count"], "sub": r["sub_ktsn"] or ""})
    res = reviewing.apply_review(conn, v, actor, status="confirmed", items=items, note=note, source="manual", grp=grp)
    if new_sp == o["species"] and new_sub != old_sub:   # 그 줄에 든 박스(같은 종 · 옛 세부 종)도 새 세부 종으로
        from . import boxes
        boxes.set_sub_where(conn, v["id"], new_sp, old_sub, new_sub)
    conn.commit()
    new = conn.execute("SELECT id FROM observations WHERE video_id=? AND species=? AND COALESCE(sub_ktsn,'')=?"
                       " AND retracted_at IS NULL", (v["id"], new_sp, new_sub)).fetchone()
    return {"ok": True, "id": new["id"] if new else None, "video_id": v["id"],
            "undo_id": res.get("undo_id"), "observation_ids": res.get("observation_ids")}
