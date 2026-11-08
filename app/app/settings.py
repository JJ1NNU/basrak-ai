"""앱 화면에서 수정하는 설정 저장소.

config.yaml 은 '초기값', 여기(DB)에 저장된 값이 '현재값'입니다.
DB 위치 자체(base_dir/work_dir)는 yaml 로만 정합니다.
"""
import sqlite3

# 앱에서 수정 가능한 항목
EDITABLE = {
    "video_root":     "영상 폴더 1",
    "video_root2":    "영상 폴더 2",     # 0831: [작업 선택] 라디오 후보 2번째
    "models_dir":     "모델 보관 폴더",
    "dino_model_dir": "DINOv3 체크포인트",
    "sam_checkpoint": "SAM3 체크포인트",
}

_cache = None


def _conn(db_path):
    c = sqlite3.connect(db_path, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE IF NOT EXISTS settings("
              "key TEXT PRIMARY KEY, value TEXT, updated_by INTEGER, updated_at TEXT)")
    return c


def load(db_path) -> dict:
    global _cache
    try:
        c = _conn(db_path)
        _cache = {r["key"]: r["value"]
                  for r in c.execute("SELECT key,value FROM settings").fetchall()}
        c.close()
    except Exception:
        _cache = {}
    return _cache


def get(db_path, key):
    global _cache
    if _cache is None:
        load(db_path)
    return _cache.get(key)


def set_many(db_path, items: dict, user_id=None):
    from datetime import datetime
    now = datetime.now().isoformat(timespec="seconds")
    c = _conn(db_path)
    for k, v in items.items():
        if k not in EDITABLE:
            continue
        if v is None or str(v).strip() == "":
            c.execute("DELETE FROM settings WHERE key=?", (k,))       # 초기값으로 되돌림
        else:
            c.execute("INSERT INTO settings(key,value,updated_by,updated_at) VALUES(?,?,?,?)"
                      " ON CONFLICT(key) DO UPDATE SET value=excluded.value,"
                      " updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                      (k, str(v).strip(), user_id, now))
    c.commit(); c.close()
    load(db_path)
    return _cache


def reset(db_path, key, user_id=None):
    c = _conn(db_path)
    c.execute("DELETE FROM settings WHERE key=?", (key,))
    c.commit(); c.close()
    load(db_path)
