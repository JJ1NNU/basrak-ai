"""S4: 마이페이지 작업 실적(19 · P-4 · P-5 · P-7) — change_log(actor, at) · observations.confirmed_by ·
hold_requests.requested_by 에서 계산한다.

작업 세션(가안): 내 동작 사이가 codes.SESSION_GAP_MIN(30분)보다 벌어지면 새 세션. 세션 시간 = 첫 동작 ~ 마지막
동작 + 1분. 시간당 처리 = 검수한 영상 ÷ 작업 시간. 되돌린 동작은 세지 않는다.
"""
from datetime import datetime, timedelta

from . import codes as C
from .ledger import cam_label

_ACTS = "(entity='video' OR (entity='observation' AND field='verify') OR entity='detection'" \
        " OR (entity='hold' AND field='edit') OR (entity='shot' AND field='video'))"


def _since(period):
    today = datetime.now().date()
    if period == "year":
        return f"{today.year}-01-01"
    if period == "3m":
        m = today.month - 3
        y = today.year + (m - 1) // 12
        m = (m - 1) % 12 + 1
        return f"{y}-{m:02d}-01"
    return None


def activity(conn, uid, period="all") -> dict:
    since = _since(period)
    w, a = [f"actor=?", "undone_at IS NULL", _ACTS], [uid]
    if since:
        w.append("at>=?"); a.append(since)
    rows = conn.execute(f"SELECT at, video_id, entity, field, after FROM change_log WHERE {' AND '.join(w)}"
                        " ORDER BY at", a).fetchall()
    sessions, cur = [], None
    gap = timedelta(minutes=C.SESSION_GAP_MIN)
    for r in rows:
        try:
            t = datetime.fromisoformat(r["at"])
        except (TypeError, ValueError):
            continue
        if cur is None or t - cur["end"] > gap:
            cur = {"start": t, "end": t, "videos": set(), "rows": []}
            sessions.append(cur)
        cur["end"] = t
        if r["video_id"]:
            cur["videos"].add(r["video_id"])
        cur["rows"].append(r)
    names = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}
    out_s, total_min, all_v = [], 0, set()
    for s in sessions:
        mins = int((s["end"] - s["start"]).total_seconds() // 60) + 1
        total_min += mins
        all_v |= s["videos"]
        vs = sorted(s["videos"])
        info = []
        for i in range(0, len(vs), 500):
            ch = vs[i:i + 500]
            info += conn.execute(f"SELECT id, camera_id, shot_at, COALESCE(status,'pending') st FROM videos"
                                 f" WHERE id IN ({','.join('?' * len(ch))})", ch).fetchall()
        shots = sorted(r["shot_at"][:10] for r in info if r["shot_at"])
        months = sorted({d[:7] for d in shots})
        cams = sorted({r["camera_id"] for r in info if r["camera_id"]})
        mlabel = ""
        if months:
            ms = [int(m[5:7]) for m in months]
            mlabel = f"{ms[0]}월" if len(ms) == 1 else f"{ms[0]}~{ms[-1]}월"
            mlabel += " 촬영분"
        label = " · ".join(x for x in (mlabel, cam_label([names.get(c) for c in cams])) if x) or "검수"
        out_s.append({"label": label, "date": s["start"].date().isoformat(),
                      "start": s["start"].strftime("%H:%M"), "end": s["end"].strftime("%H:%M"), "minutes": mins,
                      "videos": len(vs), "confirmed": sum(1 for r in info if r["st"] == "confirmed"),
                      "hold": sum(1 for r in info if r["st"] == "hold"),
                      "per_hour": round(len(vs) / (mins / 60)) if mins else None,
                      "filter": {"from": shots[0] if shots else None, "to": shots[-1] if shots else None,
                                 "camera": cams}})
    ow, oa = "confirmed_by=? AND retracted_at IS NULL", [uid]
    hw, ha = "requested_by=?", [uid]
    if since:
        ow += " AND confirmed_at>=?"; oa.append(since)
        hw += " AND requested_at>=?"; ha.append(since)
    obs = conn.execute(f"SELECT COUNT(*) c FROM observations WHERE {ow} AND species!='빈영상'", oa).fetchone()["c"]
    h = conn.execute(f"SELECT COUNT(*) n, SUM(resolved_at IS NULL) o FROM hold_requests WHERE {hw}", ha).fetchone()
    monthly = {}
    for s in sessions:
        k = s["start"].strftime("%Y-%m")
        monthly.setdefault(k, set()).update(s["videos"])
    return {"period": period or "all",
            "tiles": {"reviewed": len(all_v), "obs_rows": obs, "holds": h["n"] or 0, "holds_open": h["o"] or 0,
                      "per_hour": round(len(all_v) / (total_min / 60)) if total_min else None,
                      "work_minutes": total_min},
            "sessions": list(reversed(out_s))[:30],
            "monthly_reviewed": [{"month": k, "count": len(v)} for k, v in sorted(monthly.items())][-12:]}
