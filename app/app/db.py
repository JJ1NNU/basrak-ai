import sqlite3, hashlib, secrets, json, os
from datetime import datetime
from .config import cfg

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- 사용자 -------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    display_name  TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    salt          TEXT NOT NULL,
    role          TEXT NOT NULL CHECK(role IN ('worker','approver','admin')),
    is_active     INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL
);

-- 모델(벡터 DB) 버전 ------------------------------------
CREATE TABLE IF NOT EXISTS models (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    version     TEXT NOT NULL,
    path        TEXT NOT NULL,
    classes_json TEXT,
    n_vectors   INTEGER DEFAULT 0,
    note        TEXT,
    created_by  INTEGER REFERENCES users(id),
    created_at  TEXT NOT NULL,
    is_active   INTEGER NOT NULL DEFAULT 1,      -- 0이면 숨김(soft delete)
    UNIQUE(name, version)
);

-- 실행 기록 ---------------------------------------------
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    model_id    INTEGER REFERENCES models(id),
    folder_path TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending', -- pending/running/done/failed/canceled
    total       INTEGER DEFAULT 0,
    done        INTEGER DEFAULT 0,
    message     TEXT,
    started_by  INTEGER REFERENCES users(id),
    started_at  TEXT NOT NULL,
    finished_at TEXT
);

-- 영상 단위 결과 -----------------------------------------
CREATE TABLE IF NOT EXISTS videos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    filename    TEXT NOT NULL,
    src_path    TEXT,
    dominant    TEXT,
    category    TEXT,
    confidence  REAL,
    count_json  TEXT,          -- {"오리":3}
    n_frames    INTEGER,
    peak_frame  INTEGER,       -- 최대 카운트 프레임
    anomaly_json TEXT,         -- [{"species":"왜가리","frame":12,"box":0}]
    reviewed    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_videos_run ON videos(run_id);

-- 프레임별 박스 ------------------------------------------
CREATE TABLE IF NOT EXISTS detections (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    frame_idx INTEGER NOT NULL,
    x INTEGER, y INTEGER, w INTEGER, h INTEGER,
    cls       TEXT,
    cls_conf  REAL,
    box_conf  REAL,
    is_kept   INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_det_video ON detections(video_id, frame_idx);

-- 승인 대기열(실무자 제출) --------------------------------
CREATE TABLE IF NOT EXISTS staged (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id       INTEGER REFERENCES videos(id) ON DELETE SET NULL,
    video_name     TEXT,
    frame_idx      INTEGER,
    bbox_json      TEXT NOT NULL,      -- {"x":..,"y":..,"w":..,"h":..}
    crop_path      TEXT,               -- 잘라둔 이미지
    proposed_species TEXT NOT NULL,
    note           TEXT,
    status         TEXT NOT NULL DEFAULT 'pending', -- pending/approved/rejected/merged
    submitted_by   INTEGER REFERENCES users(id),
    submitted_at   TEXT NOT NULL,
    reviewed_by    INTEGER REFERENCES users(id),
    reviewed_at    TEXT,
    review_note    TEXT,
    merged_model_id INTEGER REFERENCES models(id)   -- 어느 모델 버전에 반영됐는지
);
CREATE INDEX IF NOT EXISTS idx_staged_status ON staged(status);

-- 감사 로그 ----------------------------------------------
CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER REFERENCES users(id),
    action      TEXT NOT NULL,
    target_type TEXT,
    target_id   INTEGER,
    detail      TEXT,
    created_at  TEXT NOT NULL
);

-- 세션 --------------------------------------------------
CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    cfg.ensure_dirs()
    conn = sqlite3.connect(cfg.db_path, check_same_thread=False, timeout=30)   # C1: 판독 작업자 · 수신 API 가 함께 쓴다
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def hash_password(password: str, salt: str = None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000)
    return h.hex(), salt


USER_EXTRA = [
    ("must_change_pw", "INTEGER DEFAULT 0"),
    ("last_login",     "TEXT"),
    ("fail_count",     "INTEGER DEFAULT 0"),
    ("locked_until",   "TEXT"),
    # ---- S2 ----
    ("title",          "TEXT"),                    # 직급 · 소속 표시 (목업 사이드바 「주임」)
    ("last_video_id",  "INTEGER"),                 # [이어서 검수] H-1
    ("last_review_ctx", "TEXT"),                   # 마지막 검수 범위(JSON) — 홈 「마지막 검수: 8~9월 · 641편」
    ("tutorial_step",  "INTEGER DEFAULT 0"),       # 튜토리얼 진행 단계 0~6 (G-3)
    ("tutorial_done",  "INTEGER DEFAULT 0"),       # 끝냄 또는 건너뜀 (G-2)
]

DET_EXTRA = [   # S2: 개체(박스) 단위 수정 — R-18 · R-19 · 사람이 그린 박스
    ("final_cls",  "TEXT"),                        # 사람이 바꾼 종(영문 코드 또는 직접 입력 이름)
    ("deleted_by", "INTEGER"),
    ("deleted_at", "TEXT"),
    ("added_by",   "INTEGER"),                     # NULL = AI 검출, 값 = 사람이 그린 박스
    ("added_at",   "TEXT"),
    ("final_sub",  "TEXT"),                        # 0927: 사람이 고른 세부 종 KTSN(박스 · 개체마다). 종을 바꾸면 지움
]

BEST_EXTRA = [  # S2: 베스트 컷 제외(H-46, 되돌리기 가능)
    ("excluded_by", "INTEGER"),
    ("excluded_at", "TEXT"),
]

CHANGE_EXTRA = [  # S4: 사람의 동작 하나 = 묶음 하나(되돌리기 단위)
    ("grp", "TEXT"),
]

UPLOAD_EXTRA = [  # S4: 끌어다 놓기(W-3) — 원래 경로를 모르므로 이름 · 방식을 따로
    ("src_label", "TEXT"),    # 화면에 보일 이름(끌어다 놓은 폴더 이름 · 「끌어다 놓은 파일 N개」)
    ("src_kind", "TEXT"),     # NULL = 경로 입력(S3) · drop = 끌어다 놓기 · agent = 올리기 도구(C1 수신 API)
    ("n_expected", "INTEGER"),  # C1: 올리기 도구가 보내겠다고 한 파일 수 — 다 들어오고 판독이 끝나면 완료
    ("src_pc", "TEXT"),       # C1: 올린 PC 이름(보관소 meta.json · 화면 표기)
    ("started_at", "TEXT"),   # 0927: 올리기 시작(03 진행 칸 「업로드 시작」)
    ("uploaded_at", "TEXT"),  # 0927: 파일을 다 받음(「업로드 완료」) — 판독 완료는 finished_at
    ("ai_spv", "REAL"),       # 0927: 올리기 도구 — 서버가 알려 준 편당 판독 초(「AI 판독 예상」)
    ("organize", "INTEGER DEFAULT 0"),  # 0927 #21: 원본 자동 정리(올릴 때 물음) — organize.py
    ("org_cursor", "INTEGER"),  # 확정 결과를 어디까지 받았나(change_log 번호)
    ("org_since", "TEXT"),      # 〃 시각(되돌리기 감지)
    ("org_conf", "TEXT"),       # 마지막으로 쓴 정리 형식 — 바뀌면 처음부터 다시
    ("wait_at", "TEXT"),        # 0927b: 업로드 대기에 들어간 때(차례) — 앞 업로드가 끝나면 이 순서로 시작
    ("orig_root", "TEXT"),      # 0927b(사용자 17:54 #12): 이 PC 사용자 원본이 있는 폴더(원본 정리 뿌리) — 경로로 올리면 그 폴더,
                                #   끌어다 놓았으면 사람이 고른 원본 폴더. 없으면 원본 정리를 하지 않는다
]

TRAIN_EXTRA = [   # S4: 학습 후보 — 어느 동작이 만들었는지(되돌리기) · 이미지 지문(중복 거르기)
    ("change_grp", "TEXT"),
    ("phash", "TEXT"),
]

RUN_EXTRA = [
    ("import_path", "TEXT"),                       # 가져온 결과 폴더 (NULL이면 일반 실행)
]

VIDEO_EXTRA = [
    ("status",        "TEXT DEFAULT 'pending'"),   # pending / hold / confirmed
    ("final_species", "TEXT"),                     # 사람이 확정한 종(한국어)
    ("final_count",   "INTEGER"),                  # 사람이 확정한 개체수
    ("reviewed_by",   "INTEGER"),
    ("reviewed_at",   "TEXT"),
    ("review_note",   "TEXT"),
    ("shot_at",       "TEXT"),                     # 촬영일시
    ("site_folder",   "TEXT"),                     # 카메라 폴더명
    # ---- S2 ----
    ("camera_id",     "INTEGER"),                  # → site_master.id (카메라 = 조사지점 폴더)
    ("shot_raw",      "TEXT"),                     # 파일에서 읽은 원래 값 (보정 전)
    ("shot_src",      "TEXT"),                     # codes.SHOT_SRC
    ("shot_offset",   "INTEGER DEFAULT 0"),        # 폴더 단위 날짜 보정(초). shot_at = 원래값 + offset
    ("upload_id",     "INTEGER"),                  # → uploads.id (수거 회차)
    ("media_kind",    "TEXT DEFAULT 'video'"),     # video | photo
    ("is_night",      "INTEGER"),                  # 1 야간 / 0 주간 / NULL 모름
    ("sat_mean",      "REAL"),                     # 대표 프레임 채도 중앙값
    ("duration_sec",  "REAL"),                     # 영상 길이(초). 사진은 0
    ("file_hash",     "TEXT"),                     # 중복 판정용 내용 해시 (S3)
    ("orig_path",     "TEXT"),                     # 올리기 전 원래 자리 (S3: 복사/참조 어느 쪽이든)
    ("play_path",     "TEXT"),                     # 재생용 변환본 (S5c: 쓰지 않으면 NULL)
]


# ---- S2: 새 표 (모두 IF NOT EXISTS — 기존 DB 를 열어도 그대로 만들어진다) ----------
# 값 목록 칸(status · reason · entity 등)에는 CHECK 를 걸지 않는다 → app/codes.py
SCHEMA_S2 = """
-- 생생 포토/베스트 컷: 예전에는 api.py 가 처음 부를 때 만들었다. 칸 추가를 위해 여기서도 만든다
CREATE TABLE IF NOT EXISTS best_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id INTEGER UNIQUE REFERENCES videos(id) ON DELETE CASCADE,
    run_id INTEGER, half TEXT, species TEXT, img TEXT,
    score REAL, picked_at TEXT);

-- 조사기록(야장 한 행 = 1건). 실행(run)을 지워도 남는다(video_id SET NULL).
-- 종 · 지점 · 등급은 확정 순간의 스냅샷 — 마스터를 고쳐도 과거 야장이 바뀌지 않는다(N-13).
CREATE TABLE IF NOT EXISTS observations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id     INTEGER REFERENCES videos(id) ON DELETE SET NULL,
    run_id       INTEGER,
    filename     TEXT,
    camera_id    INTEGER,
    site_folder  TEXT, site_code TEXT, site_type TEXT,
    pos_x        REAL, pos_y REAL,
    shot_at      TEXT, shot_date TEXT, shot_time TEXT, shot_src TEXT,
    is_night     INTEGER, sat_mean REAL,
    species      TEXT NOT NULL,          -- 확정 종명(한국어). 빈영상 = '빈영상'
    species_code TEXT,                   -- species_master.code(모델 클래스). 직접 입력 종은 NULL
    free_name    INTEGER DEFAULT 0,      -- 1 = 「기타(직접 입력)」로 들어온 이름
    sci_name     TEXT, field TEXT, grade TEXT,
    count        INTEGER,
    confirmed_by INTEGER, confirmed_at TEXT,
    source       TEXT,                   -- codes.OBS_SOURCES
    batch_id     TEXT,
    note         TEXT,
    verified_by  INTEGER, verified_at TEXT,      -- 사후 확인(S-14 · D-7)
    retracted_by INTEGER, retracted_at TEXT,     -- 확정 취소(행은 지우지 않는다 — 동기화 때 삭제도 전해야 함)
    synced_at    TEXT,
    updated_at   TEXT
    -- 0927: 한 줄 = 영상 × 종 × 세부 종(uq_obs_vss — 세부 종 칸이 붙은 뒤 migrations.migrate_obs_sub 가 만든다).
    --       옛 UNIQUE(video_id, species)는 박스마다 다른 세부 종(참매 1 · 새매 1)을 못 담아 뺐다.
);
CREATE INDEX IF NOT EXISTS idx_obs_shot    ON observations(shot_date);
CREATE INDEX IF NOT EXISTS idx_obs_cam     ON observations(camera_id, shot_date);
CREATE INDEX IF NOT EXISTS idx_obs_species ON observations(species);
CREATE INDEX IF NOT EXISTS idx_obs_batch   ON observations(batch_id);
CREATE INDEX IF NOT EXISTS idx_obs_unsync  ON observations(id) WHERE synced_at IS NULL;

-- 변경 이력 = 되돌리기 = 감사 (계정 · 설정 수준은 audit_log 그대로)
CREATE TABLE IF NOT EXISTS change_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    entity    TEXT NOT NULL,             -- codes.CHANGE_ENTITIES
    entity_id INTEGER,
    video_id  INTEGER,                   -- 영상별 이력 조회(F-8 · S-8)
    field     TEXT,
    before    TEXT,                      -- JSON
    after     TEXT,                      -- JSON
    actor     INTEGER,
    at        TEXT NOT NULL,
    batch_id  TEXT,
    undone_by INTEGER, undone_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_chg_video  ON change_log(video_id, at);
CREATE INDEX IF NOT EXISTS idx_chg_batch  ON change_log(batch_id);
CREATE INDEX IF NOT EXISTS idx_chg_entity ON change_log(entity, entity_id);
CREATE INDEX IF NOT EXISTS idx_chg_actor  ON change_log(actor, at);

-- 보류 요청 · 회신 (보류 = 「확인 요청」)
CREATE TABLE IF NOT EXISTS hold_requests (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id     INTEGER REFERENCES videos(id) ON DELETE CASCADE,
    reason       TEXT NOT NULL,          -- codes.HOLD_REASONS 의 키
    memo         TEXT,
    requested_by INTEGER, requested_at TEXT,
    resolved_by  INTEGER, resolved_at TEXT,
    resolution   TEXT                    -- codes.HOLD_RESOLUTIONS
);
CREATE INDEX IF NOT EXISTS idx_hold_video ON hold_requests(video_id);
CREATE INDEX IF NOT EXISTS idx_hold_open  ON hold_requests(requested_at) WHERE resolved_at IS NULL;
CREATE TABLE IF NOT EXISTS hold_replies (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    hold_id    INTEGER NOT NULL REFERENCES hold_requests(id) ON DELETE CASCADE,
    user_id    INTEGER,
    body       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hreply ON hold_replies(hold_id);

-- 업로드(수거 회차) — 작업 화면의 진행 칸 · 최근 업로드 표
CREATE TABLE IF NOT EXISTS uploads (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    created_by   INTEGER, created_at TEXT NOT NULL,
    cameras_json TEXT,                   -- [camera_id, ...]
    n_videos     INTEGER DEFAULT 0, n_photos INTEGER DEFAULT 0,
    n_done       INTEGER DEFAULT 0,      -- 판독 끝난 편수(진행률)
    n_failed     INTEGER DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'pending_check',   -- codes.UPLOAD_STATUS
    message      TEXT,
    run_id       INTEGER,                -- 이 묶음을 판독한 실행
    storage_mode TEXT,                   -- copy | ref (S3 결정 전이라 NULL 허용)
    src_root     TEXT,                   -- 올린 원래 경로 — API 응답에 내보내지 않는다
    finished_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_upl_created ON uploads(created_at);
-- 업로드 전 확인 창(04)의 폴더 한 줄 — 확인한 폴더만 먼저 올리고 나머지는 창에 남는다(W-37)
CREATE TABLE IF NOT EXISTS upload_folders (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    upload_id    INTEGER NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,
    folder_name  TEXT NOT NULL,          -- 올린 폴더 이름 그대로
    camera_id    INTEGER,                -- 자동 매칭 또는 사람이 고름(W-34)
    name_fixed   INTEGER DEFAULT 0,      -- 「이름 자동 보정」
    n_videos     INTEGER DEFAULT 0, n_photos INTEGER DEFAULT 0,
    shot_min     TEXT, shot_max TEXT,
    check_json   TEXT,                   -- 점검 결과(날짜 이상 · 설치 기간 밖 등)
    offset_sec   INTEGER DEFAULT 0,      -- 날짜 보정(W-35 · W-36)
    confirmed_by INTEGER, confirmed_at TEXT,
    status       TEXT DEFAULT 'pending_check'
);
CREATE INDEX IF NOT EXISTS idx_uf_upload ON upload_folders(upload_id);

-- 카메라 별칭 · 설치 기간 (카메라 = site_master 한 줄)
CREATE TABLE IF NOT EXISTS camera_alias (
    alias      TEXT PRIMARY KEY,
    camera_id  INTEGER NOT NULL,
    created_by INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS camera_deployments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id    INTEGER NOT NULL,
    installed_at TEXT,
    retrieved_at TEXT,
    upload_id    INTEGER,
    note         TEXT,
    created_by   INTEGER, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_dep_cam ON camera_deployments(camera_id, installed_at);

-- 자주 보는 통계 (user_id NULL = 공용 기본 템플릿)
CREATE TABLE IF NOT EXISTS stat_presets (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER,
    name       TEXT NOT NULL,
    params     TEXT NOT NULL,            -- JSON
    is_default INTEGER DEFAULT 0,
    sort_order INTEGER DEFAULT 100,
    created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_preset_user ON stat_presets(user_id);

-- 영상 × 종 대표 썸네일 (K-5 · S-1: 한 영상에 여러 종이면 종마다 한 장)
CREATE TABLE IF NOT EXISTS video_thumbs (
    video_id   INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    species    TEXT NOT NULL,
    frame_idx  INTEGER,
    path       TEXT,
    hash       TEXT,
    boxes      TEXT,                     -- JSON (깨끗한 프레임 위에 따로 그린다)
    lqip       TEXT,
    ai_count   INTEGER,                  -- 그 종의 AI 개체수 · 확신 (카드 표시용)
    ai_conf    REAL,
    created_at TEXT,
    PRIMARY KEY (video_id, species)
);

-- 학습 후보 (확정 순간 자동 수집 — S4 에서 연결)
CREATE TABLE IF NOT EXISTS train_candidates (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id      INTEGER REFERENCES videos(id) ON DELETE SET NULL,
    frame_idx     INTEGER,
    track_id      INTEGER,
    detection_id  INTEGER,
    bbox          TEXT,                  -- JSON
    img_path      TEXT,                  -- 원본 프레임(깨끗한) 경로
    reason        TEXT NOT NULL,         -- codes.TRAIN_REASONS
    ai_species    TEXT, ai_conf REAL,
    label         TEXT,                  -- 확정 종(오검출은 background)
    note          TEXT,                  -- 오검출 세부(물그림자 · 나뭇가지 등) · 제외 사유
    score         REAL,
    dup_sim       REAL,
    status        TEXT NOT NULL DEFAULT 'pending',   -- codes.TRAIN_STATUS
    decided_by    INTEGER, decided_at TEXT,
    model_version TEXT,
    created_at    TEXT,
    UNIQUE(video_id, frame_idx, track_id)
);
CREATE INDEX IF NOT EXISTS idx_tc_status ON train_candidates(status, reason);

-- 앱 안 알림
CREATE TABLE IF NOT EXISTS notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    body       TEXT,
    link       TEXT,
    created_at TEXT NOT NULL,
    read_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_noti_user ON notifications(user_id, read_at);

-- 데이터 이행 기록 (한 번만 돌게)
CREATE TABLE IF NOT EXISTS schema_migrations (
    name        TEXT PRIMARY KEY,
    applied_at  TEXT NOT NULL,
    backup_path TEXT,
    detail      TEXT
);
"""

# 기존 표에 새로 붙인 칸의 색인 — 칸을 붙인 뒤에 만든다
INDEX_S2 = """
CREATE INDEX IF NOT EXISTS idx_videos_shot   ON videos(shot_at);
CREATE INDEX IF NOT EXISTS idx_videos_cam    ON videos(camera_id, shot_at);
CREATE INDEX IF NOT EXISTS idx_videos_upload ON videos(upload_id);
CREATE INDEX IF NOT EXISTS idx_videos_status ON videos(status);
CREATE INDEX IF NOT EXISTS idx_videos_hash   ON videos(file_hash);
"""


INDEX_S4 = """
CREATE INDEX IF NOT EXISTS idx_chg_grp ON change_log(grp);
"""


# ---- S3: 업로드 파일 한 줄 (업로드 전 확인 · 파일별 날짜 보정 · 실패 목록 · 이어 올리기) ----
# 판독 전까지 영상은 videos 에 넣지 않는다 — 0831 화면이 dominant=NULL 을 빈영상으로 세기 때문.
# 전송 · 정리 결과는 이 표에만 두고, 판독할 때 미리 읽은 촬영 시각 · 카메라 · 해시를 videos 로 옮긴다.
SCHEMA_S3 = """
CREATE TABLE IF NOT EXISTS upload_files (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    upload_id    INTEGER NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,
    folder_id    INTEGER REFERENCES upload_folders(id) ON DELETE CASCADE,
    rel_path     TEXT NOT NULL,          -- 올린 폴더 기준 상대경로 — API 응답에는 파일 이름만
    filename     TEXT NOT NULL,
    size         INTEGER, mtime TEXT,
    media_kind   TEXT,                   -- codes.MEDIA_KINDS
    shot_raw     TEXT, shot_src TEXT,    -- 원래 자리에서 읽은 값 (mediameta.read_shot)
    shot_at0     TEXT,                   -- 보정 전 촬영 시각
    shot_offset  INTEGER DEFAULT 0,      -- 파일별 보정(초). 폴더 보정은 upload_folders.offset_sec
    duration_sec REAL,
    file_hash    TEXT,
    status       TEXT DEFAULT 'pending', -- codes.UPLOAD_FILE_STATUS
    dest_path    TEXT,                   -- 앱 저장소 안 경로(복사본)
    stored_name  TEXT,                   -- 저장 이름(이름 같고 내용 다르면 「(2)」)
    dup_of       INTEGER,                -- 중복이면 같은 내용의 videos.id 또는 upload_files.id
    video_id     INTEGER,                -- 판독 뒤 videos.id
    error        TEXT
);
CREATE INDEX IF NOT EXISTS idx_uf_files  ON upload_files(upload_id, status);
CREATE INDEX IF NOT EXISTS idx_uf_folder ON upload_files(folder_id);
CREATE INDEX IF NOT EXISTS idx_uf_hash   ON upload_files(file_hash);
"""
UPLOAD_FILE_EXTRA = [
    ("sat_pre", "REAL"),      # 업로드 전 첫 프레임 채도(밤낮 대조용 표본만, 나머지 NULL)
    ("org_home", "TEXT"),     # 0927 #21: 정리 전 자리(확정 취소하면 되돌림)
    ("org_sig", "TEXT"),      # 정리에 쓴 결과 · 형식 — 같으면 다시 옮기지 않음
    ("org_at", "TEXT"),
    ("orig_cur", "TEXT"),     # 0927b #12: 이 PC 사용자 원본의 지금 자리(원본 정리가 옮기는 파일 — 앱 저장소 복사본이 아님)
    ("org_root", "TEXT"),     # 0928(사용자 01:20): 이 파일의 원본 정리 뿌리 — 폴더 여러 개를 끌어다 놓고 폴더마다 원본 폴더를 고른 때(없으면 uploads.orig_root)
    ("fp", "TEXT"),           # 0928(사용자 12:11): 빠른 지문 — sha256(크기 8바이트 + 앞 64KB + 뒤 64KB) 40자. 올리기 전 같은 파일 경고
    ("orig_name", "TEXT"),    # 0928(사용자 12:11 「서버에 영상 원본까지」): 서버 보관소 그 편 폴더 안 원본 파일 이름(orig.mp4) — 없으면 프레임만 받은 편
]


def add_columns(conn, table, extra):
    """없는 칸만 붙인다 (0831 migrate() 와 같은 방식)"""
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, decl in extra:
        if name not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


# ---- C1: 서버 보관소 · 판독 작업 줄 ----
# 보관소 archive_root/<카메라>/<촬영 연-월>/<영상 해시>/ — 프레임(f000.jpg …) · meta.json · ai_<버전>.json.
# 판독 작업 줄 = 이 표 하나. 웹 · API 프로세스가 넣고, 판독 작업자(같은 프로세스 스레드 또는 따로 뜬
# 프로세스 — GPU 가 여러 대여도)가 하나씩 가져간다. SQL 은 표준 문법만(PostgreSQL 로 옮길 수 있게).
SCHEMA_C1 = """
CREATE TABLE IF NOT EXISTS infer_jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    upload_id   INTEGER NOT NULL,
    file_id     INTEGER NOT NULL UNIQUE,     -- upload_files.id
    status      TEXT NOT NULL DEFAULT 'queued',   -- queued · running · done · failed · held(판독 중지)
    prio        INTEGER DEFAULT 0,           -- 작을수록 먼저
    attempts    INTEGER DEFAULT 0,
    worker      TEXT,                        -- 가져간 작업자 이름
    created_at  TEXT, started_at TEXT, finished_at TEXT,
    error       TEXT
);
CREATE INDEX IF NOT EXISTS idx_ij_status ON infer_jobs(status, prio, id);
CREATE INDEX IF NOT EXISTS idx_ij_upload ON infer_jobs(upload_id);
"""

VIDEO_EXTRA_C1 = [
    ("archive_rel", "TEXT"),      # 보관소 안 폴더(<카메라>/<연-월>/<해시>) — 응답에는 마지막 이름만
]

UPLOAD_FILE_EXTRA_C1 = [
    ("n_frames", "INTEGER"),      # 올리기 도구가 보낸다고 한 프레임 수(1초 1장)
    ("frame_w", "INTEGER"), ("frame_h", "INTEGER"),
    ("archive_bytes", "INTEGER"),  # 보관소에 쌓인 프레임 용량(보관소 크기를 폴더를 돌지 않고 셈)
    ("archive_rel", "TEXT"),       # 보관소 안 폴더 — 올리기 도구로 받은 파일(dest_path 는 비어 있다)
]


# ---- C2: 올리기 도구(mode agent) — 이 PC 업로드 ↔ 서버 업로드 ----
AGENT_EXTRA = {
    "sessions": [("server_token", "TEXT")],            # 서버 세션 토큰(로그인한 서버 계정)
    "uploads": [("server_upload_id", "INTEGER")],      # 서버 수신 API 의 업로드 번호
    "upload_folders": [("server_folder_id", "INTEGER")],
    "upload_files": [("server_file_id", "INTEGER"),    # 서버 받기 번호
                     ("sent_at", "TEXT")],             # 프레임을 다 보낸 시각(done)
}


# ---- 0926: 세부 종 동정 · 천연기념물 칸 ----
# species = 확정 종(상위 분류군이면 그 이름 — 통계 · 모니터링 축은 그대로), sub_* = 사람이 고른 세부 종.
# sci_name · grade · natmon 스냅샷은 세부 종이 있으면 세부 종 값(야장 · 보호종 판정이 따름).
OBS_EXTRA = [
    ("sub_ktsn", "TEXT"),                 # 국가생물종목록 KTSN
    ("sub_name", "TEXT"),                 # 세부 종 국명(확정 당시)
    ("natmon",   "INTEGER DEFAULT 0"),    # 천연기념물(확정 당시)
]


# ---- S5e: 개인화 설정(계정별 서버 저장) · 베스트 컷 A급 계산값 · 판독 모델 버전 ----
SCHEMA_S5E = """
CREATE TABLE IF NOT EXISTS user_prefs (
    user_id    INTEGER NOT NULL,
    key        TEXT NOT NULL,
    value      TEXT NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (user_id, key)
);
-- 베스트 컷 A급 판정에 쓰는 영상별 값(한 번 계산해 두고 기준만 바꿔 다시 거른다). sig = 박스가 바뀌면 다시 계산
CREATE TABLE IF NOT EXISTS best_metrics (
    video_id   INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
    species    TEXT,
    det_id     INTEGER,
    frame_idx  INTEGER,
    x INTEGER, y INTEGER, w INTEGER, h INTEGER, fw INTEGER, fh INTEGER,
    conf       REAL,
    sharp      REAL,
    short_frac REAL,
    edge       INTEGER,
    sig        TEXT,
    algo       INTEGER,
    computed_at TEXT
);
"""

TRAIN_EXTRA_S6 = [   # S6: 참조 DB(학습 데이터)와 가장 비슷한 정도(/v1/neighbors) — 97% 이상이면 중복으로 자동 제외
    ("ref_sim", "REAL"),
    ("ref_ver", "TEXT"),                            # 비교한 참조 DB 버전(버전이 바뀌면 다시 잰다)
]

BEST_METRIC_EXTRA = [   # 0929(사용자 02:54): 베스트 컷 새 기준 — 동물이 나온 초 · 화면 전체 선명도
    ("present_sec", "INTEGER"),   # 그 종 박스가 있는 프레임 수(1초 1장 → 초)
    ("vsharp", "REAL"),           # 대표 프레임 전체 선명도(회색조 · 짧은 변 480px 라플라시안 분산)
]

VIDEO_EXTRA_S5E = [
    ("ai_version", "TEXT"),       # 판독에 쓴 AI 버전(참조 DB 버전) — 16 AI 성장 기록. 비어 있으면 v1.0(배포 버전)
]


def migrate(conn):
    conn.executescript(SCHEMA_S2)
    conn.executescript(SCHEMA_S5E)
    add_columns(conn, "videos", VIDEO_EXTRA_S5E)
    add_columns(conn, "best_metrics", BEST_METRIC_EXTRA)
    add_columns(conn, "train_candidates", TRAIN_EXTRA_S6)
    add_columns(conn, "observations", OBS_EXTRA)
    conn.executescript(SCHEMA_S3)
    conn.executescript(SCHEMA_C1)
    for table, extra in AGENT_EXTRA.items():
        add_columns(conn, table, extra)
    add_columns(conn, "videos", VIDEO_EXTRA_C1)
    add_columns(conn, "upload_files", UPLOAD_FILE_EXTRA_C1)
    add_columns(conn, "upload_files", UPLOAD_FILE_EXTRA)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_uf_fp ON upload_files(fp)")
    for table, extra in (("videos", VIDEO_EXTRA), ("users", USER_EXTRA), ("runs", RUN_EXTRA),
                         ("detections", DET_EXTRA), ("best_photos", BEST_EXTRA),
                         ("change_log", CHANGE_EXTRA), ("train_candidates", TRAIN_EXTRA),
                         ("uploads", UPLOAD_EXTRA)):
        add_columns(conn, table, extra)
    conn.executescript(INDEX_S2)
    conn.executescript(INDEX_S4)
    conn.commit()


def backup(conn, name: str) -> str:
    """되돌릴 수 없는 이행 직전의 DB 전체 사본.

    SQLite backup API 를 쓴다 — WAL 모드에서 파일을 그냥 복사하면 -wal 에 남은
    최근 기록이 빠질 수 있다. 위치: work/backups/camtrap_<시각>_before_<name>.db
    """
    d = cfg.work_dir / "backups"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"camtrap_{datetime.now().strftime('%Y%m%d_%H%M%S')}_before_{name}.db"
    dst = sqlite3.connect(str(p))
    try:
        conn.commit()
        conn.backup(dst)
    finally:
        dst.close()
    return str(p)


def migration_done(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM schema_migrations WHERE name=?", (name,)).fetchone() is not None


def mark_migration(conn, name: str, backup_path=None, detail=None):
    conn.execute("INSERT OR REPLACE INTO schema_migrations(name,applied_at,backup_path,detail)"
                 " VALUES(?,?,?,?)", (name, now(), backup_path, detail))
    conn.commit()


def init_db(seed: bool = True):
    conn = connect()
    conn.executescript(SCHEMA)
    conn.commit()
    migrate(conn)
    from .master import init_master
    init_master(conn, now)
    from . import ksl                         # 0926: 국가 표준 종목록(앱에 든 판)
    ksl.init(conn)
    from .migrations import run_all          # S2: 데이터 이행(한 번만, 바꾸기 전 자동 백업)
    run_all(conn)
    from .stats import seed_presets           # S4: 모니터링 [자주 보는 통계] 공용 기본 템플릿 5종
    seed_presets(conn, now)
    from .species import set_names_from       # S4: 종 목록에서 바꾼 이름을 AI 판정 이름에도
    set_names_from(conn)
    if seed:
        seed_data(conn)
    return conn


def seed_data(conn):
    """최초 실행 시 기본 계정 + 더미 모델 생성"""
    cur = conn.execute("SELECT COUNT(*) c FROM users")
    if cur.fetchone()["c"] > 0:
        return

    # S4(2026-09-24): 배포 계정은 「작업자 (승인)」 1 · 「작업자」 1 — 둘 다 첫 로그인 때 비밀번호 변경.
    #   admin 은 개발자 계정(AI 관리 · 계정 관리). 배포 계정은 관리 화면에 들어갈 수 없다.
    users = [
        ("admin",    "관리자",     "admin1234",  "admin"),
        ("approver", "승인 작업자", "appr1234",   "approver"),
        ("worker",   "작업자",     "work1234",   "worker"),
    ]
    if cfg.is_server:
        # C1: 서버는 인터넷에 열려 있다 — 누구나 아는 기본 비밀번호 대신 처음 켤 때 무작위로 만든다.
        #     관리자 키로 /v1/admin/info(서버정보_보기.bat)에서 보고, 첫 로그인 때 바꾸면 더는 보이지 않는다.
        users = [(u, d, _initial_pw(), r) for (u, d, _pw, r) in users]
        _save_initial(users)
    for username, disp, pw, role in users:
        ph, salt = hash_password(pw)
        conn.execute(
            "INSERT INTO users(username,display_name,password_hash,salt,role,created_at,must_change_pw)"
            " VALUES(?,?,?,?,?,?,1)", (username, disp, ph, salt, role, now()))

    # 설정된 벡터 DB 폴더를 검사해 등록
    init = cfg.initial_model
    if init:
        from .modelstore import inspect
        info = inspect(init["path"])
        conn.execute(
            "INSERT OR IGNORE INTO models"
            "(name,version,path,classes_json,n_vectors,note,created_by,created_at,is_active)"
            " VALUES(?,?,?,?,?,?,?,?,1)",
            (init["name"], init["version"], init["path"],
             json.dumps(info["classes"], ensure_ascii=False), info["n_vectors"],
             "최초 자동 등록", 1, now()))
        conn.commit()
        state = "정상" if info["ok"] else ("누락: " + ", ".join(info["missing"]) if info["missing"] else info["error"])
        print(f"[db] 모델 등록 {init['name']} {init['version']} -> {state}"
              f" (클래스 {len(info['classes'])}, 벡터 {info['n_vectors']})")

    conn.commit()             # C1: 모델 등록이 없을 때(서버)도 계정이 확실히 남게
    if cfg.is_server:
        print("[db] 기본 계정 생성: admin · approver · worker — 첫 비밀번호는 관리자 키로 /v1/admin/info 에서")
    else:
        print("[db] 기본 계정 생성: admin/admin1234, approver/appr1234, worker/work1234")


INITIAL_FILE = "initial_accounts.json"


def _initial_pw() -> str:
    import string
    abc = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(abc) for _ in range(10))
        if not pw.isdigit():
            return pw


def _save_initial(users):
    p = cfg.work_dir / INITIAL_FILE
    p.write_text(json.dumps({u: pw for (u, _d, pw, _r) in users}, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def initial_accounts(conn) -> list:
    """C1: 아직 첫 비밀번호 그대로인 계정만 [{username, role, password}] — 관리자 키 응답(/v1/admin/info) 전용"""
    p = cfg.work_dir / INITIAL_FILE
    if not p.exists():
        return []
    try:
        pws = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    for r in conn.execute("SELECT username, role, password_hash, salt, must_change_pw FROM users").fetchall():
        pw = pws.get(r["username"])
        if pw and r["must_change_pw"] and hash_password(pw, r["salt"])[0] == r["password_hash"]:
            out.append({"username": r["username"], "role": r["role"], "password": pw})
    return out


def log(conn, user_id, action, target_type=None, target_id=None, detail=None):
    conn.execute(
        "INSERT INTO audit_log(user_id,action,target_type,target_id,detail,created_at)"
        " VALUES(?,?,?,?,?,?)", (user_id, action, target_type, target_id, detail, now()))
    conn.commit()
