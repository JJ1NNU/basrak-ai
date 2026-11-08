"""S5e: 01 홈(모든 계정) — 한 번의 응답(GET /api/home).

  resume     [이어서 검수](H-1) — 마지막으로 보던 영상 + 범위 「2026년 8~9월 · 641편 중 412편」.
             범위 = 미검수 · 보류가 남은 촬영 달의 처음~끝, 그 안의 전체 · 검수한 편수
  tiles      남은 미검수(= 자동 처리 가능 + 직접 검수, H-7) · 보류함(H-8) · 누적 관측 영상 수(확정, H-4) ·
             전체 관측 종(확정 기록의 종 수, H-5)
  prot       법정보호종이 찍힌 것 같은 미검수 영상 — 등급 높은 순 5편 + 전체 수(H-12 · H-13)
  charts     6개월 도표 2개(H-25 · H-26 · H-32 · H-33) — 조사기록(확정분) 월 × 종 영상 수, 점마다 카메라별.
             달 = 확정 90% 넘은 마지막 촬영 달까지 6개월(없으면 기록이 있는 마지막 달).
             all = 상위 6종 + 「그 외 N종」, prot = 법정보호종 전부. 빈영상은 그리지 않는다
"""
from . import lists, rules
from . import codes as C
from .ledger import prot_sql
from .species import EMPTY_SP

TOP = 6


def _month_add(ym, k):
    y, m = int(ym[:4]), int(ym[5:7])
    i = y * 12 + (m - 1) + k
    return f"{i // 12}-{i % 12 + 1:02d}"


def _months(conn):
    rows = conn.execute("SELECT substr(shot_at,1,7) m, COUNT(*) n, SUM(status='confirmed') c FROM videos"
                        " WHERE shot_at IS NOT NULL GROUP BY m ORDER BY m").fetchall()
    good = [r["m"] for r in rows if r["n"] and (r["c"] or 0) / r["n"] >= 0.9]
    last = good[-1] if good else None
    if not last:
        r = conn.execute("SELECT MAX(substr(shot_date,1,7)) m FROM observations WHERE retracted_at IS NULL"
                         " AND shot_date IS NOT NULL").fetchone()
        last = r["m"] if r and r["m"] else None
    if not last:
        return []
    return [_month_add(last, k) for k in range(-5, 1)]


def _chart(conn, months, prot_only):
    if not months:
        return {"series": [], "others": None}
    w = ["o.retracted_at IS NULL", "o.species != ?", "substr(o.shot_date,1,7) BETWEEN ? AND ?"]
    a = [EMPTY_SP, months[0], months[-1]]
    if prot_only:
        ps, pa = prot_sql(conn)
        w.append(ps); a += pa
    per = {}          # 종 → 달 → 카메라 → 영상 set
    for r in conn.execute("SELECT o.video_id, COALESCE(NULLIF(o.sub_name,''), o.species) sp, o.species grp,"
                          " substr(o.shot_date,1,7) m, COALESCE(o.site_folder,'미지정') cam FROM observations o"
                          f" WHERE {' AND '.join(w)}", a):
        name = r["sp"] if prot_only else r["grp"]          # 전체 도표 = 상위 분류군 축, 보호종 도표 = 세부 종
        per.setdefault(name, {}).setdefault(r["m"], {}).setdefault(r["cam"], set()).add(r["video_id"])

    def total(sp):
        return sum(len(set().union(*d.values())) for d in per[sp].values())
    order = sorted(per, key=lambda s: (-total(s), s))
    top = order if prot_only else order[:TOP]
    rest = [] if prot_only else order[TOP:]

    def line(names):
        vals, cams = [], []
        for m in months:
            by_cam = {}
            for s in names:
                for cam, vs in per[s].get(m, {}).items():
                    by_cam.setdefault(cam, set()).update(vs)
            vs_all = set().union(*by_cam.values()) if by_cam else set()
            vals.append(len(vs_all))
            cams.append({c: len(v) for c, v in sorted(by_cam.items())})
        return vals, cams
    series = []
    for s in top:
        v, c = line([s])
        series.append({"species": s, "values": v, "cams": c})
    others = None
    if rest:
        v, c = line(rest)
        others = {"n": len(rest), "values": v, "cams": c, "species": rest}
    return {"series": series, "others": others}


def _resume(conn, user):
    ws = lists.work_summary(conn, user)
    last = ws.get("last") or {}
    r = conn.execute("SELECT MIN(substr(shot_at,1,7)) a, MAX(substr(shot_at,1,7)) b FROM videos"
                     " WHERE (status IS NULL OR status IN ('pending','hold')) AND shot_at IS NOT NULL").fetchone()
    out = {"video_id": last.get("video_id"), "ctx": last.get("ctx"), "from": None, "to": None,
           "total": 0, "reviewed": 0, "label": None}
    if r and r["a"]:
        a, b = r["a"], r["b"]
        t = conn.execute("SELECT COUNT(*) n, SUM(status IN ('confirmed','hold')) d FROM videos"
                         " WHERE substr(shot_at,1,7) BETWEEN ? AND ?", (a, b)).fetchone()
        lab = f"{a[:4]}년 {int(a[5:7])}월" if a == b else (
            f"{a[:4]}년 {int(a[5:7])}~{int(b[5:7])}월" if a[:4] == b[:4] else
            f"{a[:4]}년 {int(a[5:7])}월 ~ {b[:4]}년 {int(b[5:7])}월")
        out.update({"from": a, "to": b, "total": t["n"] or 0, "reviewed": t["d"] or 0, "label": lab})
    return ws, out


def summary(conn, user) -> dict:
    ws, resume = _resume(conn, user)
    sp = conn.execute("SELECT COUNT(DISTINCT species) c FROM observations WHERE retracted_at IS NULL"
                      " AND species != ?", (EMPTY_SP,)).fetchone()["c"]
    ds = lists.video_rows(conn, {"status": "pending", "protected": True})
    ds = [d for d in ds if d["r"]["status"] == "pending"]
    ds.sort(key=lists.SORTS["grade"])
    ctx = rules.context(conn)
    prot = ctx["prot"]
    cams = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}
    items = []
    for d in ds[:5]:
        r = d["r"]
        pn = sorted((n for n in d["names"] if n in prot), key=lambda n: C.GRADE_RANK.get(prot[n], 9))
        name = pn[0] if pn else d["ai"]
        conf = r["confidence"] if name == d["ai"] else None
        items.append({"id": r["id"], "species": name, "grade": prot.get(name), "conf": conf,
                      "camera": cams.get(r["camera_id"]), "shot_at": r["shot_at"], "filename": r["filename"]})
    months = _months(conn)
    return {"resume": resume,
            "tiles": {"pending": ws["pending"], "auto": ws["auto"], "direct": ws["direct"], "hold": ws["hold"],
                      "confirmed": ws["confirmed"], "species": sp},
            "prot": {"total": len(ds), "items": items},
            "months": months,
            "charts": {"all": _chart(conn, months, False), "prot": _chart(conn, months, True)}}
