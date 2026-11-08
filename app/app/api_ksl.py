"""0926: 국가 표준 종목록 · 세부 종 API (app/ksl.py)

| 메서드 | 경로 | 권한 | 인터랙션 | 쓰는 함수 |
| GET  | /api/ksl/meta   | 로그인 | 설정 › 종 목록 머리 | ksl.meta |
| GET  | /api/ksl/search | 로그인 | 종 칸 「기타 (직접 입력)」 · 세부 종 창 검색 | ksl.search |
| GET  | /api/ksl/sub    | 로그인 | 검수 · 영상 상세 · 조사기록의 [세부 종] 창 · 설정 [세부 N종 보기] | ksl.sub_list |
| POST | /api/ksl/pick   | 로그인 | 0928: 세부 종 창에서 고른 횟수(「자주 고른 종」) | ksl.add_pick |
| GET  | /api/ksl/free-used | 로그인 | 0929: 종 칸 「기타 (직접 입력)」 첫 화면 — 그동안 기타로 쓴 이름 · 쓴 영상 수 | ksl.free_used |
| POST | /api/ksl/import | 승인자 | 설정 › 종 목록 [새 판 불러오기](dry_run=1 미리보기 → 0 적용) | ksl.parse_xlsx · import_rows |
세부 종 저장은 기존 PATCH /api/videos/{id}/review 의 items[].sub · PATCH /api/observations/{id} 의 sub.
"""
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from .auth import current_user, require
from .db import connect, log
from . import ksl

router = APIRouter()


@router.get("/api/ksl/meta")
def ksl_meta(user=Depends(current_user)):
    return ksl.meta(connect())


@router.get("/api/ksl/search")
def ksl_search(q: str = "", cls: Optional[str] = None, limit: int = 40, user=Depends(current_user)):
    if cls and cls not in ("조류", "포유류"):
        raise HTTPException(400, "cls 는 조류 · 포유류")
    return {"items": ksl.search(connect(), q, cls, limit)}


@router.get("/api/ksl/free-used")
def ksl_free_used(user=Depends(current_user)):
    """0929(사용자 01:41): 기타로 쓴 이름 — 많이 쓴 순(화면은 10개씩 · [더보기])"""
    return {"items": ksl.free_used(connect())}


@router.get("/api/ksl/sub")
def ksl_sub(species: str, user=Depends(current_user)):
    d = ksl.sub_list(connect(), species, user["id"])
    if d is None:
        raise HTTPException(404, "세부 종을 고를 수 없는 종입니다")
    return d


class PickBody(BaseModel):
    species: str                       # 상위 분류군(맹금류 · 오리과 …)
    ktsn: str                          # 고른 세부 종


@router.post("/api/ksl/pick")
def ksl_pick(body: PickBody, user=Depends(current_user)):
    """0928(사용자 #15): 세부 종 창에서 고를 때마다 이 계정 「자주 고른 종」 횟수 +1(확정 전에도 · 껐다 켜도 쌓임)"""
    return ksl.add_pick(connect(), user["id"], body.species, body.ktsn)


@router.post("/api/ksl/import")
async def ksl_import(file: UploadFile = File(...), dry_run: bool = Form(True), user=Depends(require("approver"))):
    data = await file.read()
    ver = (file.filename or "국가생물종목록").rsplit(".", 1)[0]
    conn = connect()
    try:
        rows = ksl.parse_xlsx(data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception:
        raise HTTPException(400, "엑셀을 읽지 못했습니다 — 국가생물종목록 엑셀(.xlsx)인지 확인하세요")
    out = ksl.import_rows(conn, rows, ver, user["id"], dry=dry_run)
    if not dry_run:
        log(conn, user["id"], "ksl_import", "ksl", None, f"{ver} ({out['total']}행)")
    return out
