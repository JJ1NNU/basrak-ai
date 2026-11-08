"""S4: 조사기록 · 통계 API(0926: 앱 저장소 영상 내려받기 삭제).

로그인 필요 · 작업자 가능(기본 통계 템플릿 수정만 승인자). 응답에 서버 경로를 내보내지 않는다 —
엑셀은 내려받기(스트림)로만 준다.
"""
from typing import List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from .auth import current_user
from .db import connect, log
from . import ledger, report

router = APIRouter()


def obs_params(months=None, date_from=None, date_to=None, camera=None, species=None, group=None,
               confirmed_by=None, how=None, daynight=None, include_empty=False, hour=None, taxon=None,
               ids=None, exclude=None) -> dict:
    return {"months": months, "from": date_from, "to": date_to, "camera": camera, "species": species,
            "group": group, "confirmed_by": confirmed_by, "how": how, "daynight": daynight,
            "include_empty": include_empty, "hour": hour, "taxon": taxon, "ids": ids, "exclude": exclude}


def _params(months: Optional[str] = None, date_from: Optional[str] = None, date_to: Optional[str] = None,
            camera: Optional[str] = None, species: Optional[str] = None, group: Optional[str] = None,
            confirmed_by: Optional[str] = None, how: Optional[str] = None, daynight: Optional[str] = None,
            include_empty: bool = False, hour: Optional[str] = None, taxon: Optional[str] = None,
            ids: Optional[str] = None, exclude: Optional[str] = None):
    """쿼리 문자열 조건(from · to 는 파이썬 예약어라 date_from · date_to, 별칭 from · to 도 받는다).
    S5d: hour(2시간 칸) · taxon(분류군) — 모니터링 칸에서 좁힐 때. 0928 #14: ids · exclude = 체크한 행만(쉼표로)"""
    return obs_params(months, date_from, date_to, camera, species, group, confirmed_by, how, daynight,
                      include_empty, hour, taxon, ids, exclude)


class Sel(BaseModel):
    """0928(사용자 #14 · #25): 야장 표에서 체크한 행 — ids(이 행들만) 또는 exclude(조건의 모든 행 중 이 행들 빼고).
    둘 다 없으면 조건의 모든 행. 쿼리 문자열 조건과 함께 쓴다(행이 많아도 주소가 길어지지 않게 본문으로)"""
    ids: Optional[List[int]] = None
    exclude: Optional[List[int]] = None


def _with_sel(p, sel):
    if sel is not None:
        if sel.ids is not None:
            p = {**p, "ids": sel.ids}
        if sel.exclude:
            p = {**p, "exclude": sel.exclude}
    return p


def _dl(data: bytes, name: str, media: str):
    return Response(data, media_type=media, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
        "Cache-Control": "no-store"})


def _period_name(p):
    ms = ledger._strs(p.get("months"))
    if ms:
        ms = sorted(ms)
        return ms[0] if len(ms) == 1 else f"{ms[0]}~{ms[-1][5:] if ms[0][:4] == ms[-1][:4] else ms[-1]}"
    f, t = p.get("from"), p.get("to")
    if f or t:
        return f"{f or ''}~{t or ''}"
    return "전체"


def _alias(request_params, p):
    # ?from=2026-08&to=2026-09 도 받는다
    if request_params.get("from") and not p.get("from"):
        p["from"] = request_params.get("from")
    if request_params.get("to") and not p.get("to"):
        p["to"] = request_params.get("to")
    return p


# ---------------------------------------------------------------- 조사기록

@router.get("/api/observations")
def list_observations(request: Request, p: dict = Depends(_params), sort: str = "shot",
                      limit: int = 100, offset: int = 0, user=Depends(current_user)):
    """조사기록(11) — 야장 표 · 선택 요약 타일 · 기간(월) 목록(J-1 · 5~9 · 14 · 16 · 18 · 19, H-4, M-20)"""
    p = _alias(request.query_params, p)
    try:
        return ledger.query(connect(), p, sort, min(max(limit, 1), 1000), max(offset, 0))
    except ValueError as e:
        raise HTTPException(400, str(e))


class ObsPatch(BaseModel):
    species: Optional[str] = None
    count: Optional[int] = None
    note: Optional[str] = None
    sub: Optional[str] = None          # 0926: 세부 종 KTSN('' = 지움)
    camera_id: Optional[int] = None    # 0927b #28: 대상지(조사지점) — 그 영상의 조사기록 행 모두


@router.patch("/api/observations/{oid}")
def patch_observation(oid: int, body: ObsPatch, user=Depends(current_user)):
    """야장 표 · 상세 창에서 종 · 개체수 수정(J-3 · J-4 · F-7) — 영상 판정 · 변경 이력도 함께.
    0927b: camera_id 만 주면 대상지 바꾸기(영상 단위 — 그 영상의 행 모두)"""
    if body.count is not None and body.count < 0:
        raise HTTPException(400, "개체수가 올바르지 않습니다")
    conn = connect()
    try:
        if body.camera_id is not None:
            if any(x is not None for x in (body.species, body.count, body.note, body.sub)):
                raise HTTPException(400, "대상지는 따로 바꾸세요")
            o = conn.execute("SELECT video_id, retracted_at FROM observations WHERE id=?", (oid,)).fetchone()
            if not o:
                raise HTTPException(404, "기록이 없습니다")
            if o["retracted_at"] or not o["video_id"]:
                raise HTTPException(409, "취소된 기록 · 영상이 지워진 기록은 고칠 수 없습니다")
            return ledger.set_site(conn, user["id"], body.camera_id, [o["video_id"]])
        return ledger.edit(conn, oid, user["id"], body.species, body.count, body.note, body.sub)
    except ledger.LedgerError as e:
        raise HTTPException(e.status, str(e))


class SiteBody(Sel):
    camera_id: int                     # 바꿀 조사지점


@router.post("/api/observations/site")
def move_site(request: Request, body: SiteBody, p: dict = Depends(_params), user=Depends(current_user)):
    """0927b(사용자 17:54 #28 · #29): 지금 조건(쿼리 문자열 — GET /api/observations 와 같은 조건)의 조사기록 대상지를 모두
    한 조사지점으로. 영상 단위(그 영상의 행 모두). 되돌리기 = 응답 undo_id(묶음 하나)"""
    p = _with_sel(_alias(request.query_params, p), body)          # 0928 #25: 체크한 행만
    conn = connect()
    try:
        where, args = ledger.obs_where(conn, {**p, "include_empty": True})
    except ValueError as e:
        raise HTTPException(400, str(e))
    vids = [r["video_id"] for r in conn.execute(
        f"SELECT DISTINCT o.video_id FROM observations o JOIN videos v ON v.id=o.video_id WHERE {where}", args)]
    try:
        r = ledger.set_site(conn, user["id"], body.camera_id, vids)
    except ledger.LedgerError as e:
        raise HTTPException(e.status, str(e))
    log(conn, user["id"], "obs_site", "observation", None, f"대상지 → {r['site']} ({r['videos']}편 · {r['rows']}행)")
    return r


def _rows_where(conn, p):
    """야장 표와 같은 조건(빈영상 행은 표에 없으므로 빼고) + 체크한 행 → 조사기록 행 번호"""
    where, args = ledger.obs_where(conn, p)
    return [r["id"] for r in conn.execute(f"SELECT o.id FROM observations o WHERE {where}", args)]


@router.post("/api/observations/delete")
def delete_observations(request: Request, body: Sel, p: dict = Depends(_params), user=Depends(current_user)):
    """0928(사용자 #14): 조사기록 선택 삭제 — 지금 조건 + 체크한 행(본문 ids · exclude). 되돌리기 = 응답 undo_id(묶음 하나)"""
    p = _with_sel(_alias(request.query_params, p), body)
    if body.ids is None and body.exclude is None:        # 화면은 늘 둘 중 하나를 보낸다(빈 본문으로 조건 전부를 지우지 않게)
        raise HTTPException(400, "지울 행을 고르세요")
    conn = connect()
    try:
        oids = _rows_where(conn, p)
        r = ledger.delete_rows(conn, user["id"], oids)
    except ValueError as e:
        raise HTTPException(getattr(e, "status", 400), str(e))
    log(conn, user["id"], "obs_delete", "observation", None, f"조사기록 {r['rows']}행 삭제(영상 {r['videos']}편)")
    return r


class BulkBody(Sel):
    species: Optional[str] = None
    count: Optional[int] = None
    sub: Optional[str] = None
    only_species: Optional[str] = None  # 세부 종은 그 상위 분류군 행에만(다른 종 행은 건너뜀)


@router.post("/api/observations/bulk")
def bulk_edit(request: Request, body: BulkBody, p: dict = Depends(_params), user=Depends(current_user)):
    """0928(사용자 #25): 체크한 행의 종명 · 개체수 · 세부 종을 한꺼번에 — 행마다 표 안 수정(PATCH /api/observations/{id})과 같은 길,
    되돌리기 묶음 하나. 같은 영상에 이미 그 종 행이 있는 등 바꿀 수 없는 행은 건너뛰고 수를 알려 준다"""
    if body.species is None and body.count is None and body.sub is None:
        raise HTTPException(400, "바꿀 값이 없습니다")
    if body.count is not None and body.count < 0:
        raise HTTPException(400, "개체수가 올바르지 않습니다")
    p = _with_sel(_alias(request.query_params, p), body)
    conn = connect()
    oids = _rows_where(conn, p)
    if not oids:
        raise HTTPException(400, "바꿀 행이 없습니다")
    from . import records
    grp = records.new_grp()
    done, skipped, last = 0, [], None
    if body.only_species:
        keep = {r["id"] for r in conn.execute("SELECT id FROM observations WHERE species=? AND retracted_at IS NULL",
                                              (body.only_species,))}
        skipped += [{"id": o, "why": f"{body.only_species} 행이 아님"} for o in oids if o not in keep]
        oids = [o for o in oids if o in keep]
    for oid in oids:
        try:
            r = ledger.edit(conn, oid, user["id"], body.species, body.count, None, body.sub, grp=grp)
            done += 1
            last = r.get("undo_id") or last
        except ledger.LedgerError as e:
            skipped.append({"id": oid, "why": str(e)})
    log(conn, user["id"], "obs_bulk", "observation", None, f"조사기록 {done}행 일괄 수정(건너뜀 {len(skipped)})")
    return {"ok": True, "rows": done, "skipped": len(skipped), "why": skipped[:5], "grp": grp, "undo_id": last}


@router.get("/api/observations/export.xlsx")
def export_observations(request: Request, p: dict = Depends(_params), user=Depends(current_user)):
    """[엑셀 내보내기](J-24) — 기관 양식 16칸, 여러 종 영상은 종마다 한 행. 내려받기로만 준다."""
    return _export(request, p, user, None)


@router.post("/api/observations/export.xlsx")
def export_observations_sel(request: Request, body: Sel, p: dict = Depends(_params), user=Depends(current_user)):
    """0928(사용자 #14): 체크한 행만 엑셀로(본문 ids · exclude)"""
    return _export(request, p, user, body)


def _export(request, p, user, sel):
    p = _with_sel(_alias(request.query_params, p), sel)
    conn = connect()
    p = {**p, "include_empty": False}
    try:
        where, args = ledger.obs_where(conn, p)
    except ValueError as e:
        raise HTTPException(400, str(e))
    data = report.obs_rows(conn, where, args)
    body, ext = report.to_bytes(data)
    name = f"야장_{_period_name(p)}{ext}"
    log(conn, user["id"], "report", "observations", None, f"{name} ({data['count']}건)")
    return _dl(body, name, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
               if ext == ".xlsx" else "text/csv")


@router.get("/api/observations/preview")
def preview_observations(request: Request, p: dict = Depends(_params), user=Depends(current_user)):
    """S5d [미리보기](J-23) — 엑셀 내보내기와 같은 16칸 · 같은 순서, 앞 200행 + 전체 건수 · 주의(학명 · 조사지점 미등록 등)"""
    return _preview(request, p, None)


@router.post("/api/observations/preview")
def preview_observations_sel(request: Request, body: Sel, p: dict = Depends(_params), user=Depends(current_user)):
    """0928(사용자 #14): 체크한 행만 미리보기"""
    return _preview(request, p, body)


def _preview(request, p, sel):
    p = _with_sel(_alias(request.query_params, p), sel)
    conn = connect()
    try:
        where, args = ledger.obs_where(conn, {**p, "include_empty": False})
    except ValueError as e:
        raise HTTPException(400, str(e))
    data = report.obs_rows(conn, where, args)
    rows = [{h: r.get(h, "") for h in report.HEADERS} for r in data["rows"][:200]]
    return {"headers": report.HEADERS, "rows": rows, "count": data["count"], "warnings": data["warnings"],
            "name": f"야장_{_period_name(p)}.xlsx"}


# ---------------------------------------------------------------- 모니터링 통계
@router.get("/api/stats/series")
def stats_series(request: Request, user=Depends(current_user)):
    """모니터링(13~15) — 도표 · 집계표 · 시간대별 표 · 타일을 한 응답으로. 조사기록(확정분)만 센다.
    조건: row col value range from to site(camera) species group daynight include_empty (app/stats.py)"""
    from . import stats
    q = dict(request.query_params)
    try:
        return stats.series(connect(), q)
    except (stats.StatsError, ValueError) as e:
        raise HTTPException(400, str(e))


@router.get("/api/stats/export.xlsx")
def stats_export(request: Request, user=Depends(current_user)):
    """S5d [집계표 내보내기](M-21 · M-65) — /api/stats/series 와 같은 조건 → 조건 줄 · 집계표 · 시간대별 표 한 시트"""
    from . import stats
    q = dict(request.query_params)
    conn = connect()
    try:
        s = stats.series(conn, q)
    except (stats.StatsError, ValueError) as e:
        raise HTTPException(400, str(e))
    P = s["params"]
    names = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}
    per = f"{(P.get('from') or '')[:10]} ~ {(P.get('to') or '')[:10]}" if P.get("from") or P.get("to") else "전체 기간"
    cams = ", ".join(names.get(c, str(c)) for c in (P.get("site") or [])) or "카메라 전체"
    who = P.get("species") or {"mammal": "포유류", "bird": "조류", "protected": "법정보호종", "all": "전체"}.get(
        P.get("group") or "mammal", P.get("group"))
    dn = {"day": "주간", "night": "야간"}.get(P.get("daynight"), "주야 전체")
    cond = f"조건: {per} · {cams} · {who} · {dn}"
    body, ext = report.pivot_bytes(s, cond)
    name = f"집계표_{report.DIM_NAMES.get(P.get('row'), '')}x{report.DIM_NAMES.get(P.get('col'), '')}_{per.replace(' ', '')}{ext}"
    log(conn, user["id"], "report", "stats", None, name)
    return _dl(body, name, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
               if ext == ".xlsx" else "text/csv")


def _preset_out(r, user):
    import json as _json
    return {"id": r["id"], "name": r["name"], "params": _json.loads(r["params"] or "{}"),
            "shared": r["user_id"] is None, "mine": r["user_id"] == user["id"],
            "is_default": bool(r["is_default"]), "sort_order": r["sort_order"], "updated_at": r["updated_at"]}


@router.get("/api/stats/presets")
def list_presets(user=Depends(current_user)):
    """[자주 보는 통계](M-13 · M-63) — 공용 기본 템플릿 + 내가 저장한 것"""
    conn = connect()
    return [_preset_out(r, user) for r in conn.execute(
        "SELECT * FROM stat_presets WHERE user_id IS NULL OR user_id=?"
        " ORDER BY user_id IS NOT NULL, sort_order, id", (user["id"],))]


class PresetBody(BaseModel):
    name: Optional[str] = None
    params: Optional[dict] = None
    shared: bool = False               # 공용 기본 템플릿으로(승인자만)
    sort_order: Optional[int] = None


def _can_shared(user):
    from .auth import ROLE_LEVEL
    return ROLE_LEVEL.get(user["role"], 0) >= ROLE_LEVEL["approver"]


@router.post("/api/stats/presets")
def add_preset(body: PresetBody, user=Depends(current_user)):
    """[＋ 현재 조건 저장](M-11 · M-64) — 내 것으로. shared=true 는 공용 기본 템플릿(승인자)"""
    from . import stats
    from .db import now
    if not (body.name or "").strip():
        raise HTTPException(400, "이름을 입력하세요")
    if body.shared and not _can_shared(user):
        raise HTTPException(403, "공용 템플릿은 승인 권한이 있는 계정만 만들 수 있습니다")
    try:
        params = stats.clean_params(body.params or {})
    except stats.StatsError as e:
        raise HTTPException(400, str(e))
    import json as _json
    conn = connect()
    cur = conn.execute("INSERT INTO stat_presets(user_id, name, params, is_default, sort_order, created_at,"
                       " updated_at) VALUES(?,?,?,0,?,?,?)",
                       (None if body.shared else user["id"], body.name.strip(),
                        _json.dumps(params, ensure_ascii=False), body.sort_order or 100, now(), now()))
    conn.commit()
    if body.shared:
        log(conn, user["id"], "preset_add", "stat_preset", cur.lastrowid, body.name)
    from . import rowundo as RU                 # 0928(03:07): 되돌리기
    k = {"id": cur.lastrowid}
    uid_ = RU.done(conn, user["id"], "preset", f"통계 조건 저장: {body.name.strip()}", [RU.ins("stat_presets", k, RU.row(conn, "stat_presets", k))])
    return {**_preset_out(conn.execute("SELECT * FROM stat_presets WHERE id=?", (cur.lastrowid,)).fetchone(), user), **(uid_ or {})}


def _own_preset(conn, pid, user):
    r = conn.execute("SELECT * FROM stat_presets WHERE id=?", (pid,)).fetchone()
    if not r or (r["user_id"] is not None and r["user_id"] != user["id"]):
        raise HTTPException(404, "저장된 조건이 없습니다")
    if r["user_id"] is None and not _can_shared(user):
        raise HTTPException(403, "기본 템플릿은 승인 권한이 있는 계정만 바꿀 수 있습니다")
    return r


@router.patch("/api/stats/presets/{pid}")
def edit_preset(pid: int, body: PresetBody, user=Depends(current_user)):
    from . import stats
    from .db import now
    import json as _json
    conn = connect()
    r = _own_preset(conn, pid, user)
    sets, vals = [], []
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(400, "이름을 입력하세요")
        sets.append("name=?"); vals.append(body.name.strip())
    if body.params is not None:
        try:
            sets.append("params=?"); vals.append(_json.dumps(stats.clean_params(body.params), ensure_ascii=False))
        except stats.StatsError as e:
            raise HTTPException(400, str(e))
    if body.sort_order is not None:
        sets.append("sort_order=?"); vals.append(body.sort_order)
    uid_ = None
    if sets:
        conn.execute(f"UPDATE stat_presets SET {','.join(sets)}, updated_at=? WHERE id=?", (*vals, now(), pid))
        conn.commit()
        if r["user_id"] is None:
            log(conn, user["id"], "preset_edit", "stat_preset", pid, r["name"])
        from . import rowundo as RU
        a0 = RU.row(conn, "stat_presets", {"id": pid})
        ks = [k for k in ("name", "params", "sort_order") if r[k] != a0[k]]
        if ks:
            uid_ = RU.done(conn, user["id"], "preset", f"통계 조건 수정: {r['name']}",
                             [RU.upd("stat_presets", {"id": pid}, {k: r[k] for k in ks}, {k: a0[k] for k in ks})])
    return {**_preset_out(conn.execute("SELECT * FROM stat_presets WHERE id=?", (pid,)).fetchone(), user), **(uid_ or {})}


@router.delete("/api/stats/presets/{pid}")
def del_preset(pid: int, user=Depends(current_user)):
    conn = connect()
    r = _own_preset(conn, pid, user)
    conn.execute("DELETE FROM stat_presets WHERE id=?", (pid,))
    conn.commit()
    if r["user_id"] is None:
        log(conn, user["id"], "preset_delete", "stat_preset", pid, r["name"])
    from . import rowundo as RU
    return {"ok": True, **RU.done(conn, user["id"], "preset", f"통계 조건 삭제: {r['name']}",
                                             [RU.dele("stat_presets", {"id": pid}, dict(r))])}
