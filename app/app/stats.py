"""S4: 모니터링 통계 — 한 번의 응답으로 도표 · 집계표 · 시간대별 표 · 타일(13~15 화면).

기준(2026-09-24 결정): **조사기록(observations)만** 센다 — 확정되고 취소되지 않은 행. 미검수 · 보류 영상은
나오지 않는다. 빈영상은 집계(표 · 합계 · 타일)에는 넣고 도표 · 시간대별 표에는 그리지 않는다.
네 영역은 같은 조회 범위(기간 · 조사지점 · 종 · 주야)를 따른다.

  row    day · month · season(24절기) · half · year · hour(시간대 2시간, 0927) · site · species · taxon · daynight · confirmer
  col    none · species · taxon · site · daynight · year
  value  videos(영상 수) · individuals(개체수) · species_n(종 수) · daily_mean(일평균 = 영상 수 ÷ 카메라-일) ·
         ratio(영상 비율 %, 0927 — 열마다 그 열 영상 가운데 이 행에 든 비율. 열이 없으면 전체 가운데)
  range  last12m(기본) · last6m · this_year · last_year · all — from · to 가 있으면 그것
  site(=camera) · species · group(all · mammal(기본) · bird · protected) · daynight(all · day · night) ·
  hour(2시간 칸) · taxon(분류군) — 칸을 눌러 좁힐 때(ledger.obs_where)
일평균 분모 = camera_deployments(설치 기간)가 그 칸의 기간 · 카메라와 겹치는 날 수. 설치 기록이 없으면 null.
0927: 종 축은 **세부 종 기준** — 세부 종을 고른 기록은 세부 종 이름, 세부 종을 고르지 않은 상위 분류군(맹금류 · 오리과 …)
기록은 종 축(행 또는 열이 종)에서만 뺀다(타일 · 다른 축 집계에는 그대로). cam_species = 카메라 위치별 영상 수
(세로 카메라 · 가로 세부 종 — 13 화면 아래 표).
"""
import json
from datetime import date, timedelta

from . import codes as C
from .ledger import obs_where, _ints
from .species import EMPTY_SP

ROWS = ("day", "month", "season", "half", "year", "hour", "site", "species", "taxon", "daynight", "confirmer")
COLS = ("none", "species", "taxon", "site", "daynight", "year")
VALUES = ("videos", "individuals", "species_n", "daily_mean", "ratio")
HOUR_KEYS = [f"{h:02d}시" for h in range(0, 24, 2)]
CAM_TOP = 12
RANGES = ("last12m", "last6m", "this_year", "last_year", "all")
TIME_ROWS = ("day", "month", "season", "half", "year")
DEFAULTS = {"row": "month", "col": "species", "value": "videos", "range": "last12m",
            "group": "mammal", "daynight": "all"}
CHART_TOP = 6
OTHERS = "그 외"


class StatsError(ValueError):
    pass


# ---------------------------------------------------------------- 기간
def _month_add(y, m, k):
    i = y * 12 + (m - 1) + k
    return i // 12, i % 12 + 1


def resolve_range(p, today=None):
    """→ (from 'YYYY-MM-DD' | None, to | None)"""
    today = today or date.today()
    f, t = (p.get("from") or "").strip(), (p.get("to") or "").strip()
    if f or t:
        f = f + "-01" if len(f) == 7 else (f + "-01-01" if len(f) == 4 else f)
        if len(t) == 7:
            y, m = int(t[:4]), int(t[5:7])
            ny, nm = _month_add(y, m, 1)
            t = (date(ny, nm, 1) - timedelta(days=1)).isoformat()
        elif len(t) == 4:
            t = t + "-12-31"
        return f or None, t or None
    r = p.get("range") or DEFAULTS["range"]
    if r == "all":
        return None, None
    if r in ("last12m", "last6m"):
        y, m = _month_add(today.year, today.month, -(11 if r == "last12m" else 5))
        return date(y, m, 1).isoformat(), today.isoformat()
    if r == "this_year":
        return f"{today.year}-01-01", today.isoformat()
    if r == "last_year":
        return f"{today.year - 1}-01-01", f"{today.year - 1}-12-31"
    raise StatsError("잘못된 기간")


def season_of(d: str):
    """24절기 기준 계절(근사: 입춘 2/4 · 입하 5/5 · 입추 8/7 · 입동 11/7) → ('2026 봄', 정렬키)"""
    y, md = int(d[:4]), d[5:10]
    b = C.SEASON_BOUNDS            # [("02-04","봄"), ("05-05","여름"), ("08-07","가을"), ("11-07","겨울")]
    if md < b[0][0]:
        return f"{y - 1} 겨울", (y - 1, 3)
    k = max(i for i, (s, _) in enumerate(b) if md >= s)
    return f"{y} {b[k][1]}", (y, k)


def _season_range(y, k):
    b = C.SEASON_BOUNDS
    s = f"{y}-{b[k][0]}"
    if k < 3:
        e = date.fromisoformat(f"{y}-{b[k + 1][0]}") - timedelta(days=1)
    else:
        e = date.fromisoformat(f"{y + 1}-{b[0][0]}") - timedelta(days=1)
    return s, e.isoformat()


def _bucket_range(dim, key):
    """시간 행의 칸 → (시작일, 끝일)"""
    if dim == "day":
        return key, key
    if dim == "month":
        y, m = int(key[:4]), int(key[5:7])
        ny, nm = _month_add(y, m, 1)
        return f"{key}-01", (date(ny, nm, 1) - timedelta(days=1)).isoformat()
    if dim == "year":
        return f"{key}-01-01", f"{key}-12-31"
    if dim == "half":
        y, h = int(key[:4]), key[5:]
        return (f"{y}-01-01", f"{y}-06-30") if h.startswith("상") else (f"{y}-07-01", f"{y}-12-31")
    if dim == "season":
        y, name = int(key[:4]), key[5:]
        k = [n for _, n in C.SEASON_BOUNDS].index(name)
        return _season_range(y, k)
    return None, None


def _time_keys(dim, f, t):
    """기간 안의 모든 칸(빈 달도 도표가 이어지게). 너무 길면 None"""
    if not f or not t:
        return None
    d0, d1 = date.fromisoformat(f), date.fromisoformat(t)
    if dim == "day":
        if (d1 - d0).days > 400:
            return None
        return [(d0 + timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]
    keys, d = [], d0
    while d <= d1:
        k = _key(dim, d.isoformat())
        if k not in keys:
            keys.append(k)
        d += timedelta(days=1 if dim in ("season", "half") else 27)
    if dim == "month":
        k = _key(dim, t)
        if k not in keys:
            keys.append(k)
    return keys


def _key(dim, d):
    if dim == "day":
        return d[:10]
    if dim == "month":
        return d[:7]
    if dim == "year":
        return d[:4]
    if dim == "half":
        return f"{d[:4]} {'상' if int(d[5:7]) <= 6 else '하'}반기"
    if dim == "season":
        return season_of(d)[0]
    return None


# ---------------------------------------------------------------- 집계
def _dim(r, dim, users):
    if dim == "none":
        return "전체"
    if dim in TIME_ROWS:
        return _key(dim, r["shot_date"]) if r["shot_date"] else "날짜 없음"
    if dim == "hour":
        return f"{int(r['shot_time'][:2]) // 2 * 2:02d}시" if r["shot_time"] else "시각 없음"
    if dim == "site":
        return r["site_folder"] or "미지정"
    if dim == "species":
        return r["sp"]
    if dim == "taxon":
        return EMPTY_SP if r["species"] == EMPTY_SP else (r["taxon"] or "기타")
    if dim == "daynight":
        return "야간" if r["is_night"] == 1 else ("주간" if r["is_night"] == 0 else "모름")
    if dim == "confirmer":
        return users.get(r["confirmed_by"]) or "알 수 없음"
    raise StatsError("잘못된 기준")


class _Acc:
    __slots__ = ("vids", "n", "sp", "cams")

    def __init__(self):
        self.vids, self.n, self.sp, self.cams = set(), 0, set(), set()

    def add(self, r):
        self.vids.add(r["video_id"] or -r["id"])
        if r["species"] != EMPTY_SP:
            self.n += r["count"] or 0
            self.sp.add(r["sp"])
        if r["camera_id"]:
            self.cams.add(r["camera_id"])


def _deployments(conn, cams):
    q = "SELECT camera_id, installed_at, retrieved_at, upload_id FROM camera_deployments WHERE installed_at IS NOT NULL"
    a = []
    if cams:
        q += f" AND camera_id IN ({','.join('?' * len(cams))})"; a = list(cams)
    out, grp = [], {}
    for r in conn.execute(q, a):
        d = (r["camera_id"], r["installed_at"][:10], (r["retrieved_at"] or date.today().isoformat())[:10])
        if r["upload_id"] is None:
            out.append(d)
        else:
            grp.setdefault((r["upload_id"], r["camera_id"]), []).append(d[1:])
    # 0927b(사용자 18:36): 한 업로드에 같은 카메라 폴더가 여럿이면(이제 합치지 않고 폴더마다 설치 기간) 겹치는 기간은 하나로 —
    # 전처럼 업로드 × 카메라마다 같은 날을 두 번 세지 않는다(겹치지 않는 기간은 따로 — 2020 · 2021 폴더)
    for (_u, cam), iv in grp.items():
        iv.sort()
        cs, ce = iv[0]
        for s, e in iv[1:]:
            if s <= ce:
                ce = max(ce, e)
            else:
                out.append((cam, cs, ce))
                cs, ce = s, e
        out.append((cam, cs, ce))
    return out


def _exposure(deps, f, t, cams=None):
    """설치 기간이 [f, t] 와 겹치는 카메라-일 합"""
    tot = 0
    for cam, a, b in deps:
        if cams is not None and cam not in cams:
            continue
        s, e = max(a, f) if f else a, min(b, t) if t else b
        if s <= e:
            tot += (date.fromisoformat(e) - date.fromisoformat(s)).days + 1
    return tot


def _value(acc, value, expo=None):
    if acc is None:
        return 0 if value != "daily_mean" else (0.0 if expo else None)
    if value in ("videos", "ratio"):          # ratio 는 영상 수를 센 뒤 series 가 비율로 바꾼다
        return len(acc.vids)
    if value == "individuals":
        return acc.n
    if value == "species_n":
        return len(acc.sp)
    if value == "daily_mean":
        return round(len(acc.vids) / expo, 3) if expo else None
    raise StatsError("잘못된 집계값")


def series(conn, p: dict) -> dict:
    p = {**DEFAULTS, **{k: v for k, v in p.items() if v not in (None, "")}}
    row, col, value = p["row"], p["col"], p["value"]
    if row not in ROWS or col not in COLS or value not in VALUES:
        raise StatsError("잘못된 집계 기준입니다")
    if row == col and row != "none":
        raise StatsError("행과 열이 같습니다")
    f, t = resolve_range(p)
    cams = _ints(p.get("site") or p.get("camera"))
    q = {"from": f, "to": t, "camera": cams, "species": p.get("species"),
         "group": p.get("group"), "daynight": p.get("daynight"), "hour": p.get("hour"), "taxon": p.get("taxon"),
         "include_empty": str(p.get("include_empty", "1")) not in ("0", "false", "False")}
    where, args = obs_where(conn, q)
    raw = conn.execute(
        "SELECT o.id, o.video_id, o.species, o.count, o.shot_date, o.shot_time, o.camera_id, o.site_folder,"
        " o.is_night, o.confirmed_by, o.sub_name, o.species_code,"
        " COALESCE(NULLIF(m.taxon_group,''), NULLIF(o.field,''), m.field) taxon"
        " FROM observations o LEFT JOIN species_master m ON m.name_ko=o.species AND m.is_active=1"
        f" WHERE {where}", args).fetchall()
    # 0927: 종 축 = 세부 종 기준. sp = 세부 종 이름(없으면 종), grp = 세부 종을 고르지 않은 상위 분류군
    groups = _group_names(conn)
    rows = []
    for r in raw:
        d = dict(r)
        d["sp"] = r["sub_name"] or r["species"]
        d["grp"] = not r["sub_name"] and (r["species"] in groups or (r["species_code"] or "") in groups)
        rows.append(d)
    sp_axis = "species" in (row, col)
    users = {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}
    cells, rtot, ctot, tot = {}, {}, {}, _Acc()
    for r in rows:
        tot.add(r)
        if sp_axis and r["grp"]:
            continue                                 # 종 축에서만 뺀다(타일 · 합계 tot 에는 넣음)
        rk, ck = _dim(r, row, users), _dim(r, col, users)
        for k, d in (((rk, ck), cells), (rk, rtot), (ck, ctot)):
            d.setdefault(k, _Acc()).add(r)
    # 행 · 열 순서
    rkeys = list(rtot)
    if row == "hour":
        rkeys = HOUR_KEYS + [k for k in rkeys if k not in HOUR_KEYS]
    elif row in TIME_ROWS:
        full = _time_keys(row, f or min((r["shot_date"] for r in rows if r["shot_date"]), default=None),
                          t or max((r["shot_date"] for r in rows if r["shot_date"]), default=None))
        if full:
            rkeys = full + [k for k in rkeys if k not in full]
        rkeys.sort(key=lambda k: (k == "날짜 없음", season_of(_bucket_range("season", k)[0])[1]
                                  if row == "season" and k != "날짜 없음" else k))
    else:
        rkeys.sort(key=lambda k: (k == EMPTY_SP, -len(rtot[k].vids), k) if row in ("species", "taxon")
                   else (k in ("미지정", "모름", "알 수 없음"), k))
    ckeys = list(ctot)
    if col in ("species", "taxon"):
        ckeys.sort(key=lambda k: (k == EMPTY_SP, -len(ctot[k].vids), k))
    else:
        ckeys.sort(key=lambda k: (k in ("미지정", "모름", "날짜 없음"), k))
    # 일평균 분모 — 설치 기간(camera_deployments)
    deps = _deployments(conn, cams)
    site_ids = {r["site_folder"] or "미지정": r["camera_id"] for r in rows} if "site" in (row, col) else {}
    f0 = f or (min(d[1] for d in deps) if deps else None)
    t0 = t or (max(d[2] for d in deps) if deps else None)

    def expo(rk=None, ck=None):
        if value != "daily_mean":
            return None
        a, b, cs = f0, t0, None
        for dim, k in ((row, rk), (col, ck)):
            if k is None:
                continue
            if dim in TIME_ROWS and k != "날짜 없음":
                s, e = _bucket_range(dim, k)
                a, b = (max(a, s) if a else s), (min(b, e) if b else e)
            elif dim == "site":
                cs = {site_ids.get(k)}
        return _exposure(deps, a, b, cs)

    table = [[_value(cells.get((rk, ck)), value, expo(rk, ck)) for ck in ckeys] for rk in rkeys]
    row_tot = [_value(rtot.get(k), value, expo(rk=k)) for k in rkeys]
    col_tot = [_value(ctot.get(k), value, expo(ck=k)) for k in ckeys]
    all_tot = _value(tot, value, expo())
    if value == "ratio":                     # 0927: 열마다 그 열 영상 가운데 이 행 비율(%) · 행 합계 = 전체 가운데
        pct = lambda a, b: round(a / b * 100, 1) if b else 0
        table = [[pct(table[i][j], col_tot[j]) for j in range(len(ckeys))] for i in range(len(rkeys))]
        n_all = len(set().union(*[a.vids for a in rtot.values()])) if rtot else 0
        row_tot = [pct(v, n_all) for v in row_tot]
        col_tot = [100 if v else 0 for v in col_tot]
        all_tot = 100 if n_all else 0
    out = {
        "params": {**{k: p.get(k) for k in ("row", "col", "value", "range", "group", "daynight", "species",
                                            "hour", "taxon")},
                   "from": f, "to": t, "site": cams},
        "rows": rkeys, "cols": ckeys, "cells": table,
        "row_totals": row_tot,
        "col_totals": col_tot,
        "total": all_tot,
        "has_empty_col": EMPTY_SP in ckeys,
        "exposure_days": _exposure(deps, f0, t0) if deps else None,
    }
    # 도표: 빈영상 빼고 상위 6 + 그 외
    animal = [k for k in ckeys if k != EMPTY_SP]
    top, rest = animal[:CHART_TOP], animal[CHART_TOP:]
    ser = [{"name": k, "values": [table[i][ckeys.index(k)] for i in range(len(rkeys))]} for k in top]
    if rest and value == "ratio":             # 그 외 = 묶은 영상 가운데 행 비율
        vals = []
        tot_rest = set()
        for k in rest:
            if ctot.get(k):
                tot_rest |= ctot[k].vids
        for rk in rkeys:
            s = set()
            for k in rest:
                a = cells.get((rk, k))
                if a:
                    s |= a.vids
            vals.append(round(len(s) / len(tot_rest) * 100, 1) if tot_rest else 0)
        ser.append({"name": OTHERS, "values": vals, "members": rest})
    elif rest:
        vals = []
        for rk in rkeys:
            acc = _Acc()
            for k in rest:
                a = cells.get((rk, k))
                if a:
                    acc.vids |= a.vids; acc.n += a.n; acc.sp |= a.sp
            vals.append(_value(acc, value, expo(rk)))
        ser.append({"name": OTHERS, "values": vals, "members": rest})
    out["chart"] = {"x": rkeys, "series": ser, "kind": "line" if row in TIME_ROWS or row == "hour" else "bar"}
    # 시간대별: 열 항목 × 2시간 12칸(빈영상 제외, 영상 수)
    bins = [f"{h:02d}" for h in range(0, 24, 2)]
    hm = {}
    for r in rows:
        if r["species"] == EMPTY_SP or not r["shot_time"] or (col == "species" and r["grp"]):
            continue
        k = _dim(r, col, users) if col != "none" else "전체"
        hm.setdefault(k, [set() for _ in bins])[int(r["shot_time"][:2]) // 2].add(r["video_id"] or -r["id"])
    order = [k for k in ckeys if k in hm] if col != "none" else list(hm)
    out["hours"] = {"bins": bins, "rows": [{"name": k, "values": [len(s) for s in hm[k]],
                                             "total": len(set().union(*hm[k]))} for k in order]}
    # 0927 #18: 카메라 위치별 영상 수 — 세로 카메라 · 가로 세부 종(많은 순 CAM_TOP, 미동정 상위 분류군 · 빈영상 빼고)
    # 0928(사용자 #23): cam_group(포유류 · 조류 · 전체 종)을 주면 이 표만 그 종 구분으로(다른 조건은 그대로)
    cam_rows = rows
    cg = str(p.get("cam_group") or "").strip()
    if cg in ("mammal", "bird", "all") and cg != (p.get("group") or "all") and not p.get("species"):
        cw, ca = obs_where(conn, {**q, "group": cg})
        cam_rows = []
        for r in conn.execute(
                "SELECT o.id, o.video_id, o.species, o.site_folder, o.sub_name, o.species_code"
                f" FROM observations o WHERE {cw}", ca).fetchall():
            d = dict(r)
            d["sp"] = r["sub_name"] or r["species"]
            d["grp"] = not r["sub_name"] and (r["species"] in groups or (r["species_code"] or "") in groups)
            cam_rows.append(d)
    cs, cam_order = {}, []
    for r in cam_rows:
        if r["species"] == EMPTY_SP or r["grp"]:
            continue
        cam = r["site_folder"] or "미지정"
        if cam not in cs:
            cs[cam] = {}; cam_order.append(cam)
        cs[cam].setdefault(r["sp"], set()).add(r["video_id"] or -r["id"])
    sp_n = {}
    for cam in cs:
        for sp, v in cs[cam].items():
            sp_n[sp] = sp_n.get(sp, 0) + len(v)
    cam_cols = sorted(sp_n, key=lambda k: (-sp_n[k], k))[:CAM_TOP]
    cam_order.sort(key=lambda k: (k == "미지정", k))
    out["cam_species"] = {"cols": cam_cols, "rows": [
        {"name": cam, "values": [len(cs[cam].get(sp, ())) for sp in cam_cols],
         "total": len(set().union(*cs[cam].values())) if cs[cam] else 0} for cam in cam_order]}
    # 타일
    an = [r for r in rows if r["species"] != EMPTY_SP]
    known = {r["video_id"]: r["is_night"] for r in an if r["is_night"] is not None}
    idf = {r["species"] for r in an if not r["grp"]}      # 세부 종까지 동정된 기록이 있는 종(상위 분류군 이름 포함)
    sp_all = {r["sp"] for r in an if not r["grp"]} | {r["sp"] for r in an if r["grp"] and r["species"] not in idf}
    out["tiles"] = {"videos": len(tot.vids), "individuals": tot.n,
                    "species_n": len(sp_all),
                    "cameras": len(tot.cams),
                    "night_ratio": round(100 * sum(1 for v in known.values() if v == 1) / len(known))
                    if known else None}
    return out


def _group_names(conn):
    """세부 종을 고를 수 있는 상위 분류군의 이름 · 코드(ksl.SUB_SCOPE)"""
    from .ksl import SUB_SCOPE
    out = set(SUB_SCOPE)
    for r in conn.execute("SELECT name_ko, code FROM species_master"):
        if r["code"] in SUB_SCOPE:
            out.add(r["name_ko"])
    return out


# ---------------------------------------------------------------- 자주 보는 통계
DEFAULT_PRESETS = [   # 목업 13 화면 [자주 보는 통계] 이름 그대로
    ("월별 종 추이", {"range": "last12m", "row": "month", "col": "species", "value": "videos", "group": "mammal"}),
    ("계절별 개체수", {"range": "last12m", "row": "season", "col": "species", "value": "individuals",
                 "group": "mammal"}),
    ("시간대별 영상 수", {"range": "last12m", "row": "hour", "col": "species", "value": "ratio",
                  "group": "mammal"}),     # 0927: 「조사지점별 종 현황」 자리 — 선 도표, 세로축 = 그 시간대 영상 비율
    ("야간 관측", {"range": "last12m", "row": "month", "col": "species", "value": "videos", "group": "mammal",
               "daynight": "night"}),
    ("법정보호종 연도별", {"range": "all", "row": "year", "col": "species", "value": "videos",
                   "group": "protected"}),
]
PRESET_KEYS = ("row", "col", "value", "range", "from", "to", "site", "species", "group", "daynight",
               "include_empty", "hour", "taxon")


def seed_presets(conn, now_fn):
    """공용 기본 템플릿(user_id NULL) — 하나도 없을 때만. 0927: 기본 템플릿 「조사지점별 종 현황」 → 「시간대별 영상 수」
    (이름 · 조건이 처음 그대로인 행만 바꾼다 — 사람이 고친 템플릿은 그대로)"""
    old = conn.execute("SELECT id, params FROM stat_presets WHERE user_id IS NULL AND name='조사지점별 종 현황'").fetchone()
    if old:
        try:
            pp = json.loads(old["params"] or "{}")
        except Exception:
            pp = {}
        if pp.get("row") == "site" and pp.get("col") == "species":
            name, params = DEFAULT_PRESETS[2]
            conn.execute("UPDATE stat_presets SET name=?, params=?, updated_at=? WHERE id=?",
                         (name, json.dumps(params, ensure_ascii=False), now_fn(), old["id"]))
            conn.commit()
    if conn.execute("SELECT 1 FROM stat_presets WHERE user_id IS NULL").fetchone():
        return
    for i, (name, params) in enumerate(DEFAULT_PRESETS):
        conn.execute("INSERT INTO stat_presets(user_id, name, params, is_default, sort_order, created_at, updated_at)"
                     " VALUES(NULL,?,?,?,?,?,?)", (name, json.dumps(params, ensure_ascii=False),
                                                    1 if i == 0 else 0, i, now_fn(), now_fn()))
    conn.commit()


def clean_params(params) -> dict:
    if not isinstance(params, dict):
        raise StatsError("params 형식이 잘못되었습니다")
    p = {k: params[k] for k in PRESET_KEYS if k in params and params[k] not in (None, "")}
    q = {**DEFAULTS, **p}
    if q["row"] not in ROWS or q["col"] not in COLS or q["value"] not in VALUES or \
            (q.get("range") and q["range"] not in RANGES):
        raise StatsError("잘못된 집계 기준입니다")
    return p
