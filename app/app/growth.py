"""S5e: 16 AI 성장 기록(모든 계정) — 판독에 쓴 AI 버전(videos.ai_version, 비어 있으면 v1.0)별 성적.

  판독한 영상   그 버전으로 판독한 영상 수
  검수한 영상   그중 확정된 영상 수(보류 · 미검수 제외)
  종 수정됨     확정된 영상 중 사람이 종을 바꾼 영상 — AI 판정 종(개체수 표 종 · 우세종) 모음 ≠ 확정 종 모음.
                개체수만 고친 영상 · 세부 종만 고른 영상은 틀림이 아니다
  AI가 틀린 비율 = 종 수정됨 ÷ 검수한 영상(미검수는 틀렸는지 모르므로 분모에서 뺀다)
  자동 처리 비율 = 일괄 처리로 확정된 영상 ÷ 검수한 영상
기간(all · year · 6m)은 판독 시각(videos.created_at) 기준. 버전 날짜 = 그 버전으로 판독한 첫 영상의 날짜.
"""
import json
from datetime import date

from .species import canon, canon_counts, video_name, is_empty, EMPTY_SP, KOR

_NOT_ANIMAL = {EMPTY_SP, KOR.get("background"), KOR.get("heron_reflection")}
FIRST = "v1.0"


def _since(period):
    t = date.today()
    if period == "year":
        return f"{t.year}-01-01"
    if period == "6m":
        m = t.month - 6
        y = t.year + (m - 1) // 12
        return f"{y}-{(m - 1) % 12 + 1:02d}-01"
    return None


def _ver_key(v):
    try:
        return tuple(int(x) for x in v.lstrip("vV").split("."))
    except ValueError:
        return (9999, v)


def ai_names(r) -> set:
    try:
        counts = canon_counts(json.loads(r["count_json"] or "{}"))
    except Exception:
        counts = {}
    names = ({video_name(r["dominant"])} | set(counts)) - _NOT_ANIMAL
    return {canon(n) for n in names if n and not is_empty(n)}


def summary(conn, period="all") -> dict:
    since = _since(period)
    where, a = "(v.dominant IS NOT NULL OR v.status='confirmed')", []
    if since:
        where += " AND v.created_at >= ?"; a.append(since)
    obs = {}
    for o in conn.execute("SELECT video_id, species, source FROM observations WHERE retracted_at IS NULL"):
        obs.setdefault(o["video_id"], []).append(o)
    vers = {}
    for r in conn.execute("SELECT v.id, COALESCE(NULLIF(v.ai_version,''), ?) ver, v.created_at,"
                          " COALESCE(v.status,'pending') st, v.dominant, v.count_json FROM videos v"
                          f" WHERE {where}", [FIRST] + a):
        e = vers.setdefault(r["ver"], {"version": r["ver"], "first": r["created_at"], "last": r["created_at"],
                                        "judged": 0, "reviewed": 0, "fixed": 0, "auto": 0})
        e["first"] = min(e["first"] or "9", r["created_at"] or "9")
        e["last"] = max(e["last"] or "", r["created_at"] or "")
        e["judged"] += 1
        if r["st"] != "confirmed":
            continue
        os_ = obs.get(r["id"]) or []
        e["reviewed"] += 1
        if any(o["source"] == "batch" for o in os_):
            e["auto"] += 1
        fin = {canon(o["species"]) for o in os_} - {EMPTY_SP}
        if os_ and ai_names(r) != fin:
            e["fixed"] += 1
    rows = sorted(vers.values(), key=lambda e: _ver_key(e["version"]))
    for i, e in enumerate(rows):
        e["date"] = (e["first"] or "")[:10] or None
        e["until"] = None if i == len(rows) - 1 else (rows[i + 1]["first"] or "")[:10]
        e["current"] = i == len(rows) - 1
        e["wrong_rate"] = round(e["fixed"] / e["reviewed"] * 100, 1) if e["reviewed"] else None
        e["auto_rate"] = round(e["auto"] / e["reviewed"] * 100) if e["reviewed"] else None
        del e["first"], e["last"]
    cur, first = (rows[-1], rows[0]) if rows else (None, None)
    trained = conn.execute("SELECT COUNT(DISTINCT video_id) c FROM train_candidates WHERE status='trained'"
                           ).fetchone()["c"]
    classes = 0
    m = conn.execute("SELECT classes_json FROM models WHERE is_active=1 ORDER BY id DESC LIMIT 1").fetchone()
    if m:
        try:
            classes = len([c for c in json.loads(m["classes_json"] or "[]") if c not in ("background",)])
        except Exception:
            pass

    def delta(k):
        if not cur or cur is first or cur[k] is None or first[k] is None:
            return None
        return round(cur[k] - first[k], 1)
    return {"period": period, "current": cur["version"] if cur else FIRST, "versions": rows,
            "tiles": {"wrong_rate": cur["wrong_rate"] if cur else None, "wrong_delta": delta("wrong_rate"),
                      "auto_rate": cur["auto_rate"] if cur else None, "auto_delta": delta("auto_rate"),
                      "trained_videos": trained, "classes": classes}}
