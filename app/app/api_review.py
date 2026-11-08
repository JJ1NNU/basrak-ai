"""S4: 검수 · 작업 쪽 API — 변경 이력 · 되돌리기 (이후 커밋에서 작업 목록 · 일괄 처리 · 박스 · 보류 · 알림이 붙는다).

로그인 필요 · 작업자 가능(따로 적은 것만 승인자). 응답에 서버 경로를 내보내지 않는다.
"""
from typing import Optional

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .auth import current_user
from .config import cfg
from .db import connect
from . import changes as CH

router = APIRouter()


def _undo_err(e):
    if isinstance(e, CH.UndoError):
        return HTTPException(e.status, e.detail and {"message": str(e), **e.detail} or str(e))
    return HTTPException(400, str(e))


def _login_at(conn, request):
    token = request.cookies.get("token") or request.headers.get("X-Token")
    r = conn.execute("SELECT created_at FROM sessions WHERE token=?", (token,)).fetchone()
    return r["created_at"] if r else None


# ---------------------------------------------------------------- 변경 이력 · 되돌리기
@router.get("/api/changes")
def list_changes(request: Request, video_id: Optional[int] = None, entity: Optional[str] = None,
                 batch_id: Optional[str] = None, mine: bool = False, actor: Optional[int] = None,
                 since_login: bool = False, undoable: bool = False, limit: int = 50, offset: int = 0,
                 user=Depends(current_user)):
    """F-8 · S-8 변경 이력. Ctrl+Z 는 mine=1&since_login=1&undoable=1&limit=1 의 첫 줄을 되돌린다."""
    conn = connect()
    return CH.list_changes(conn, user, video_id=video_id, entity=entity,
                           actor=user["id"] if mine else actor, batch_id=batch_id,
                           since=_login_at(conn, request) if since_login else None,
                           undoable=undoable, limit=min(max(limit, 1), 500), offset=max(offset, 0))


@router.post("/api/batches/{batch_id}/undo")
def undo_batch(batch_id: str, user=Depends(current_user)):
    """N-2 [되돌리기] — 일괄 처리 묶음 전체. 그 뒤 따로 고친 영상은 skipped 로 돌려준다."""
    try:
        return CH.undo_batch(connect(), batch_id, user)
    except CH.UndoError as e:
        raise _undo_err(e)


# ---------------------------------------------------------------- 썸네일
_HASH = re.compile(r"^[0-9a-f]{20}$")


@router.get("/thumbs/{name}")
def thumb(name: str, user=Depends(current_user)):
    """영상 × 종 썸네일(320×180 WebP). 파일 이름 = 내용 해시라 바뀌지 않는다 → 1년 캐시(immutable)"""
    h = name[:-5] if name.endswith(".webp") else ""
    if not _HASH.match(h):
        raise HTTPException(404, "이미지 없음")
    p = cfg.frames_dir / "thumbs" / h[:2] / f"{h}.webp"
    if not p.exists():
        raise HTTPException(404, "이미지 없음")
    return FileResponse(p, media_type="image/webp",
                        headers={"Cache-Control": "private, max-age=31536000, immutable"})


# ---------------------------------------------------------------- 작업 · 검수 목록
def _vparams(request: Request) -> dict:
    q = request.query_params
    keys = ("from", "to", "camera", "status", "species", "upload_id", "run_id", "q", "media_kind", "batch_id",
            "how", "ids", "ai_version")
    p = {k: q.get(k) for k in keys if q.get(k) not in (None, "")}
    for flag in ("protected", "low_conf", "auto"):
        if q.get(flag) in ("1", "true", "True"):
            p[flag] = True
    return p


@router.get("/api/work/summary")
def work_summary(user=Depends(current_user)):
    """총 미검수 = 자동 처리 가능 + 직접 검수, 보류 · 보호종 미검수 · 저신뢰 미검수, 마지막 검수 위치
    (H-1 · H-7 · H-8 · H-12 · W-9 · W-40 · R-4)"""
    from . import lists
    return lists.work_summary(connect(), user)


@router.get("/api/work/grid")
def work_grid(request: Request, unit: str = "month", user=Depends(current_user)):
    """작업 탭 진행도 — 카메라 × 월(unit=day 면 일). from · to 는 'YYYY-MM'(W-10 · 11 · 12 · 16 · 18)"""
    from . import lists
    if unit not in ("month", "day"):
        raise HTTPException(400, "unit 은 month · day")
    q = request.query_params
    return lists.work_grid(connect(), q.get("from"), q.get("to"), unit)


@router.get("/api/videos")
def list_videos(request: Request, sort: str = "need", limit: int = 100, offset: int = 0,
                user=Depends(current_user)):
    """실행을 가리지 않는 조건 목록 — 개별 검수 · 결과 일람 · 선별 검수 · 작업 표 칸.
    조건: from · to · camera(0=미지정) · status(pending · hold · confirmed · reviewed) · species · protected ·
    low_conf · auto · how(auto · human) · upload_id · run_id · batch_id · q · media_kind · ids
    정렬: need(검수 필요 순) · shot(오래된 촬영부터) · conf · grade · recent · name"""
    from . import lists
    return lists.video_list(connect(), _vparams(request), sort, min(max(limit, 1), 1000), max(offset, 0))


class LastReview(BaseModel):
    video_id: Optional[int] = None
    ctx: Optional[dict] = None           # {"label": "2026년 8~9월", "params": {...GET /api/videos 조건}}


@router.post("/api/me/last-review")
def save_last_review(body: LastReview, user=Depends(current_user)):
    """[이어서 검수](H-1)용 — 마지막으로 보던 영상과 검수 범위"""
    import json as _json
    conn = connect()
    conn.execute("UPDATE users SET last_video_id=COALESCE(?, last_video_id),"
                 " last_review_ctx=COALESCE(?, last_review_ctx) WHERE id=?",
                 (body.video_id, _json.dumps(body.ctx, ensure_ascii=False) if body.ctx is not None else None,
                  user["id"]))
    conn.commit()
    from . import evalstat                # 임시(0928 22:22 AI 성능 평가) — 검수 화면에서 영상을 연 때. 배포 전에 뺀다
    evalstat.log_view(conn, user["id"], body.video_id)
    return {"ok": True}


# ---------------------------------------------------------------- 일괄 처리 · 사후 확인
@router.get("/api/review/auto-preview")
def auto_preview(request: Request, limit: int = 16, offset: int = 0, user=Depends(current_user)):
    """일괄 처리 창(06) 대상 미리보기 — min_conf(기본 0.7) · include_empty(기본 1) · include_mammal(기본 0) ·
    from · to · camera · upload_id. 확신 낮은 순 · 빈영상 맨 뒤, 종별 썸네일(K-5), 구성(조류 · 빈영상 · 포유류).
    groups=1(0927) = 세부 종을 고를 대상 전부(group_items — AI 판정에 상위 분류군이 있는 영상, groups[{species, count}])"""
    from . import batch
    try:
        return batch.preview(connect(), dict(request.query_params), min(max(limit, 1), 500), max(offset, 0))
    except ValueError as e:
        raise HTTPException(400, str(e))


class AutoBody(BaseModel):
    min_conf: Optional[float] = None
    include_empty: Optional[bool] = None
    include_mammal: Optional[bool] = None
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    camera: Optional[str] = None
    upload_id: Optional[int] = None
    exclude_ids: list = []              # 미리보기에서 체크를 푼 영상(K-5)
    subs: Optional[dict] = None         # 0927 #7: 자동 확정 전에 고른 세부 종 {영상 id: {종: 세부 종 KTSN}}
    items: Optional[dict] = None        # 0927b #19: 세부 종 고르기 창에서 박스를 고친 영상 {영상 id: [{species, count, sub}]}


@router.post("/api/review/auto-confirm")
def auto_confirm(body: AutoBody, user=Depends(current_user)):
    """K-19 [N건 자동 확정] → batch_id. 되돌리기 = POST /api/batches/{batch_id}/undo"""
    from . import batch
    p = {k: v for k, v in {"min_conf": body.min_conf, "include_empty": body.include_empty,
                           "include_mammal": body.include_mammal, "from": body.date_from, "to": body.date_to,
                           "camera": body.camera, "upload_id": body.upload_id}.items() if v is not None}
    try:
        r = batch.confirm(connect(), p, user["id"], body.exclude_ids, body.subs, body.items)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    from .db import log
    log(connect(), user["id"], "auto_confirm", "batch", None, f"{r['batch_id']} → {r['confirmed']}건")
    return r


class VerifyBody(BaseModel):
    video_ids: list


@router.post("/api/observations/verify")
def verify(body: VerifyBody, user=Depends(current_user)):
    """사후 확인(S-14 · D-7 · F-7 [✓ 확인]) — 일괄 확정분의 verified_* 를 채운다"""
    from . import batch
    try:
        return batch.verify(connect(), body.video_ids, user["id"])
    except (TypeError, ValueError):
        raise HTTPException(400, "video_ids 형식이 잘못되었습니다")


# ---------------------------------------------------------------- 박스(개체) 단위
def _box_err(e):
    return HTTPException(getattr(e, "status", 400), str(e))


@router.get("/api/videos/{vid}/detections")
def video_boxes(vid: int, user=Depends(current_user)):
    """R-17 박스 목록(최종 종 · 삭제 · 사람이 추가) + 박스 기준 종별 개체수 제안"""
    from . import boxes
    conn = connect()
    if not conn.execute("SELECT 1 FROM videos WHERE id=?", (vid,)).fetchone():
        raise HTTPException(404, "없는 영상")
    return {"items": boxes.list_boxes(conn, vid), "suggest": boxes.suggest_counts(conn, vid),
            "suggest_items": boxes.suggest_items(conn, vid)}


class BoxPatch(BaseModel):
    species: Optional[str] = None
    sub: Optional[str] = None              # 0927: 세부 종 KTSN(박스 · 개체마다), '' = 동정하지 않음
    sub_scope: Optional[str] = "auto"      # 0927b: auto(한 개체면 그 종 박스 모두 · 여럿이면 같은 개체) · track · all(그 종 모두)


@router.patch("/api/detections/{det_id}")
def box_species(det_id: int, body: BoxPatch, user=Depends(current_user)):
    """R-18 · R-20 · D-4 개체 하나의 종 · 0927 세부 종(같은 개체의 박스 모두) — 응답 suggest_items 로 최종 결과 줄"""
    from . import boxes
    try:
        if body.species is None and body.sub is None:
            raise boxes.BoxError("species 또는 sub 를 보내세요")
        if body.species is not None:
            return boxes.set_species(connect(), det_id, body.species, user["id"])
        return boxes.set_sub(connect(), det_id, body.sub, user["id"], body.sub_scope or "auto")
    except boxes.BoxError as e:
        raise _box_err(e)


class BoxRowSub(BaseModel):
    species: str
    from_sub: Optional[str] = ""           # 지금 줄의 세부 종('' = 안 고름)
    sub: Optional[str] = ""                # 새 세부 종('' = 동정하지 않음)


@router.patch("/api/videos/{vid}/boxes/sub")
def box_row_sub(vid: int, body: BoxRowSub, user=Depends(current_user)):
    """0927: 최종 결과 줄 [세부 종 ▾] — 그 줄(종 · 옛 세부 종)에 든 박스를 모두 새 세부 종으로(되돌리기 한 번)"""
    from . import boxes
    conn = connect()
    if not conn.execute("SELECT 1 FROM videos WHERE id=?", (vid,)).fetchone():
        raise HTTPException(404, "없는 영상")
    try:
        return boxes.set_row_sub(conn, vid, body.species, body.from_sub, body.sub, user["id"])
    except boxes.BoxError as e:
        raise _box_err(e)


@router.delete("/api/detections/{det_id}")
def box_delete(det_id: int, similar: bool = False, user=Depends(current_user)):
    """R-19 개체 삭제(오검출) — 행은 남기고 표시. 되돌리기 = undo_id.
    similar=1(0929 개별 검수) = 비슷한 위치(IoU ≥ 0.5)의 박스도 함께 지움 · 응답 n_boxes"""
    from . import boxes
    try:
        return boxes.delete(connect(), det_id, user["id"], similar=similar)
    except boxes.BoxError as e:
        raise _box_err(e)


class BoxNew(BaseModel):
    frame_idx: int
    x: float
    y: float
    w: float
    h: float
    species: str


@router.post("/api/videos/{vid}/detections")
def box_add(vid: int, body: BoxNew, user=Depends(current_user)):
    """사람이 그린 박스(미검출 보완) — 좌표는 원본 프레임 픽셀. 박스 그리기 화면은 S5c 결정 대기"""
    from . import boxes
    try:
        return boxes.add(connect(), vid, body.frame_idx, body.x, body.y, body.w, body.h, body.species, user["id"])
    except boxes.BoxError as e:
        raise _box_err(e)


# ---------------------------------------------------------------- 보류함 · 회신 · 알림
def _hold_err(e):
    return HTTPException(getattr(e, "status", 400), str(e))


@router.get("/api/holds")
def list_holds(request: Request, limit: int = 50, offset: int = 0, user=Depends(current_user)):
    """보류함(09) — reason(quality · partial · count · other) · mine=1 · from · to. 사유별 수 · 경과일 · 회신"""
    from . import holds
    q = request.query_params
    p = {"reason": q.get("reason"), "mine": q.get("mine") in ("1", "true"), "from": q.get("from"), "to": q.get("to")}
    return holds.list_holds(connect(), user, p, min(max(limit, 1), 500), max(offset, 0))


class HoldPatch(BaseModel):
    reason: Optional[str] = None
    memo: Optional[str] = None


@router.patch("/api/holds/{hid}")
def edit_hold(hid: int, body: HoldPatch, user=Depends(current_user)):
    """B-21 보류 사유 · 메모 바꾸기"""
    from . import holds
    try:
        return holds.edit_hold(connect(), hid, user["id"], body.reason, body.memo)
    except holds.HoldError as e:
        raise _hold_err(e)


@router.get("/api/holds/{hid}/replies")
def hold_replies(hid: int, user=Depends(current_user)):
    from . import holds
    try:
        return holds.replies(connect(), hid)
    except holds.HoldError as e:
        raise _hold_err(e)


class ReplyBody(BaseModel):
    body: str


@router.post("/api/holds/{hid}/replies")
def hold_reply(hid: int, body: ReplyBody, user=Depends(current_user)):
    """B-24 · E-8 회신 · D-9 계속 보류 — 보류는 그대로, 요청자에게 알림"""
    from . import holds, rowundo as RU
    conn = connect()
    try:
        out = holds.add_reply(conn, hid, user["id"], body.body)
    except holds.HoldError as e:
        raise _hold_err(e)
    k = {"id": out["id"]}                       # 0928(03:07): 회신도 되돌리기(지움)
    out.update(RU.done(conn, user["id"], "hold_reply", "보류 회신: " + body.body.strip()[:30],
                               [RU.ins("hold_replies", k, RU.row(conn, "hold_replies", k))]))
    return out


class ResolveBody(BaseModel):
    items: Optional[list] = None
    species: Optional[str] = None
    count: Optional[int] = None
    note: Optional[str] = None


@router.post("/api/holds/{hid}/resolve")
def hold_resolve(hid: int, body: ResolveBody = ResolveBody(), user=Depends(current_user)):
    """E-7 · D-8 [판정 확정] — 확정 + 보류 해제 + 요청자 알림 + 다음 보류 영상(N-7)"""
    from . import holds, reviewing
    try:
        return holds.resolve(connect(), hid, user["id"], body.items, body.species, body.count, body.note)
    except (holds.HoldError, reviewing.ReviewError) as e:
        raise _hold_err(e)


@router.get("/api/holds/export.xlsx")
def hold_export(request: Request, user=Depends(current_user)):
    """B-25 보류 목록 엑셀(내려받기)"""
    from urllib.parse import quote
    from fastapi.responses import Response
    from . import holds, report
    q = request.query_params
    p = {"reason": q.get("reason"), "mine": q.get("mine") in ("1", "true"), "from": q.get("from"), "to": q.get("to")}
    rows = holds.export_rows(connect(), user, p)
    heads = ["영상", "카메라", "촬영일시", "AI 판정", "사유", "메모", "요청자", "요청일시", "경과(일)", "회신"]
    data, ext = report.table_bytes(rows, heads, "보류 목록")
    name = f"보류목록{ext}"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                    if ext == ".xlsx" else "text/csv",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/api/notifications")
def list_notifications(unread: bool = False, limit: int = 30, offset: int = 0, user=Depends(current_user)):
    """앱 안 알림 — 판독 완료(N-11) · 회신 · 보류 해제. unread = 안 읽은 수"""
    from . import holds
    return holds.notifications(connect(), user, unread, min(max(limit, 1), 200), max(offset, 0))


@router.post("/api/notifications/read-all")
def read_all(user=Depends(current_user)):
    from . import holds
    return {"ok": True, "read": holds.mark_read(connect(), user)}


@router.post("/api/notifications/{nid}/read")
def read_one(nid: int, user=Depends(current_user)):
    from . import holds
    try:
        return {"ok": True, "read": holds.mark_read(connect(), user, nid)}
    except holds.HoldError as e:
        raise _hold_err(e)


# ---------------------------------------------------------------- 영상 재생 · 베스트 컷 · 설치 기간
@router.get("/api/videos/{vid}/media")
def video_media(vid: int, request: Request, download: bool = False, user=Depends(current_user)):
    """원본 재생(H-45 · H-49) · 저장(H-47, ?download=1). Range 요청이면 206"""
    from urllib.parse import quote
    from fastapi.responses import StreamingResponse, Response as _R
    from . import media
    conn = connect()
    path, name = media.source(conn, vid)
    if path is None:
        raise HTTPException(404, "원본 영상이 없습니다" if name else "없는 영상")
    size = path.stat().st_size
    mt = media.MIME.get(path.suffix.lower(), "application/octet-stream")
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"}
    if download:
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(name or path.name)}"
    rng = media.parse_range(request.headers.get("range"), size)
    if rng is False:
        return _R(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    if rng:
        s, e = rng
        headers.update({"Content-Range": f"bytes {s}-{e}/{size}", "Content-Length": str(e - s + 1)})
        return StreamingResponse(media.iter_file(path, s, e - s + 1), status_code=206, media_type=mt, headers=headers)
    headers["Content-Length"] = str(size)
    return StreamingResponse(media.iter_file(path, 0, size), media_type=mt, headers=headers)


@router.post("/api/best/{video_id}/exclude")
def best_exclude(video_id: int, user=Depends(current_user)):
    """H-46 [베스트 컷에서 삭제] — 목록에서만 빠지고 영상 · 기록은 그대로, 빈자리는 다음 선별에서. 되돌리기 = undo_id"""
    from . import records
    from .db import now
    conn = connect()
    from . import best
    b = best.exclude_row(conn, video_id)          # S5e: A급 목록은 미리 뽑아 둔 행이 없다 — 없으면 만든다
    if not b:
        raise HTTPException(404, "영상이 없습니다")
    if b["excluded_at"]:
        raise HTTPException(409, "이미 뺐습니다")
    t = now()
    conn.execute("UPDATE best_photos SET excluded_by=?, excluded_at=? WHERE id=?", (user["id"], t, b["id"]))
    cid = records.change(conn, "best_photo", b["id"], video_id, "exclude", {"excluded_by": None, "excluded_at": None},
                         {"excluded_by": user["id"], "excluded_at": t}, user["id"], grp=records.new_grp())
    conn.commit()
    return {"ok": True, "undo_id": cid}


@router.get("/api/deployments")
def deployments(request: Request, user=Depends(current_user)):
    """카메라 설치 기간(03-1 에서 확인한 값) — camera · from · to. 일평균 분모(M-39)와 같은 값"""
    from datetime import date
    from .ledger import _ints
    q = request.query_params
    cams = _ints(q.get("camera"))
    w, a = ["1=1"], []
    if cams:
        w.append(f"d.camera_id IN ({','.join('?' * len(cams))})"); a += cams
    if q.get("from"):
        w.append("COALESCE(d.retrieved_at,'9999') >= ?"); a.append(q["from"])
    if q.get("to"):
        w.append("substr(d.installed_at,1,?) <= ?"); a += [len(q["to"]), q["to"]]
    conn = connect()
    users = {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}
    out = []
    for r in conn.execute("SELECT d.*, s.folder_name FROM camera_deployments d LEFT JOIN site_master s"
                          f" ON s.id=d.camera_id WHERE {' AND '.join(w)} ORDER BY s.folder_name, d.installed_at", a):
        days = None
        try:
            days = (date.fromisoformat((r["retrieved_at"] or date.today().isoformat())[:10]) -
                    date.fromisoformat(r["installed_at"][:10])).days + 1
        except (TypeError, ValueError):
            pass
        n = conn.execute("SELECT COUNT(*) c FROM videos WHERE camera_id=? AND substr(shot_at,1,10) BETWEEN ? AND ?",
                         (r["camera_id"], (r["installed_at"] or "")[:10], (r["retrieved_at"] or "9999")[:10])
                         ).fetchone()["c"]
        out.append({"id": r["id"], "camera_id": r["camera_id"], "camera": r["folder_name"],
                    "installed_at": r["installed_at"], "retrieved_at": r["retrieved_at"], "days": days,
                    "upload_id": r["upload_id"], "note": r["note"], "videos": n,
                    "confirmed_by": users.get(r["created_by"]), "created_at": r["created_at"]})
    return {"items": out, "camera_days": sum(x["days"] or 0 for x in out)}

