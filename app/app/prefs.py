"""S5e: 개인화 설정 — 계정마다 서버에 저장(결정 49, 2026-09-26). 브라우저 저장소는 쓰지 않는다.

어느 PC에서 로그인해도 같은 값. 표 `user_prefs(user_id, key, value JSON)` — 저장한 칸만 남기고 나머지는 기본값.
key(허용 목록):
  display  19-1 디스플레이 — 야간 보정(night · nightLv 0~2) · 박스 표시(box) · 라벨(label 0 종+확신 · 1 종만 · 2 끔) ·
           글자 크기(font 0 보통 · 1 크게 115%) · 박스 굵기(thick 0~2) · 고른 박스 강조(pickHi) ·
           확신 낮음 붉게(lowRed) · 종별 박스 색(colors {종: #RRGGBB}, 붉은 계열 불가)
  keys     단축키(마이페이지 P-6) — confirm · hold · next · draw · edit · fprev · fnext · vprev · vnext (한 글자 A-Z · 0-9 또는 Enter)
  review   05 개별 검수 — sort(05-1)
  record   11 조사기록 — cols(표시 항목 J-18) · sort
  review2  0831 실행별 검수 v2 — theater · boxsw · labelsw · night
  home     01 홈 — 날씨 · 공지 펼침(ref, H-22 「상태 유지」)
  organize 19 설정 › 원본 영상 정리(0927 #21) — 이름 형식(fmt) · 폴더(folder) · {지역}(region). organize.py
"""
import colorsys, json, re

from .db import now

DEFAULTS = {
    "display": {"night": True, "nightLv": 1, "box": True, "label": 0, "font": 0, "thick": 1,
                "pickHi": True, "lowRed": True, "colors": {}},
    "keys": {"confirm": "Z", "hold": "H", "next": "F", "draw": "B", "edit": "E",      # 0927b 기본(사용자 17:54): Z 확정 · H 보류 · B 박스
             "fprev": "A", "fnext": "D", "vprev": "W", "vnext": "S"},                   # A · D 프레임 · W · S 이전 · 다음 영상
    "review": {"sort": "species"},
    "record": {"cols": None, "sort": "shot"},
    "review2": {"theater": False, "boxsw": True, "labelsw": True, "night": False},
    "home": {"ref": False},
    "organize": {"fmt": "{지역}_{카메라}_{분류}_{종}_{날짜}_{시각}", "folder": "{종}", "region": "무등"},
}
MAX_BYTES = 16384
# 고정 키(바꿀 수 없음) — ← → 프레임 · Space 재생 · Esc · Ctrl+Z · Ctrl+S
RESERVED = {"SPACE", "ESCAPE", "ARROWLEFT", "ARROWRIGHT", "ARROWUP", "ARROWDOWN", "TAB", "BACKSPACE"}



class PrefError(ValueError):
    pass


def _merge(base, over):
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            out[k] = _merge(base.get(k), v) if k in base and k != "colors" else v
        return out
    return over


def get_all(conn, uid) -> dict:
    out = json.loads(json.dumps(DEFAULTS))
    for r in conn.execute("SELECT key, value FROM user_prefs WHERE user_id=?", (uid,)):
        if r["key"] not in DEFAULTS:
            continue
        try:
            out[r["key"]] = _merge(out[r["key"]], json.loads(r["value"]))
        except Exception:
            pass
    return out


def is_reddish(hexc: str) -> bool:
    """붉은 계열 = 「확신 낮음」 전용(C-15) — 색상 335°~20° 이면서 채도가 있는 색"""
    r, g, b = (int(hexc[i:i + 2], 16) / 255 for i in (1, 3, 5))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    deg = h * 360
    return (deg >= 335 or deg <= 20) and s >= 0.35 and 0.15 < l < 0.92


def _bool(v, name):
    if not isinstance(v, bool):
        raise PrefError(f"{name} 는 켬/끔 값이어야 합니다")
    return v


def _int(v, name, lo, hi):
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise PrefError(f"{name} 는 {lo}~{hi}")
    return v


def _clean_display(v):
    d = {}
    for k in ("night", "box", "pickHi", "lowRed"):
        if k in v:
            d[k] = _bool(v[k], k)
    for k, lo, hi in (("nightLv", 0, 2), ("label", 0, 2), ("font", 0, 1), ("thick", 0, 2)):
        if k in v:
            d[k] = _int(v[k], k, lo, hi)
    if "colors" in v:
        cs = v["colors"] or {}
        if not isinstance(cs, dict) or len(cs) > 300:
            raise PrefError("colors 형식이 잘못되었습니다")
        out = {}
        for sp, c in cs.items():
            if not isinstance(sp, str) or not isinstance(c, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", c):
                raise PrefError("박스 색은 #RRGGBB")
            if is_reddish(c):
                raise PrefError(f"붉은 계열은 확신 낮음 표시에만 씁니다({sp})")
            out[sp[:40]] = c.upper()
        d["colors"] = out
    return d


def _norm_key(k):
    if not isinstance(k, str) or not k:
        raise PrefError("키가 비었습니다")
    if k == "Enter":
        return k
    if len(k) == 1 and re.fullmatch(r"[A-Za-z0-9]", k):
        return k.upper()
    raise PrefError(f"쓸 수 없는 키입니다: {k}")


def _clean_keys(v):
    d = {}
    for k in DEFAULTS["keys"]:
        if k in v:
            d[k] = _norm_key(v[k])
    return d


def _clean_review(v):
    d = {}
    if "sort" in v:
        if not isinstance(v["sort"], str) or not re.fullmatch(r"[a-z_]{1,20}", v["sort"]):
            raise PrefError("sort 형식이 잘못되었습니다")
        d["sort"] = v["sort"]
    return d


def _clean_record(v):
    d = _clean_review(v)
    if "cols" in v:
        c = v["cols"]
        if c is not None and (not isinstance(c, list) or len(c) > 40 or
                              not all(isinstance(x, str) and re.fullmatch(r"[a-z_0-9]{1,20}", x) for x in c)):
            raise PrefError("cols 형식이 잘못되었습니다")
        d["cols"] = c
    return d


def _clean_review2(v):
    return {k: _bool(v[k], k) for k in DEFAULTS["review2"] if k in v}


def _clean_home(v):
    return {k: _bool(v[k], k) for k in DEFAULTS["home"] if k in v}


def _clean_organize(v):
    from .organize import clean_conf
    return clean_conf(v)


CLEAN = {"display": _clean_display, "keys": _clean_keys, "review": _clean_review, "record": _clean_record,
         "review2": _clean_review2, "home": _clean_home, "organize": _clean_organize}


def put(conn, uid, key, value) -> dict:
    """한 key 를 저장(보낸 칸만 바꾸고 나머지는 지금 값 유지). 저장 뒤 그 key 의 전체 값을 돌려준다"""
    if key not in DEFAULTS:
        raise PrefError("저장할 수 없는 설정입니다")
    if not isinstance(value, dict):
        raise PrefError("값은 객체(JSON)여야 합니다")
    if len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > MAX_BYTES:
        raise PrefError("값이 너무 큽니다")
    unknown = set(value) - set(DEFAULTS[key])
    if unknown:
        raise PrefError(f"모르는 칸: {', '.join(sorted(unknown))}")
    clean = CLEAN[key](value)
    cur = {}
    r = conn.execute("SELECT value FROM user_prefs WHERE user_id=? AND key=?", (uid, key)).fetchone()
    if r:
        try:
            cur = json.loads(r["value"])
        except Exception:
            cur = {}
    cur.update(clean)
    if key == "keys":                       # 겹침 검사는 합친 결과로
        full = {**DEFAULTS["keys"], **cur}
        seen = {}
        for k, x in full.items():
            if x in seen:
                raise PrefError(f"{x} 키는 이미 쓰고 있습니다")
            seen[x] = k
    conn.execute("INSERT INTO user_prefs(user_id, key, value, updated_at) VALUES(?,?,?,?)"
                 " ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                 (uid, key, json.dumps(cur, ensure_ascii=False), now()))
    conn.commit()
    return get_all(conn, uid)[key]


def reset(conn, uid, key) -> dict:
    if key not in DEFAULTS:
        raise PrefError("저장할 수 없는 설정입니다")
    conn.execute("DELETE FROM user_prefs WHERE user_id=? AND key=?", (uid, key))
    conn.commit()
    return json.loads(json.dumps(DEFAULTS[key]))
