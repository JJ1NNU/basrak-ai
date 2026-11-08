"""0926: 국가 표준 종목록(국가생물종목록, 국립생물자원관) — 세부 종 동정 · 종 검색 · 보호 등급.

- 원천: 생물다양성법 제10조에 따라 국립생물자원관이 해마다 발표하는 국가생물종목록 엑셀.
  앱에 넣은 판 = app/data/ksl_2025.txt(2025 v1.0 의 조류 · 포유류, 포유류는 고래목 제외).
  새 판은 설정 › 종 목록 [새 판 불러오기](POST /api/ksl/import, 승인자)로 엑셀을 올린다.
- 보호 등급: 멸종위기 등급(I · II) · 천연기념물 — 국가생물종 API(egspcsGrdNo · ntmYn) 값에
  법정 목록(환경부 멸종위기 야생생물 · 국가유산청 천연기념물)과 대조한 FIX 를 덮는다.
  엑셀에는 등급이 없으므로 새 판을 불러와도 같은 KTSN 의 등급은 그대로 둔다.
- 아종: 같은 종(속 + 종소명) 행이 목록에 있으면 parent_ktsn 으로 이어 위계를 보인다.
- 세부 종을 고를 수 있는 상위 분류군 = SUB_SCOPE(모델 클래스 코드 기준 — 종 이름을 바꿔도 따라감).
"""
import io, logging
from pathlib import Path

from .db import now

log = logging.getLogger("camtrap.ksl")

DATA = Path(__file__).parent / "data" / "ksl_2025.txt"
VERSION = "국가생물종목록 2025 v1.0"
SOURCE = "국립생물자원관 · 2026-05-04 게시"
PREFIX = "120000"

# 국가생물종 API 값이 법정 목록과 다른 것(2026-09-26 대조)
FIX = {
    "120000528834": {"grade": "II", "why": "항라머리검독수리 — 멸종위기 II급인데 누락된 점 수정"},
    "120000528817": {"grade": "I", "why": "넓적부리도요 — 멸종위기 I급인데 누락된 점 수정"},
    "120000528808": {"grade": "II", "why": "고대갈매기 — 멸종위기 II급인데 누락된 점 수정"},
    "120000528810": {"grade": "II", "why": "검은머리갈매기 — 멸종위기 II급인데 누락된 점 수정"},
    "120000528812": {"grade": "II", "why": "쇠제비갈매기 — 멸종위기 II급인데 누락된 점 수정"},
    "120000528844": {"grade": "II", "why": "시베리아흰두루미 — 멸종위기 II급인데 누락된 점 수정"},
    "120000212858": {"natmon": 1, "why": "반달가슴곰 — 천연기념물인데 누락된 점 수정"},
    "120000212947": {"natmon": 1, "why": "하늘다람쥐 — 천연기념물인데 누락된 점 수정"},
    "120000053323": {"natmon": 1, "why": "물범(점박이물범) — 천연기념물인데 누락된 점 수정"},
}

# 세부 종을 고를 수 있는 상위 분류군 — 모델 클래스 코드 → 표준 목록 범위
SUB_SCOPE = {
    "raptor":         {"fams": ["수리과", "매과", "올빼미과", "가면올빼미과"],
                       "note": "매목(수리과 · 매과) + 올빼미목(올빼미과 · 가면올빼미과)"},
    "duck":           {"fams": ["오리과"], "note": "기러기목 오리과(기러기 · 고니 포함)"},
    "heron_egret":    {"fams": ["백로과"], "note": "황새목 백로과"},
    "woodpecker":     {"fams": ["딱다구리과"], "note": "딱다구리목 딱다구리과"},
    "small_songbird": {"ord": "참새목", "note": "참새목 전체(중대형 산새 포함)"},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS ksl_species (
    ktsn        TEXT PRIMARY KEY,      -- 12자리
    name_ko     TEXT NOT NULL,
    sci_name    TEXT NOT NULL,
    cls         TEXT NOT NULL,         -- 조류 · 포유류
    ord_ko      TEXT, fam_ko TEXT, fam_lat TEXT,
    is_ssp      INTEGER DEFAULT 0,     -- 아종 행
    parent_ktsn TEXT,                  -- 아종이면 같은 종 행(없으면 NULL)
    grade       TEXT DEFAULT '해당없음',  -- 멸종위기 등급 I · II · 해당없음
    natmon      INTEGER DEFAULT 0,     -- 천연기념물
    fixed       TEXT,                  -- 보정 근거(FIX)
    seq         INTEGER,               -- 목록 순서(분류 순)
    ver         TEXT
);
CREATE INDEX IF NOT EXISTS idx_ksl_name ON ksl_species(name_ko);
CREATE INDEX IF NOT EXISTS idx_ksl_fam ON ksl_species(fam_ko);
CREATE TABLE IF NOT EXISTS ksl_meta (key TEXT PRIMARY KEY, value TEXT);
-- 0928(사용자 #15): 세부 종 창에서 고를 때마다 +1(계정마다) — 「자주 고른 종」이 확정 전에도 · 껐다 켜도 쌓인다
CREATE TABLE IF NOT EXISTS ksl_picks (
    user_id  INTEGER NOT NULL,
    code     TEXT NOT NULL,            -- 상위 분류군 모델 코드(SUB_SCOPE)
    ktsn     TEXT NOT NULL,
    n        INTEGER DEFAULT 0,
    last_at  TEXT,
    PRIMARY KEY (user_id, code, ktsn)
);
"""


def _bin(sci):
    return " ".join((sci or "").split()[:2])


def _rows_from_txt(text):
    out = []
    for line in text.splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        head, body = line.split("=", 1)
        cls, ordk, fam, famlat = head.split(":")
        for s in body.split(";"):
            ssp = s.startswith("~")
            p = s.lstrip("~").split(",")
            if len(p) < 3 or not p[2]:
                continue
            fl = p[3] if len(p) > 3 else ""
            out.append({"ktsn": PREFIX + p[0], "name_ko": p[2], "sci_name": p[1],
                        "cls": "포유류" if cls == "M" else "조류", "ord_ko": ordk, "fam_ko": fam,
                        "fam_lat": famlat, "is_ssp": 1 if ssp else 0,
                        "grade": "I" if "1" in fl else "II" if "2" in fl else "해당없음",
                        "natmon": 1 if "N" in fl else 0})
    return out


def _link_and_fix(rows, ver):
    sp = {}
    for r in rows:
        if not r["is_ssp"]:
            sp.setdefault(_bin(r["sci_name"]), r["ktsn"])
    for i, r in enumerate(rows):
        r["parent_ktsn"] = sp.get(_bin(r["sci_name"])) if r["is_ssp"] else None
        f = FIX.get(r["ktsn"])
        r["fixed"] = f["why"] if f else None
        if f:
            r["grade"] = f.get("grade", r["grade"])
            r["natmon"] = f.get("natmon", r["natmon"])
        r["seq"] = i
        r["ver"] = ver
    return rows


def _write(conn, rows):
    cols = ["ktsn", "name_ko", "sci_name", "cls", "ord_ko", "fam_ko", "fam_lat", "is_ssp",
            "parent_ktsn", "grade", "natmon", "fixed", "seq", "ver"]
    conn.execute("DELETE FROM ksl_species")
    conn.executemany(f"INSERT INTO ksl_species({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                     [tuple(r[c] for c in cols) for r in rows])


def init(conn):
    """init_db() 가 부른다 — 표가 비어 있으면 앱에 든 판을 넣는다"""
    conn.executescript(SCHEMA)
    n = conn.execute("SELECT COUNT(*) c FROM ksl_species").fetchone()["c"]
    if n == 0 and DATA.exists():
        _write(conn, _link_and_fix(_rows_from_txt(DATA.read_text(encoding="utf-8")), VERSION))
        _set_meta(conn, VERSION, SOURCE, None)
        conn.commit()


def _set_meta(conn, ver, src, by):
    for k, v in (("ver", ver), ("source", src), ("loaded_at", now()), ("loaded_by", by)):
        conn.execute("INSERT OR REPLACE INTO ksl_meta(key,value) VALUES(?,?)", (k, None if v is None else str(v)))


def meta(conn):
    m = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM ksl_meta")} or {"ver": VERSION, "source": SOURCE}
    c = {r["cls"]: r["n"] for r in conn.execute(
        "SELECT cls, COUNT(*) n FROM ksl_species GROUP BY cls")}          # 목록 행 수(아종 포함, 포유류는 고래목 제외)
    return {**m, "birds": c.get("조류", 0), "mammals": c.get("포유류", 0),
            "fixes": [{"ktsn": k, "why": v["why"]} for k, v in FIX.items()]}


def _out(r, parents=None):
    d = dict(r)
    d["protected"] = d["grade"] in ("I", "II") or bool(d["natmon"])
    if parents is not None and d.get("parent_ktsn"):
        p = parents.get(d["parent_ktsn"])
        d["parent_name"] = p["name_ko"] if p else None
    return d


def get(conn, ktsn):
    if not ktsn:
        return None
    r = conn.execute("SELECT * FROM ksl_species WHERE ktsn=?", (str(ktsn),)).fetchone()
    return _out(r) if r else None


def by_name(conn, name):
    """종명 → 표준 목록 행(종 행 우선)"""
    r = conn.execute("SELECT * FROM ksl_species WHERE name_ko=? ORDER BY is_ssp, seq LIMIT 1", (name,)).fetchone()
    return _out(r) if r else None


CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"


def cho(s):
    o = []
    for ch in s or "":
        c = ord(ch) - 0xAC00
        o.append(CHO[c // 588] if 0 <= c < 11172 else ch)
    return "".join(o)


# 0929(사용자 01:42): 초성 검색 — 한글 자판이 ㄱ + ㅅ 을 겹자음 「ㄳ」으로 묶어 찾지 못했다 → 낱자음으로 풀어서 찾는다
SPLIT = {"ㄳ": "ㄱㅅ", "ㄵ": "ㄴㅈ", "ㄶ": "ㄴㅎ", "ㄺ": "ㄹㄱ", "ㄻ": "ㄹㅁ", "ㄼ": "ㄹㅂ", "ㄽ": "ㄹㅅ", "ㄾ": "ㄹㅌ",
         "ㄿ": "ㄹㅍ", "ㅀ": "ㄹㅎ", "ㅄ": "ㅂㅅ"}


def unjam(q):
    return "".join(SPLIT.get(ch, ch) for ch in q or "")


def _match(r, q):
    if not q:
        return True
    q = unjam(q.strip().lower())
    if q and all("ㄱ" <= ch <= "ㅎ" for ch in q):
        return q in cho(r["name_ko"])
    return q in r["name_ko"] or q in r["sci_name"].lower() or q in (r["fam_ko"] or "")


def search(conn, q, cls=None, limit=40):
    """GET /api/ksl/search — 국명 · 학명 · 초성 · 과 이름. 종 행 먼저, 이름이 q 로 시작하는 것 먼저"""
    q = unjam((q or "").strip())
    if not q:
        return []
    rows = conn.execute("SELECT * FROM ksl_species" + (" WHERE cls=?" if cls else "") + " ORDER BY seq",
                        (cls,) if cls else ()).fetchall()
    parents = {r["ktsn"]: r for r in rows}
    hits = [r for r in rows if _match(r, q)]
    ch = bool(q) and all("ㄱ" <= c <= "ㅎ" for c in q)
    key = (lambda n: cho(n)) if ch else (lambda n: n)
    hits.sort(key=lambda r: (key(r["name_ko"]) != q, not key(r["name_ko"]).startswith(q), r["is_ssp"],
                             len(r["name_ko"]), r["seq"]))
    return [_out(r, parents) for r in hits[:max(1, min(int(limit or 40), 200))]]


def free_used(conn) -> list:
    """0929(사용자 01:41): 종 칸 「기타 (직접 입력)」 첫 화면 — 그동안 기타로 쓴 이름(표준 목록에서 고른 것 · 직접 적은 것 모두).
    = 확정 조사기록(취소 안 된 줄)과 사람이 고친 · 그린 박스(지우지 않은 것)에 쓰인 이름 중 종 목록(쓰는 종)에 없는 이름.
    n = 그 이름이 쓰인 영상 수(많은 순). 표준 목록에 같은 국명이 있으면 학명 · 분류 · 등급을 붙인다"""
    from .species import canon, EMPTY_SP, KOR
    listed = {r["name_ko"] for r in conn.execute("SELECT name_ko FROM species_master WHERE is_active=1")}
    skip = listed | {EMPTY_SP, KOR["background"], KOR["heron_reflection"], "", None}
    cnt = {}
    for r in conn.execute("SELECT name, video_id FROM (SELECT species name, video_id FROM observations WHERE retracted_at IS NULL"
                          " UNION SELECT final_cls name, video_id FROM detections WHERE final_cls IS NOT NULL AND deleted_at IS NULL)"
                          " WHERE video_id IS NOT NULL"):
        n = canon(r["name"])
        if n in skip:
            continue
        cnt.setdefault(n, set()).add(r["video_id"])
    out = []
    for n, vs in sorted(cnt.items(), key=lambda x: (-len(x[1]), x[0])):
        k = conn.execute("SELECT * FROM ksl_species WHERE name_ko=? ORDER BY is_ssp, seq LIMIT 1", (n,)).fetchone()
        d = {"name_ko": n, "n": len(vs), "free": k is None}
        if k:
            d.update(sci_name=k["sci_name"], cls=k["cls"], fam_ko=k["fam_ko"], grade=k["grade"], natmon=k["natmon"])
        out.append(d)
    return out


def scope_of(conn, species):
    """종명(또는 모델 코드) → 세부 종 범위. 없으면 None"""
    r = conn.execute("SELECT code FROM species_master WHERE name_ko=? OR code=? ORDER BY is_active DESC LIMIT 1",
                     (species, species)).fetchone()
    code = r["code"] if r else species
    return code if code in SUB_SCOPE else None


FREQ_N = 8


def _freq(conn, sql, args, uid):
    """자주 고른 — 이 계정이 확정한 기록에서 많은 순. 이 계정 기록이 없으면 모두의 기록에서(0927 #10)"""
    if uid:
        rows = conn.execute(sql.replace("{who}", " AND confirmed_by=?"), (*args, uid, FREQ_N)).fetchall()
        if rows:
            return rows
    return conn.execute(sql.replace("{who}", ""), (*args, FREQ_N)).fetchall()


def freq_species(conn, uid=None):
    """종 창 맨 위 「자주 고른 종」 — [{species, n}] (빈영상 · 배경 빼고)"""
    rows = _freq(conn, "SELECT species, COUNT(*) n FROM observations WHERE retracted_at IS NULL"
                       " AND species NOT IN ('빈영상','배경'){who} GROUP BY species ORDER BY n DESC, species LIMIT ?", (), uid)
    return [{"species": r["species"], "n": r["n"]} for r in rows]


def sub_list(conn, species, uid=None):
    """GET /api/ksl/sub — 상위 분류군의 세부 종(과 순서 · 목록 순서, 아종은 종 바로 아래) + 자주 고른 세부 종"""
    code = scope_of(conn, species)
    if not code:
        return None
    sc = SUB_SCOPE[code]
    if sc.get("ord"):
        rows = conn.execute("SELECT * FROM ksl_species WHERE cls='조류' AND ord_ko=? ORDER BY seq", (sc["ord"],)).fetchall()
    else:
        q = ",".join("?" * len(sc["fams"]))
        rows = conn.execute(f"SELECT * FROM ksl_species WHERE cls='조류' AND fam_ko IN ({q}) ORDER BY seq",
                            sc["fams"]).fetchall()
        rank = {f: i for i, f in enumerate(sc["fams"])}
        rows = sorted(rows, key=lambda r: (rank.get(r["fam_ko"], 99), r["seq"]))
    parents = {r["ktsn"]: r for r in rows}
    ordered, kids = [], {}
    for r in rows:
        if r["is_ssp"] and r["parent_ktsn"] in parents:
            kids.setdefault(r["parent_ktsn"], []).append(r)
    for r in rows:
        if r["is_ssp"] and r["parent_ktsn"] in parents:
            continue
        ordered.append(_out(r, parents))
        for k in kids.get(r["ktsn"], []):
            ordered.append(_out(k, parents))
    name = conn.execute("SELECT name_ko FROM species_master WHERE code=?", (code,)).fetchone()
    freq = picks_of(conn, uid, code) or _freq(
        conn, "SELECT sub_ktsn, sub_name, COUNT(*) n FROM observations WHERE retracted_at IS NULL"
              " AND sub_ktsn IS NOT NULL AND sub_ktsn!='' AND species_code=?{who}"
              " GROUP BY sub_ktsn ORDER BY n DESC, sub_name LIMIT ?", (code,), uid)
    return {"species": name["name_ko"] if name else species, "code": code, "note": sc["note"],
            "count": sum(1 for r in ordered if not r["is_ssp"]),
            "protected": sum(1 for r in ordered if not r["is_ssp"] and r["protected"]),
            "freq": [{"ktsn": f["sub_ktsn"], "name_ko": f["sub_name"], "n": f["n"]} for f in freq],
            "rows": ordered}


def picks_of(conn, uid, code):
    """0928(사용자 #15): 이 계정이 세부 종 창에서 고른 횟수(많은 순) — 없으면 [] (그때는 확정한 조사기록에서 센다)"""
    if not uid:
        return []
    return conn.execute("SELECT p.ktsn sub_ktsn, k.name_ko sub_name, p.n FROM ksl_picks p JOIN ksl_species k ON k.ktsn=p.ktsn"
                        " WHERE p.user_id=? AND p.code=? AND p.n>0 ORDER BY p.n DESC, p.last_at DESC, k.name_ko LIMIT ?",
                        (uid, code, FREQ_N)).fetchall()


def add_pick(conn, uid, species, ktsn) -> dict:
    """세부 종 창에서 하나 고름 → 그 계정 횟수 +1. 처음 고르는 계정은 확정한 조사기록 횟수에서 이어 센다
    (전에 보이던 「자주 고른 종」 순서가 갑자기 비지 않게). 반환 = 새 「자주 고른 종」 목록"""
    code = scope_of(conn, species)
    if not code or not conn.execute("SELECT 1 FROM ksl_species WHERE ktsn=?", (ktsn,)).fetchone():
        return {"ok": False, "freq": []}
    from .db import now
    if not conn.execute("SELECT 1 FROM ksl_picks WHERE user_id=? AND code=? LIMIT 1", (uid, code)).fetchone():
        for r in conn.execute("SELECT sub_ktsn, COUNT(*) n FROM observations WHERE retracted_at IS NULL AND confirmed_by=?"
                              " AND sub_ktsn IS NOT NULL AND sub_ktsn!='' AND species_code=? GROUP BY sub_ktsn",
                              (uid, code)).fetchall():
            conn.execute("INSERT OR IGNORE INTO ksl_picks(user_id, code, ktsn, n, last_at) VALUES(?,?,?,?,?)",
                         (uid, code, r["sub_ktsn"], r["n"], now()))
    conn.execute("INSERT INTO ksl_picks(user_id, code, ktsn, n, last_at) VALUES(?,?,?,1,?)"
                 " ON CONFLICT(user_id, code, ktsn) DO UPDATE SET n=n+1, last_at=excluded.last_at", (uid, code, ktsn, now()))
    conn.commit()
    return {"ok": True, "freq": [{"ktsn": f["sub_ktsn"], "name_ko": f["sub_name"], "n": f["n"]} for f in picks_of(conn, uid, code)]}


def check(conn, sp):
    """종 목록 한 줄(species_master) ↔ 표준 목록 대조 — 설정 › 종 목록 「표준 목록」 칸"""
    if sp.get("code") in SUB_SCOPE:
        return {"ok": True, "kind": "group"}
    k = get(conn, sp.get("ksl_code")) or by_name(conn, sp.get("name_ko"))
    if not k:
        return {"ok": False, "kind": "missing", "text": "표준 목록에 없음"}
    if k["name_ko"] != sp.get("name_ko"):
        return {"ok": False, "kind": "name", "ktsn": k["ktsn"], "text": f"표준 국명 {k['name_ko']}"}
    if k["sci_name"] != (sp.get("sci_name") or ""):
        return {"ok": False, "kind": "sci", "ktsn": k["ktsn"], "text": f"표준 학명 {k['sci_name']}", "sci": k["sci_name"]}
    if k["grade"] != (sp.get("grade") or "해당없음") and sp.get("grade") != "관찰종":
        return {"ok": False, "kind": "grade", "ktsn": k["ktsn"], "text": f"표준 등급 {k['grade']}"}
    if bool(k["natmon"]) != bool(sp.get("natmon")):
        return {"ok": False, "kind": "natmon", "ktsn": k["ktsn"],
                "text": "천연기념물" if k["natmon"] else "천연기념물 아님"}
    return {"ok": True, "kind": "same", "ktsn": k["ktsn"]}


def counts(conn):
    """종 목록 화면용 — 모델 코드 → 세부 종 수"""
    out = {}
    for code in SUB_SCOPE:
        d = sub_list(conn, code)
        out[code] = d["count"] if d else 0
    return out


# ---------------------------------------------------------------- 새 판 불러오기
def parse_xlsx(data: bytes):
    """국가생물종목록 엑셀의 「조류」 · 「포유류」 시트 → 행 목록.
    열(2024 · 2025 판): 0 KTSN · 7/8 목 · 9/10 과 · 17/18 아종 · 26 학명 · 27 대표국명. 머리 2줄."""
    try:
        from openpyxl import load_workbook
    except Exception:
        raise ValueError("서버에 openpyxl 이 없어 엑셀을 읽을 수 없습니다")
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = []
    for sheet, cls in (("조류", "조류"), ("포유류", "포유류")):
        if sheet not in wb.sheetnames:
            raise ValueError(f"「{sheet}」 시트가 없습니다 — 국가생물종목록 엑셀인지 확인하세요")
        for i, row in enumerate(wb[sheet].iter_rows(values_only=True)):
            if i < 2:
                continue
            row = list(row) + [None] * 30
            k, sci, ko = row[0], row[26], row[27]
            if not k or not sci or not ko:
                continue
            ordk = str(row[8] or "")
            if cls == "포유류" and ordk == "고래목":
                continue
            out.append({"ktsn": str(k).strip(), "name_ko": str(ko).strip(), "sci_name": str(sci).strip(),
                        "cls": cls, "ord_ko": ordk, "fam_ko": str(row[10] or ""), "fam_lat": str(row[9] or ""),
                        "is_ssp": 1 if (row[17] or row[18]) else 0, "grade": "해당없음", "natmon": 0})
    if len(out) < 100:
        raise ValueError("조류 · 포유류 행이 너무 적습니다 — 국가생물종목록 엑셀인지 확인하세요")
    return out


def import_rows(conn, rows, ver, by, dry=False):
    """등급은 같은 KTSN 의 지금 값을 이어받는다. 반환: 바뀐 것 요약(dry 면 적용하지 않음)"""
    old = {r["ktsn"]: dict(r) for r in conn.execute("SELECT * FROM ksl_species")}
    for r in rows:
        o = old.get(r["ktsn"])
        if o:
            r["grade"], r["natmon"] = o["grade"], o["natmon"]
    rows = _link_and_fix(rows, ver)
    new = {r["ktsn"]: r for r in rows}
    diff = {"added": [], "removed": [], "renamed": [], "sci": []}
    for k, r in new.items():
        o = old.get(k)
        if not o:
            diff["added"].append(r["name_ko"])
        else:
            if o["name_ko"] != r["name_ko"]:
                diff["renamed"].append(f"{o['name_ko']} → {r['name_ko']}")
            if o["sci_name"] != r["sci_name"]:
                diff["sci"].append(f"{r['name_ko']}: {o['sci_name']} → {r['sci_name']}")
    diff["removed"] = [o["name_ko"] for k, o in old.items() if k not in new]
    summary = {"ver": ver, "total": len(rows), **{k: len(v) for k, v in diff.items()},
               "sample": {k: v[:20] for k, v in diff.items()}}
    if not dry:
        _write(conn, rows)
        _set_meta(conn, ver, "엑셀 불러옴", by)
        conn.commit()
    return summary
