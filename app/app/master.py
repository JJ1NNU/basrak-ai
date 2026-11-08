"""마스터 데이터: 종 정보 / 조사지점 / 기관 설정.

값은 모두 앱에서 수정 가능합니다. 아래는 최초 1회만 넣는 기본값입니다.
학명·멸종위기등급은 확인 후 수정해서 쓰세요.
"""

# (영문키, 종명, 학명, 멸종위기등급, 분야명)
# 0926: 상위 분류군 이름 = 국가 표준 종목록 표현(오리과 · 백로과 · 딱다구리과 · 참새목, 맹금류는 그대로 — 학명은 네 과 이름(목 이름은 분류 체계마다 달라 쓰지 않음)).
#       학명은 국가생물종목록 2025 v1.0(다람쥐 Eutamias · 반달가슴곰 아종). 기존 DB 는 migrations.migrate_ksl_names.
# S2(2026-09-22): 조류 이름을 UI 최종안 표기로 통일 — 오리류 · 왜가리/백로류 · 멧비둘기 ·
#   소형 산새류 · 딱다구리류. 묶음 이름의 학명은 과(科) 표기 — 오리과 · 참새목 · 백로과 · 딱다구리과
#   (2026-09-22 확정).
#   기존 DB 는 app/migrations.py 가 한 번 옮긴다(사람이 고친 값은 건드리지 않음).
SPECIES_SEED = [
    ("gorani",           "고라니",     "Hydropotes inermis",       "해당없음", "포유류"),
    ("roedeer",          "노루",       "Capreolus pygargus",       "해당없음", "포유류"),
    ("wildboar",         "멧돼지",     "Sus scrofa",               "해당없음", "포유류"),
    ("raccoondog",       "너구리",     "Nyctereutes procyonoides", "해당없음", "포유류"),
    ("leopardcat",       "삵",         "Prionailurus bengalensis", "II",      "포유류"),
    ("marten",           "담비",       "Martes flavigula",         "II",      "포유류"),
    ("badger",           "오소리",     "Meles leucurus",           "해당없음", "포유류"),
    ("weasel",           "족제비",     "Mustela sibirica",         "해당없음", "포유류"),
    ("squirrel",         "다람쥐",     "Eutamias sibiricus",       "해당없음", "포유류"),
    ("hare",             "멧토끼",     "Lepus coreanus",           "해당없음", "포유류"),
    ("bear",             "반달가슴곰",  "Ursus thibetanus ussuricus", "I",     "포유류"),
    ("otter",            "수달",       "Lutra lutra",              "I",       "포유류"),
    ("duck",             "오리과",     "Anatidae",                 "해당없음", "조류"),
    # night_duck(야간 오리)은 duck 과 같은 종이므로 마스터에 넣지 않는다.
    # 모델 클래스로는 존재하며 species.MERGE_TO 에서 duck 으로 합쳐진다.
    ("heron_egret",      "백로과",     "Ardeidae",                 "해당없음", "조류"),
    ("pheasant",         "꿩",         "Phasianus colchicus",      "해당없음", "조류"),
    ("dove",             "멧비둘기",   "Streptopelia orientalis",  "해당없음", "조류"),
    # 0921: 맹금류는 세부 종에 따라 I급·II급이 갈려 하나로 못 박을 수 없다.
    #       보수적으로 「관찰종」으로 두어 보호종으로 취급한다(STATUS.md 용어 정의).
    #       작업자가 세부 종을 동정해 넣으면 그때 실제 등급으로 덮어쓴다.
    ("raptor",           "맹금류",     "Accipitridae · Falconidae · Strigidae · Tytonidae (수리과 · 매과 · 올빼미과 · 가면올빼미과)", "관찰종", "조류"),
    ("small_songbird",   "참새목",     "Passeriformes",            "해당없음", "조류"),
    ("woodpecker",       "딱다구리과", "Picidae",                  "해당없음", "조류"),
    ("heron_reflection", "왜가리(물그림자)", "",                    "해당없음", "제외"),
    ("background",       "배경",       "",                         "해당없음", "제외"),
]

# 0926: 천연기념물은 등급이 아니라 따로 칸(natmon) — 등급 = 멸종위기 등급(+ 세부 종을 모르는 맹금류의 「관찰종」)
GRADES = ["해당없음", "I", "II", "관찰종"]
NATMON = {"otter", "bear"}   # 기본 종 중 천연기념물(수달 · 반달가슴곰)
FIELDS = ["포유류", "조류", "양서파충류", "기타", "제외"]

ORG_DEFAULTS = {
    "과제명":   "자원모니터링",
    "사무소명": "무등",
    "대상지구분": "탐방로",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS species_master (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    code       TEXT UNIQUE,          -- 모델 클래스명(영문). 사용자 추가 종은 NULL
    name_ko    TEXT NOT NULL,        -- 종명
    sci_name   TEXT,                 -- 학명
    grade      TEXT DEFAULT '해당없음', -- 멸종위기등급
    field      TEXT DEFAULT '포유류',  -- 분야명
    is_active  INTEGER DEFAULT 1,
    sort_order INTEGER DEFAULT 100,
    updated_by INTEGER,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS site_master (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_name TEXT UNIQUE NOT NULL, -- 카메라 폴더명 (매칭 키)
    site_code   TEXT NOT NULL,        -- 대상지코드
    site_type   TEXT DEFAULT '탐방로', -- 대상지구분
    pos_x       REAL,                 -- 위치_X (경도)
    pos_y       REAL,                 -- 위치_Y (위도)
    note        TEXT,
    is_active   INTEGER DEFAULT 1,
    updated_by  INTEGER,
    updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS org_settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- 선택 항목(멸종위기등급 / 분야명 / 대상지구분) : 값이 바뀔 수 있어 표로 관리
CREATE TABLE IF NOT EXISTS option_items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,          -- grade | field | site_type
    value      TEXT NOT NULL,
    sort_order INTEGER DEFAULT 100,
    is_active  INTEGER DEFAULT 1,
    UNIQUE(kind, value)
);
"""

OPTION_KINDS = {"grade": "멸종위기등급", "field": "분야명", "site_type": "대상지구분"}
SITE_TYPES = ["탐방로", "비탐방로", "샛길", "계곡", "능선", "기타"]


SPECIES_EXTRA = [   # S2
    ("ksl_code",    "TEXT"),   # 한국 표준 종목록 코드 (적재 전까지 NULL)
    ("taxon_group", "TEXT"),   # 상위 분류군 (예: 오리과) — 모니터링 「분류군」
    ("natmon",      "INTEGER DEFAULT 0"),   # 0926: 천연기념물(등급과 따로)
]


def init_master(conn, now_fn):
    conn.executescript(SCHEMA)
    from .db import add_columns
    add_columns(conn, "species_master", SPECIES_EXTRA)
    cur = conn.execute("SELECT COUNT(*) c FROM species_master").fetchone()
    if cur["c"] == 0:
        for i, (code, ko, sci, grade, field) in enumerate(SPECIES_SEED):
            conn.execute(
                "INSERT INTO species_master(code,name_ko,sci_name,grade,field,sort_order,updated_at,natmon)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (code, ko, sci, grade, field, i, now_fn(), 1 if code in NATMON else 0))
    cur = conn.execute("SELECT COUNT(*) c FROM option_items").fetchone()
    if cur["c"] == 0:
        seed = ([("grade", g, i) for i, g in enumerate(GRADES)] +
                [("field", f, i) for i, f in enumerate(FIELDS)] +
                [("site_type", t, i) for i, t in enumerate(SITE_TYPES)])
        for kind, val, i in seed:
            conn.execute("INSERT OR IGNORE INTO option_items(kind,value,sort_order)"
                         " VALUES(?,?,?)", (kind, val, i))
    cur = conn.execute("SELECT COUNT(*) c FROM org_settings").fetchone()
    if cur["c"] == 0:
        for k, v in ORG_DEFAULTS.items():
            conn.execute("INSERT INTO org_settings(key,value) VALUES(?,?)", (k, v))

    # 기존 DB 정리: 예전 버전에서 '오리'가 duck / night_duck 두 줄로 들어가 있었다.
    # 목록에 오리가 두 번 뜨는 것을 막기 위해 야간 오리 줄을 숨긴다.
    from .species import INTERNAL_ONLY
    for code in INTERNAL_ONLY:
        if code == "background":
            continue
        conn.execute("UPDATE species_master SET is_active=0 WHERE code=?", (code,))

    # 0921: 이미 만들어진 DB 에도 맹금류 등급을 한 번 올려 준다.
    # 기본값 「해당없음」 그대로일 때만 — 사람이 직접 고른 값은 건드리지 않는다.
    conn.execute("UPDATE species_master SET grade='관찰종'"
                 " WHERE code='raptor' AND (grade IS NULL OR grade='해당없음')")
    conn.commit()


def protected_map(conn) -> dict:
    """보호종 판정의 **단일 출처** — {종명: 등급}.

    0921: 예전에는 같은 목록이 api.py RARE_KO · review2.js PROT · home.js KO_RARE
    세 군데에 서로 다르게 박혀 있었고(맹금류 유무, 반달가슴곰 유무가 엇갈렸다),
    어느 것도 설정 화면의 등급을 보지 않아 등급을 바꿔도 화면이 따라오지 않았다.
    기획안 최종본: 「이 값이 전 화면의 ※ 표시를 결정」.

    등급이 「해당없음」이 아닌 활성 종은 모두 보호종으로 취급한다.
    「관찰종」은 법정 등급이 아니라 이 시스템의 운영 등급이다 — 법정보호종일
    가능성이 있으나 AI 가 상위 분류군까지만 판정해 세부 종이 확정되지 않은 상태.
    0926: 천연기념물은 따로 칸(natmon) — 등급이 없어도 천연기념물이면 보호종(값 「천연기념물」).
    세부 종을 고른 조사기록은 이 표가 아니라 기록의 등급 · 천연기념물 스냅샷으로 판정한다(ledger).
    """
    out = {}
    for r in conn.execute(
            "SELECT name_ko, grade, COALESCE(natmon,0) natmon FROM species_master WHERE is_active=1"
            " ORDER BY sort_order, name_ko").fetchall():
        g = (r["grade"] or "").strip()
        if g and g != "해당없음":
            out[r["name_ko"]] = g
        elif r["natmon"]:
            out[r["name_ko"]] = "천연기념물"
    return out


def species_map(conn) -> dict:
    """모델 클래스명 → 종 정보"""
    rows = conn.execute("SELECT * FROM species_master WHERE is_active=1").fetchall()
    out = {}
    for r in rows:
        d = dict(r)
        if d["code"]:
            out[d["code"]] = d
    return out


def species_by_name(conn) -> dict:
    rows = conn.execute("SELECT * FROM species_master WHERE is_active=1").fetchall()
    return {r["name_ko"]: dict(r) for r in rows}


def camera_for(conn, folder_name: str):
    """S2: 폴더 이름 → 카메라(site_master.id). 정확히 같은 이름 또는 등록된 별칭만.
    「평두메 1」 · 「평두메01」 같은 이름 보정과 비슷한 이름 제안은 S3(업로드 전 확인)에서 한다."""
    if not folder_name:
        return None
    r = conn.execute("SELECT id FROM site_master WHERE folder_name=? AND is_active=1",
                     (folder_name,)).fetchone()
    if r:
        return r["id"]
    try:
        r = conn.execute("SELECT camera_id FROM camera_alias WHERE alias=?", (folder_name,)).fetchone()
    except Exception:                       # S2 이전 DB(표 없음)
        r = None
    return r["camera_id"] if r else None


def org_flag(conn, key: str, default: bool) -> bool:
    """org_settings 의 '0'/'1' 값을 참거짓으로. 없으면 기본값(코드 상수)"""
    try:
        r = conn.execute("SELECT value FROM org_settings WHERE key=?", (key,)).fetchone()
    except Exception:
        r = None
    if not r or r["value"] in (None, ""):
        return default
    return str(r["value"]).strip() not in ("0", "false", "False", "아니오")


def site_for(conn, folder_name: str):
    if not folder_name:
        return None
    r = conn.execute("SELECT * FROM site_master WHERE folder_name=? AND is_active=1",
                     (folder_name,)).fetchone()
    return dict(r) if r else None


def options(conn, kind=None) -> dict:
    q = "SELECT * FROM option_items WHERE is_active=1"
    args = []
    if kind:
        q += " AND kind=?"; args.append(kind)
    q += " ORDER BY kind, sort_order, value"
    rows = [dict(r) for r in conn.execute(q, args).fetchall()]
    out = {}
    for r in rows:
        out.setdefault(r["kind"], []).append(r["value"])
    return out


def option_rows(conn) -> list:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM option_items ORDER BY kind, sort_order, value").fetchall()]


def org(conn) -> dict:
    return {r["key"]: r["value"] for r in conn.execute("SELECT * FROM org_settings").fetchall()}
