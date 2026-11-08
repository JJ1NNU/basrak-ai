"""S6: AI 관리(관리자 = 개발자) API — 17 학습 후보 · 18 학습 실행 · 모델 버전 · 판독 기록 (app/aimgr.py)

| 메서드 | 경로 | 권한 | 인터랙션 | 쓰는 함수 |
| GET    | /api/ai/overview                  | 관리자 | 머리 · 탭 · 18 · 모델 버전 | aimgr.overview |
| GET    | /api/ai/candidates                | 관리자 | A-6 사유 · A-7 상태 · 종 · 기간 · 쪽 | aimgr.candidates(+ 97% 중복 자동 제외) |
| GET    | /api/ai/candidates/{id}/image     | 관리자 | 카드 · 후보 상세 그림(crop=1 = 박스 영역) | aimgr.cand_image |
| GET    | /api/ai/candidates/{id}/neighbors | 관리자 | A-3 · A-10 가장 비슷한 장면 5장 | aimgr.neighbors |
| POST   | /api/ai/candidates/decide         | 관리자 | A-1 선정 · A-2 제외 · 되돌리기(대기로) | aimgr.decide |
| POST   | /api/ai/candidates/{id}/label     | 관리자 | A-11 종 수정(조사기록에도) | aimgr.relabel |
| GET    | /api/ai/plan                      | 관리자 | A-20 기반 버전 · A-21 교체 규칙 → 종별 현재/추가/제거 | aimgr.plan |
| POST   | /api/ai/train                     | 관리자 | A-23 학습 · 검증 시작 | aimgr.start_train |
| GET    | /api/ai/task                      | 관리자 | 진행 · 검증 표 | aimgr.task_public |
| POST   | /api/ai/versions/{name}/apply     | 관리자 | A-24 적용(N-9) | aimgr.apply |
| DELETE | /api/ai/versions/{name}           | 관리자 | A-25 적용 안 함 | aimgr.discard |
| POST   | /api/ai/versions/{name}/revert    | 관리자 | A-27 이 버전으로 되돌리기 | aimgr.revert |
| GET    | /api/ai/versions/{name}/species   | 관리자 | A-26 학습한 종 보기 | aimgr.species_of |
| GET    | /api/ai/refs/{ver}/{name}         | 관리자 | 비슷한 장면 그림 | ops.ref_path |
| GET    | /api/ai/runs                      | 관리자 | 판독 기록 탭 | aimgr.runs |
"""
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from .auth import require
from .db import connect, log
from . import aimgr as A

router = APIRouter()
ADMIN = require("admin")


def _err(e):
    return HTTPException(getattr(e, "status", 400), str(e))


@router.get("/api/ai/overview")
def ai_overview(user=Depends(ADMIN)):
    return A.overview(connect())


@router.get("/api/ai/candidates")
def ai_candidates(status: str = "pending", reason: Optional[str] = None, species: Optional[str] = None,
                  frm: Optional[str] = Query(None, alias="from"), limit: int = 12, offset: int = 0, user=Depends(ADMIN)):
    p = {"status": status, "reason": reason, "species": species, "from": frm}
    return A.candidates(connect(), {k: v for k, v in p.items() if v}, min(max(limit, 1), 200), max(offset, 0))


@router.get("/api/ai/candidates/{cid}/image")
def ai_cand_image(cid: int, crop: int = 0, user=Depends(ADMIN)):
    try:
        b = A.cand_image(connect(), cid, bool(crop))
    except A.AiError as e:
        raise _err(e)
    return Response(b, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})


@router.get("/api/ai/candidates/{cid}/neighbors")
def ai_neighbors(cid: int, k: int = 5, user=Depends(ADMIN)):
    try:
        return A.neighbors(connect(), cid, max(1, min(k, 10)))
    except A.AiError as e:
        raise _err(e)


class Decide(BaseModel):
    ids: List[int]
    status: str
    note: Optional[str] = None


@router.post("/api/ai/candidates/decide")
def ai_decide(body: Decide, user=Depends(ADMIN)):
    try:
        return A.decide(connect(), body.ids, body.status, user["id"], body.note)
    except A.AiError as e:
        raise _err(e)


class Label(BaseModel):
    species: str


@router.post("/api/ai/candidates/{cid}/label")
def ai_label(cid: int, body: Label, user=Depends(ADMIN)):
    try:
        return A.relabel(connect(), cid, body.species, user["id"])
    except A.AiError as e:
        raise _err(e)


@router.get("/api/ai/plan")
def ai_plan(base: Optional[str] = None, per_old: Optional[int] = None, user=Depends(ADMIN)):
    if per_old is not None and not 0 <= per_old <= 10:
        raise HTTPException(400, "교체 규칙은 0~10")
    try:
        return A.plan(connect(), base, per_old)
    except A.AiError as e:
        raise _err(e)


class Train(BaseModel):
    base: Optional[str] = None
    per_old: Optional[int] = None
    note: str = ""
    eval_n: Optional[int] = None


@router.post("/api/ai/train")
def ai_train(body: Train, user=Depends(ADMIN)):
    if body.per_old is not None and not 0 <= body.per_old <= 10:
        raise HTTPException(400, "교체 규칙은 0~10")
    try:
        t = A.start_train(body.base, body.per_old, body.note, user["id"], max(50, min(body.eval_n, 5000)) if body.eval_n else None)
    except A.AiError as e:
        raise _err(e)
    log(connect(), user["id"], "ai_train", "ai", None, json.dumps({"base": t["base"]}, ensure_ascii=False))
    return t


@router.get("/api/ai/task")
def ai_task(user=Depends(ADMIN)):
    return {"task": A.task_public(A.TASK["cur"])}


def _ver_act(fn, action, name, user):
    conn = connect()
    try:
        out = fn(conn, name, user["id"]) if fn is not A.discard else fn(conn, name)
    except A.AiError as e:
        raise _err(e)
    log(conn, user["id"], action, "ai_version", None, json.dumps({"version": name, **{k: v for k, v in out.items()
                                                                                      if k != "version"}},
                                                                 ensure_ascii=False))
    return out


@router.post("/api/ai/versions/{name}/apply")
def ai_apply(name: str, user=Depends(ADMIN)):
    return _ver_act(A.apply, "ai_apply", name, user)


@router.delete("/api/ai/versions/{name}")
def ai_discard(name: str, user=Depends(ADMIN)):
    return _ver_act(A.discard, "ai_discard", name, user)


@router.post("/api/ai/versions/{name}/revert")
def ai_revert(name: str, user=Depends(ADMIN)):
    return _ver_act(A.revert, "ai_revert", name, user)


@router.get("/api/ai/versions/{name}/species")
def ai_species(name: str, user=Depends(ADMIN)):
    try:
        return A.species_of(None if name == "active" else name)
    except (A.AiError, KeyError) as e:
        raise HTTPException(404, "버전이 없습니다") if isinstance(e, KeyError) else _err(e)


@router.get("/api/ai/refs/{ver}/{name}")
def ai_ref(ver: str, name: str, user=Depends(ADMIN)):
    try:
        p = A.ops().ref_path(ver, name)
    except A.AiError as e:
        raise _err(e)
    if not p:
        raise HTTPException(404, "그림이 없습니다")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/api/ai/runs")
def ai_runs(user=Depends(ADMIN)):
    return {"items": A.runs(connect())}
