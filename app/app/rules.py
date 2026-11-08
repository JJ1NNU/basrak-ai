"""S3: 「자동 처리 가능」 판정 — 일괄 처리(06)의 기본 조건과 같은 규칙 한 곳.

판독 완료 알림(N-11 「N편 중 자동 처리 가능 M편」)과 S4 의 미검수 수치(총 미검수 + 자동 처리 가능)가 함께 쓴다.
기본 조건(codes): 최소 AI 확신 70% · 빈영상 포함 · 포유류 미포함. 보호종(species_master.grade)이 하나라도
있으면 대상이 아니다(STATUS 결정 11 · 12 · 13). 빈영상은 확신 문턱을 쓰지 않는다(결정 12).
"""
import json

from . import codes as C
from .species import canon_counts, video_name, is_empty, EMPTY_SP, KOR


def context(conn) -> dict:
    from .master import protected_map
    fields = {r["name_ko"]: r["field"] for r in conn.execute(
        "SELECT name_ko, field FROM species_master WHERE is_active=1").fetchall()}
    return {"fields": fields, "prot": protected_map(conn)}


def auto_eligible(v, ctx, min_conf=C.AUTO_MIN_CONF, include_empty=C.AUTO_INCLUDE_EMPTY,
                  include_mammal=C.AUTO_INCLUDE_MAMMAL) -> bool:
    """v: videos 행(dominant · confidence · count_json · status). 미검수만 대상."""
    if (v["status"] or "pending") != "pending":
        return False
    name = video_name(v["dominant"])
    if is_empty(name):
        return bool(include_empty)
    try:
        counts = canon_counts(json.loads(v["count_json"] or "{}"))
    except Exception:
        counts = {}
    names = ({name} | set(counts)) - {EMPTY_SP, KOR["background"], KOR["heron_reflection"]}
    if any(n in ctx["prot"] for n in names):
        return False
    if not include_mammal and any(ctx["fields"].get(n) == "포유류" for n in names):
        return False
    return (v["confidence"] or 0) >= min_conf


def count(conn, where="1=1", args=(), **kw) -> dict:
    """조건에 맞는 영상의 미검수 · 자동 처리 가능 편수"""
    ctx = context(conn)
    rows = conn.execute("SELECT dominant, confidence, count_json, status FROM videos"
                        f" WHERE {where}", args).fetchall()
    pend = [r for r in rows if (r["status"] or "pending") == "pending"]
    return {"total": len(rows), "pending": len(pend),
            "auto": sum(1 for r in pend if auto_eligible(r, ctx, **kw))}
