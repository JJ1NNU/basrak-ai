"""클래스(영문) → 한국어 표시명 매핑."""

KOR = {
    "background":       "배경",          # 박스 단위 오탐 교정 클래스(동물 아님). 영상 단위 「빈영상」과 다르다
    "badger":           "오소리",
    "bear":             "반달가슴곰",
    "dove":             "멧비둘기",
    "duck":             "오리과",
    "gorani":           "고라니",
    "hare":             "멧토끼",
    "heron_egret":      "백로과",
    "leopardcat":       "삵",
    "marten":           "담비",
    "pheasant":         "꿩",
    "raccoondog":       "너구리",
    "raptor":           "맹금류",
    "roedeer":          "노루",
    "small_songbird":   "참새목",
    "squirrel":         "다람쥐",
    "weasel":           "족제비",
    "wildboar":         "멧돼지",
    "woodpecker":       "딱다구리과",
    "heron_reflection": "왜가리(물그림자)",
    "night_duck":       "오리과",        # 야간 오리 = 오리과. 화면/집계 모두 같은 이름
    "otter":            "수달",
}

# 집계 시 합칠 클래스 (야간 오리는 오리로 합산)
MERGE_TO = {
    "night_duck": "duck",
}
EXCLUDE_FROM_COUNT = {"background", "heron_reflection"}

# 모델 내부에만 존재하는 클래스.
#   - 사람이 종으로 고를 수 없음 (제출/승인/마스터 목록에서 숨김)
#   - night_duck 은 duck 의 야간 변형이라 별도 종이 아님
#   - heron_reflection 은 수면 비침 제거용이라 결과에 나오지 않음
INTERNAL_ONLY = {"background", "heron_reflection", "night_duck"}

# ---- 파이프라인 도메인 지식 (v5 휴리스틱용) ----
# 영상이 든 상위 폴더명이 이 중 하나면 '포유류 우선권'이 적용된다
MAMMAL_CATS = {"고라니_노루", "중형동물", "멧돼지"}
MAMMALS = {"badger", "bear", "gorani", "hare", "leopardcat", "marten",
           "raccoondog", "roedeer", "squirrel", "weasel", "wildboar"}
BIRDS_SET = {"dove", "duck", "heron_egret", "pheasant", "raptor",
             "small_songbird", "woodpecker", "night_duck"}
# 공존 허용 종: 우세종이 이들일 때는 다른 종을 강제 통일하지 않는다
COEXIST = {"duck", "heron_egret", "night_duck"}
# 군집 생활 종
FLOCK = {"duck", "heron_egret", "night_duck"}

# 상위 분류
GROUP = {
    "고라니":   ["gorani"],
    "노루":     ["roedeer"],
    "멧돼지":   ["wildboar"],
    "조류":     ["dove", "duck", "heron_egret", "pheasant", "raptor",
                "small_songbird", "woodpecker", "night_duck"],
    "중형동물": ["badger", "bear", "leopardcat", "marten", "raccoondog",
                "squirrel", "hare", "weasel", "otter"],
}
_TO_GROUP = {c: g for g, cs in GROUP.items() for c in cs}


# ---- S2: 종 이름 이행 (2026-09-22) ----------------------------------------
# 영상 단위 「동물 없음」의 표기. 0831 까지는 「배경」으로 저장했다.
EMPTY_SP = "빈영상"

# 옛 이름 → 새 이름. 저장된 값 · 가져온 결과 · 옛 화면이 보내는 값을 모두 여기로 모은다.
# (박스 단위 오탐 교정 클래스 background 의 표시 「배경」은 이름이 아니라 KOR 로 따로 다룬다)
# 0926: 상위 분류군 이름을 국가 표준 종목록 표현으로 — 오리류 → 오리과 · 왜가리/백로류 → 백로과 ·
#       딱다구리류 → 딱다구리과 · 소형 산새류 → 참새목(맹금류 · 멧비둘기는 그대로). S2 옛 이름도 곧장 새 이름으로.
LEGACY_NAMES = {
    "오리":     "오리과",
    "왜가리":   "백로과",
    "비둘기":   "멧비둘기",
    "딱따구리": "딱다구리과",
    "명금류":   "참새목",
    "오리류":   "오리과",
    "왜가리/백로류": "백로과",
    "딱다구리류": "딱다구리과",
    "소형 산새류": "참새목",
    "배경":     EMPTY_SP,
    "배경(동물 없음)": EMPTY_SP,
    "동물없음": EMPTY_SP,
    "동물 없음": EMPTY_SP,
}


def canon(name):
    """저장 · 비교 전에 부르는 이름 정규화. 옛 이름이면 새 이름으로, 나머지는 그대로."""
    if name is None:
        return None
    n = str(name).strip()
    return LEGACY_NAMES.get(n, n)


def is_empty(name) -> bool:
    """영상 단위 판정이 「빈영상」인지 (None · 빈 문자열 · 옛 표기 포함)"""
    return not name or canon(name) == EMPTY_SP


def display(code=None, ko=None) -> str:
    """박스 · 이상종 표시명. 저장된 한국어(ko)보다 영문 코드(code)를 먼저 믿는다 —
    anomaly_json 안의 cls_ko · species_ko 는 판독 당시 이름이라 옛 이름일 수 있다."""
    if code and code in KOR:
        return _NAMES.get(code) or KOR[code]
    return canon(ko or code) or ""


def canon_counts(counts) -> dict:
    """{종명: 개체수} 의 키를 새 이름으로. 옛 · 새 이름이 함께 있으면 큰 값(둘 다 최대 개체수)"""
    out = {}
    for k, v in (counts or {}).items():
        k2 = canon(k)
        out[k2] = max(out.get(k2, 0) or 0, v or 0) if k2 in out else v
    return out


def video_name(dominant) -> str:
    """영상 단위 AI 판정(dominant 코드) → 종명. 동물 없음(None)이나 background 는 「빈영상」.
    (KOR['background']=「배경」은 박스 단위 오탐 교정용 표시라 영상 단위에는 쓰지 않는다)"""
    if not dominant or dominant == "background":
        return EMPTY_SP
    return kor(dominant)


def any_name(x) -> str:
    """영문 코드든 한국어 종명이든 → 영상 단위 종명 (집계 키용)"""
    if not x or x in KOR:
        return video_name(x)
    return canon(x)


# S4: 설정에서 종 이름을 바꾸면(C-4) AI 판정 이름(영문 코드 → 한국어)도 종 목록을 따른다.
#     기동 때와 종 목록을 고칠 때 set_names_from(conn) 이 채운다. 내부 전용 클래스는 바꾸지 않는다.
_NAMES = {}


def set_names_from(conn):
    global _NAMES
    try:
        rows = conn.execute("SELECT code, name_ko FROM species_master WHERE code IS NOT NULL AND is_active=1").fetchall()
    except Exception:
        return
    _NAMES = {r["code"]: r["name_ko"] for r in rows
              if r["code"] in KOR and r["code"] not in INTERNAL_ONLY and r["name_ko"] and r["name_ko"] != KOR[r["code"]]}


def kor(name: str) -> str:
    """영문 클래스명 → 한국어 (모르는 이름은 옛 이름만 새 이름으로 바꿔 그대로)"""
    if name is None:
        return EMPTY_SP
    return _NAMES.get(name) or KOR.get(name) or canon(name)


def group_of(name: str) -> str:
    if name is None:
        return "배경"
    return _TO_GROUP.get(name, "기타")


def merge(name: str) -> str:
    """집계용: night_duck → duck"""
    return MERGE_TO.get(name, name)


def selectable(name: str) -> bool:
    """사람이 '종'으로 고를 수 있는 클래스인지"""
    return bool(name) and name not in INTERNAL_ONLY


# 종은 아니지만 벡터 DB 후보로는 제출할 수 있는 클래스.
# 나뭇가지 / 물결 / 야간 얼룩을 동물로 잡은 박스를 '배경' 으로 되돌려
# 오탐을 줄이기 위한 것이다 (hard negative).
STAGE_ONLY = {"background"}


def stageable(name: str) -> bool:
    """벡터 DB 후보로 제출할 수 있는 클래스인지"""
    return selectable(name) or name in STAGE_ONLY
