"""S5e(2026-09-26 승인): 개인화 설정 · 홈 · 베스트 컷 A급 · AI 성장 기록 · 설정 읽기 전용 칸

| 메서드 | 경로 | 권한 | 인터랙션 | 쓰는 함수 |
| GET    | /api/me/prefs         | 모든 계정(내 것만) | 로그인 직후 · C-11~18 · P-6 · 05-1 · J-18 | prefs.get_all |
| PUT    | /api/me/prefs/{key}   | 모든 계정(내 것만) | C-18 · P-6 · 05-1 · 05 보기 · J-18 · 11 정렬 | prefs.put |
| DELETE | /api/me/prefs/{key}   | 모든 계정(내 것만) | P-8 [기본값 복원] | prefs.reset |
| GET    | /api/home             | 모든 계정 | H-1 · H-4 · H-5 · H-7 · H-8 · H-12 · H-13 · H-25 · H-26 · H-32 · H-33 | home.summary |
| GET    | /api/best             | 모든 계정 | H-17 · H-18 · H-40 · H-41 · H-43 · H-44 | best.listing |
| GET    | /api/best/criteria    | 모든 계정 | 19 › 베스트 컷 | best.get_criteria |
| PUT    | /api/best/criteria    | 작업자 (승인) | 19 › 베스트 컷 [저장] | best.set_criteria |
| GET    | /api/growth           | 모든 계정 | 16 기간 선택 · 버전 행 | growth.summary |
| GET    | /api/settings/info    | 모든 계정(경로는 관리자만) | 19 읽기 전용 칸 | settings_info.info |
기존 변경: POST /api/best/{video_id}/exclude(행이 없어도) · GET /api/videos 조건 ai_version.
"""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException

from .auth import current_user, require
from .db import connect, log
from . import prefs, home, best, growth, settings_info

router = APIRouter()


# ---------------------------------------------------------------- 개인화 설정
@router.get("/api/me/prefs")
def my_prefs(user=Depends(current_user)):
    return prefs.get_all(connect(), user["id"])


UNDO_PREFS = {"display": "디스플레이", "keys": "단축키", "organize": "원본 영상 정리"}   # 0928(03:07): 설정 화면에서 [저장]하는 것만
                                                                                      # (review · record · home 은 화면이 스스로 기억하는 값)


def _pref_undo(conn, uid, key, b0, label):
    from . import rowundo as RU
    k = {"user_id": uid, "key": key}
    a0 = RU.row(conn, "user_prefs", k)
    if (b0 or {}).get("value") == (a0 or {}).get("value"):
        return {}
    op = RU.ins("user_prefs", k, a0) if b0 is None else (RU.dele("user_prefs", k, b0) if a0 is None else
                                                          RU.upd("user_prefs", k, {"value": b0["value"]}, {"value": a0["value"]}))
    return RU.done(conn, uid, "prefs", label, [op])


@router.put("/api/me/prefs/{key}")
def put_pref(key: str, body: Dict[str, Any] = Body(...), user=Depends(current_user)):
    from . import rowundo as RU
    conn = connect()
    b0 = RU.row(conn, "user_prefs", {"user_id": user["id"], "key": key}) if key in UNDO_PREFS else None
    try:
        out = {"key": key, "value": prefs.put(conn, user["id"], key, body)}
    except prefs.PrefError as e:
        raise HTTPException(400, str(e))
    if key in UNDO_PREFS:
        out.update(_pref_undo(conn, user["id"], key, b0, f"{UNDO_PREFS[key]} 설정 저장"))
    return out


@router.delete("/api/me/prefs/{key}")
def reset_pref(key: str, user=Depends(current_user)):
    from . import rowundo as RU
    conn = connect()
    b0 = RU.row(conn, "user_prefs", {"user_id": user["id"], "key": key}) if key in UNDO_PREFS else None
    try:
        out = {"key": key, "value": prefs.reset(conn, user["id"], key)}
    except prefs.PrefError as e:
        raise HTTPException(400, str(e))
    if key in UNDO_PREFS:
        out.update(_pref_undo(conn, user["id"], key, b0, f"{UNDO_PREFS[key]} 처음 값으로"))
    return out


# ---------------------------------------------------------------- 홈
@router.get("/api/home")
def home_summary(user=Depends(current_user)):
    return home.summary(connect(), user)


# ---------------------------------------------------------------- 베스트 컷
@router.get("/api/best")
def best_list(half: Optional[str] = None, species: Optional[str] = None, limit: Optional[int] = None,
              user=Depends(current_user)):
    if half and half not in ("all", "latest", "none") and not (len(half) == 6 and half[:4].isdigit()
                                                              and half[4:] in ("H1", "H2")):
        raise HTTPException(400, "half 는 YYYYH1 · YYYYH2 · all")
    return best.listing(connect(), half, species, max(1, min(limit, 500)) if limit else None)


@router.get("/api/best/criteria")
def best_criteria(user=Depends(current_user)):
    return best.get_criteria(connect())


@router.put("/api/best/criteria")
def best_set_criteria(body: Dict[str, Any] = Body(...), user=Depends(require("approver"))):
    conn = connect()
    b0 = {k: v for k, v in best.get_criteria(conn).items() if k in best.DEFAULT}
    try:
        out = best.set_criteria(conn, body, user["id"])
    except best.BestError as e:
        raise HTTPException(400, str(e))
    from . import rowundo as RU                 # 0928(03:07): 되돌리기
    if {k: out[k] for k in best.DEFAULT} != b0:
        out = {**out, **RU.done(conn, user["id"], "best", "베스트 컷 기준 저장",
                                           [{"t": "call", "fn": "best_criteria", "before": b0}])}
    import json as _json
    log(conn, user["id"], "best_criteria", "settings", None,
        _json.dumps({k: out[k] for k in best.DEFAULT}, ensure_ascii=False))
    return out


# ---------------------------------------------------------------- AI 성장 기록 · 설정 정보
@router.get("/api/growth")
def growth_summary(period: str = "all", user=Depends(current_user)):
    if period not in ("all", "year", "6m"):
        raise HTTPException(400, "period 는 all · year · 6m")
    return growth.summary(connect(), period)


@router.get("/api/settings/info")
def settings_read(user=Depends(current_user)):
    return settings_info.info(connect(), user)
