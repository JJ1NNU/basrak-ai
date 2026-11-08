"""C1: 서버 보관소(영구) — 판독에 쓴 프레임 · AI 판독 결과 JSON · 영상 정보.

archive_root/
  <카메라>/<촬영 연-월>/<영상 해시>/
    meta.json            파일 이름 · 촬영일시 · 길이 · 해상도 · 올린 사람 · 올린 PC · 업로드 번호
    orig.<확장자>         원본 영상 · 사진(0928 사용자 12:11 — 올리기 도구가 원본을 보내고 서버가 프레임을 뽑음, app/extract.py)
    f000.jpg … fNNN.jpg  JPEG(q95) — 다시 압축하지 않는다(재판독해도 같은 결과). 전에는 올리기 도구가 뽑아 보냄
    ai_<버전>.json       AI 판독 결과(프레임별 박스 · 신뢰도 · kNN 표 · 우세종 · 모델 버전), 재판독하면 버전별로

검수 뒤 바뀐 결과는 DB(videos · detections · observations · change_log)에 남는다. 박스 그림은 저장하지 않는다.
보관소 경로는 응답에 내보내지 않는다(결정 29) — 관리자 응답에만 전체 경로.
"""
import json, os, re, shutil, threading, time
from datetime import datetime
from pathlib import Path

from .config import cfg

FRAME_RE = re.compile(r"^f(\d{3,5})\.jpg$", re.I)
SAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
MAX_FRAME_BYTES = 12 * 2**20


class ArchiveError(Exception):
    pass


class ArchiveFull(ArchiveError):
    """남은 공간이 storage.stop_free_gb 아래 — 받지 않는다(507)"""


def root() -> Path:
    return Path(cfg.archive_root)


def ensure():
    root().mkdir(parents=True, exist_ok=True)
    return root()


def _safe(name, default="미지정"):
    s = SAFE.sub("_", str(name or "")).strip().strip(".")
    return s or default


def rel_dir(camera, shot_at, file_hash) -> str:
    """<카메라>/<촬영 연-월>/<영상 해시> — 촬영일시를 모르면 「날짜없음」. 구분자는 / (DB 값, OS 무관)"""
    ym = str(shot_at or "")[:7]
    ym = ym if re.fullmatch(r"\d{4}-\d{2}", ym) else "날짜없음"
    h = re.sub(r"[^0-9a-fA-F]", "", str(file_hash or ""))[:40] or "nohash"
    return f"{_safe(camera)}/{ym}/{h.lower()}"


def _join(base: Path, rel) -> Path:
    b = Path(base).resolve()
    p = (b / rel).resolve()
    if b not in p.parents and p != b:
        raise ArchiveError("보관소 밖 경로")
    return p


def abs_dir(rel) -> Path:
    """쓰는 곳 — 언제나 지금 보관소(archive_root)"""
    return _join(root(), rel)


def read_dirs(rel) -> list:
    """읽는 곳 — 지금 보관소 먼저, 그다음 옮기는 중인 옛 보관소(위치를 바꾼 뒤 · 다 옮기기 전)"""
    out = [abs_dir(rel)]
    for r in _move["from"]:
        try:
            out.append(_join(r, rel))
        except ArchiveError:
            pass
    return out


def frame_name(i: int) -> str:
    return f"f{int(i):03d}.jpg"


def frame_index(name) -> int:
    m = FRAME_RE.match(Path(str(name or "")).name)
    return int(m.group(1)) if m else -1


def is_jpeg(b: bytes) -> bool:
    return len(b) > 4 and b[:3] == b"\xff\xd8\xff"


def put_frames(rel, items) -> int:
    """[(번호, JPEG 바이트)] → 보관소에 그대로 쓴다(임시 파일 → 바꾸기). 같은 번호는 덮어씀(이어 보내기). 쓴 바이트 수"""
    d = abs_dir(rel)
    d.mkdir(parents=True, exist_ok=True)
    n = 0
    for i, b in items:
        if i < 0 or i > 99999:
            raise ArchiveError(f"프레임 번호가 잘못되었습니다: {i}")
        if not is_jpeg(b):
            raise ArchiveError(f"JPEG 가 아닙니다: {frame_name(i)}")
        if len(b) > MAX_FRAME_BYTES:
            raise ArchiveError(f"프레임이 너무 큽니다: {frame_name(i)}")
        p = d / frame_name(i)
        tmp = d / (frame_name(i) + ".part")
        tmp.write_bytes(b)
        os.replace(tmp, p)
        n += len(b)
    return n


def frames(rel) -> list:
    """보관소 프레임 파일 [(번호, 경로)] 번호 순 — 옮기는 중이면 옛 보관소 것도(같은 번호는 지금 보관소 것)"""
    got = {}
    for d in read_dirs(rel):
        if not d.is_dir():
            continue
        for p in d.iterdir():
            if FRAME_RE.match(p.name):
                got.setdefault(frame_index(p.name), p)
    return sorted(got.items())


def frame_path(rel, i) -> Path:
    """있는 파일 경로(지금 보관소 → 옛 보관소). 어디에도 없으면 지금 보관소 자리"""
    ds = read_dirs(rel)
    for d in ds:
        p = d / frame_name(i)
        if p.is_file():
            return p
    return ds[0] / frame_name(i)


def dir_bytes(rel) -> int:
    return sum(p.stat().st_size for _i, p in frames(rel))


def load_frames(rel):
    """판독용 — BGR 프레임 목록 · (W, H). 한글 경로에서도 열리게 imdecode"""
    import cv2, numpy as np
    out, wh = [], None
    for _i, p in frames(rel):
        f = cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)
        if f is None or not f.size:
            raise ArchiveError(f"프레임을 열 수 없습니다: {p.name}")
        if wh is None:
            wh = (f.shape[1], f.shape[0])
        out.append(f)
    return out, wh


def write_json(rel, name, data):
    d = abs_dir(rel)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (name + ".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, d / name)


ORIG_EXT = re.compile(r"^\.[a-z0-9]{1,6}$")


def orig_name(filename) -> str:
    """0928(12:11): 보관소에 두는 원본 파일 이름 — orig + 원래 확장자(소문자). 사진 · 영상 판별(read_frames)이 확장자를 본다"""
    ext = Path(str(filename or "")).suffix.lower()
    return "orig" + (ext if ORIG_EXT.match(ext) else ".bin")


def orig_path(rel, name):
    """원본 파일 — 지금 보관소 먼저, 옮기는 중이면 옛 보관소도(read_dirs). 없으면 None"""
    if not rel or not name:
        return None
    for d in read_dirs(rel):
        p = d / name
        if p.is_file():
            return p
    return None


def ai_name(version) -> str:
    return f"ai_{_safe(version or 'local', 'local')}.json"


# ---------------------------------------------------------------- 공간
def _fixed_drives():
    """윈도우 고정 디스크(C: · D: …). 다른 OS 는 빈 목록(→ 보관소 · DB 가 있는 마운트만)"""
    if os.name != "nt":
        return []
    try:
        import ctypes
        k = ctypes.windll.kernel32
        mask = k.GetLogicalDrives()
        out = []
        for i in range(26):
            if mask & (1 << i):
                d = f"{chr(65 + i)}:\\"
                if k.GetDriveTypeW(ctypes.c_wchar_p(d)) == 3:        # DRIVE_FIXED
                    out.append(d)
        return out
    except Exception:
        return []


def _mount_of(p: Path) -> str:
    p = Path(p)
    while not p.exists() and p.parent != p:
        p = p.parent
    if os.name == "nt":
        return (p.resolve().drive or str(p)[:2]) + "\\"
    p = p.resolve()
    try:
        dev = p.stat().st_dev
        while p.parent != p and p.parent.stat().st_dev == dev:
            p = p.parent
    except OSError:
        pass
    return str(p)


def drives() -> list:
    """드라이브별 전체 · 남은 공간(GB). holds = 그 드라이브에 있는 것(보관소 · DB)"""
    places = {"archive": root(), "db": Path(cfg.db_path).parent}
    marks = {}
    for k, p in places.items():
        marks.setdefault(_mount_of(p).upper() if os.name == "nt" else _mount_of(p), []).append(k)
    names = _fixed_drives() or []
    seen = {n.upper() if os.name == "nt" else n for n in names}
    for m in marks:
        if m not in seen:
            names.append(m); seen.add(m)
    out = []
    for n in names:
        key = n.upper() if os.name == "nt" else n
        try:
            du = shutil.disk_usage(n)
        except OSError:
            continue
        out.append({"drive": n.rstrip("\\") if os.name == "nt" else n,
                    "total_gb": round(du.total / 2**30, 1), "free_gb": round(du.free / 2**30, 1),
                    "used_gb": round((du.total - du.free) / 2**30, 1), "holds": marks.get(key, [])})
    return out


def free_gb(p=None) -> float:
    p = Path(p or root())
    while not p.exists() and p.parent != p:
        p = p.parent
    return round(shutil.disk_usage(str(p)).free / 2**30, 1)


def usage(conn, check=False) -> dict:
    """보관소 크기 · 편수 — DB 로 센다. check=True(관리자 정보)면 지금 보관소에 폴더가 없는 편 수(missing)도"""
    r = conn.execute("SELECT COUNT(*) n, COALESCE(SUM(n_frames),0) f, COALESCE(SUM(archive_bytes),0) b"
                     " FROM upload_files WHERE archive_bytes IS NOT NULL AND status IN ('copied','done')").fetchone()
    v = conn.execute("SELECT COUNT(*) c FROM videos WHERE archive_rel IS NOT NULL").fetchone()["c"]
    out = {"n_items": r["n"], "n_videos": v, "n_frames": r["f"], "bytes": r["b"],
           "gb": round(r["b"] / 2**30, 2)}
    if check:
        miss = 0
        for x in conn.execute("SELECT archive_rel FROM upload_files WHERE archive_bytes IS NOT NULL"
                              " AND status IN ('copied','done')"):
            try:
                if not abs_dir(x["archive_rel"]).is_dir():
                    miss += 1
            except ArchiveError:
                miss += 1
        out["missing"] = miss
    return out


_last = {"t": 0.0, "state": None}
_lock = threading.Lock()


def check_space(conn, force=False) -> dict:
    """남은 공간 점검. warn_free_gb 아래면 관리자에게 알림(하루 한 번), stop_free_gb 아래면 받기를 멈춘다.
    1분에 한 번만 실제로 잰다."""
    now_t = time.time()
    with _lock:
        if not force and _last["state"] and now_t - _last["t"] < 60:
            return _last["state"]
    st = cfg.storage
    warn, stop = float(st.get("warn_free_gb", 20)), float(st.get("stop_free_gb", 2))
    free = free_gb()
    state = {"free_gb": free, "warn_free_gb": warn, "stop_free_gb": stop,
             "low": free < warn, "full": free < stop}
    if state["low"]:
        _notify_low(conn, free, warn)
    with _lock:
        _last.update(t=now_t, state=state)
    return state


def _notify_low(conn, free, warn):
    from .db import now
    since = datetime.fromtimestamp(time.time() - 86400).isoformat(timespec="seconds")
    if conn.execute("SELECT 1 FROM notifications WHERE kind='storage_low' AND created_at>=? LIMIT 1",
                    (since,)).fetchone():
        return
    drv = _mount_of(root())
    body = f"보관소 드라이브({drv.rstrip(chr(92))}) 남은 공간 {free:.1f}GB — {warn:g}GB 아래입니다"
    for u in conn.execute("SELECT id FROM users WHERE role='admin' AND is_active=1").fetchall():
        conn.execute("INSERT INTO notifications(user_id, kind, body, link, created_at) VALUES(?,?,?,?,?)",
                     (u["id"], "storage_low", body, None, now()))
    conn.commit()
    print(f"[archive] {body}", flush=True)


def ensure_room(conn):
    s = check_space(conn)
    if s["full"]:
        raise ArchiveFull(f"보관소 남은 공간이 {s['free_gb']}GB 입니다 — {s['stop_free_gb']:g}GB 아래라 받지 않습니다")
    return s


def storage_report(conn, admin=True) -> dict:
    """/api/admin/storage · /v1/admin/info 공용"""
    s = check_space(conn, force=True)
    mv = {k: v for k, v in _move.items() if k != "from"}
    mv["from"] = [str(x) if admin else Path(x).name for x in _move["from"]]
    return {"mode": cfg.mode, "archive_root": str(root()) if admin else root().name,
            "archive_drive": _mount_of(root()), "archive": usage(conn, check=admin), "move": mv, "drives": drives(),
            "free_gb": s["free_gb"], "warn_free_gb": s["warn_free_gb"], "stop_free_gb": s["stop_free_gb"],
            "low": s["low"], "full": s["full"]}


# ---------------------------------------------------------------- C3: 옛 화면 주소 → 보관소
_VIRT = re.compile(r"^u(\d+)/f(\d{3,5})_C\.jpg$")


def virtual_frame(rel):
    """C3: 서버 판독은 work/frames 에 그림을 만들지 않는다. 판독 결과(anomaly_json frames[].C)에는
    옛 모양 주소 「u<받기 번호>/fNNN_C.jpg」를 그대로 두고, 이 함수가 보관소 프레임으로 바꿔 준다
    → 검수 v2 · 베스트 컷 · 썸네일 · 학습 후보가 코드 변경 없이 보관소 프레임을 쓴다. 없으면 None"""
    m = _VIRT.match(str(rel or "").replace("\\", "/"))
    if not m:
        return None
    from .db import connect
    r = connect().execute("SELECT archive_rel FROM upload_files WHERE id=?", (int(m.group(1)),)).fetchone()
    if not r or not r["archive_rel"]:
        return None
    p = frame_path(r["archive_rel"], int(m.group(2)))
    return p if p.is_file() else None


# ---------------------------------------------------------------- 보관소 위치를 바꾼 뒤(C2 실제 검증에서 드러남)
# 업데이트 zip 의 server_overrides.yaml 로 archive_root 를 바꾸면 DB 의 archive_rel(상대 경로)은 그대로인데
# 이미 받은 프레임은 옛 위치에 남는다 → 켤 때 옛 위치(DB 에 적어 둔 지난 위치들 + 설치 기본 위치)를 찾아
# ① 읽기는 옛 위치에서도(read_dirs) ② 뒤에서 한 편씩 새 위치로 옮긴다(복사 → 크기 확인 → 옛 파일 지움).
_move = {"from": [], "running": False, "total": 0, "moved": 0, "failed": 0, "last_error": None,
         "started_at": None, "finished_at": None}
ROOTS_KEY = "archive.roots"


def _norm(p) -> str:
    return os.path.normcase(str(Path(p).resolve()))


def _known_roots(conn) -> list:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (ROOTS_KEY,)).fetchone()
    try:
        out = json.loads(r["value"]) if r and r["value"] else []
    except ValueError:
        out = []
    dflt = cfg.raw.get("archive_default")        # 서버 모드: <설치 폴더>/archive(지난 위치를 적어 두기 전 판)
    if dflt and dflt not in out:
        out.append(dflt)
    return out


def on_start(conn):
    """켤 때 한 번 — 지금 위치를 적어 두고, 옛 위치에 남은 편이 있으면 읽기에 넣고 뒤에서 옮긴다"""
    from .db import now
    conn.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT, updated_by INTEGER, updated_at TEXT)")
    cur = _norm(root())
    known = _known_roots(conn)
    olds = []
    for r in known:
        if _norm(r) != cur and Path(r).is_dir() and _norm(r) not in [_norm(x) for x in olds]:
            olds.append(str(Path(r)))
    keep = [str(root())] + [r for r in known if _norm(r) != cur]
    conn.execute("INSERT INTO settings(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET"
                  " value=excluded.value, updated_at=excluded.updated_at",
                  (ROOTS_KEY, json.dumps(keep, ensure_ascii=False), now()))
    conn.commit()
    rels = [x["archive_rel"] for x in conn.execute(
        "SELECT DISTINCT archive_rel FROM upload_files WHERE archive_rel IS NOT NULL")]
    todo = []
    for o in olds:
        for rel in rels:
            try:
                if _join(o, rel).is_dir():
                    todo.append((o, rel))
            except ArchiveError:
                pass
    _move.update(**{"from": olds if todo else [], "running": bool(todo), "total": len(todo), "moved": 0,
                    "failed": 0, "last_error": None, "started_at": now() if todo else None, "finished_at": None})
    if todo:
        print(f"[archive] 옛 보관소에 {len(todo)}편 — 새 위치로 옮깁니다 ({', '.join(olds)} → {root()})", flush=True)
        threading.Thread(target=_move_all, args=(todo,), daemon=True, name="archive-move").start()
    return dict(_move)


def _move_one(old_root, rel):
    src, dst = _join(old_root, rel), abs_dir(rel)
    dst.mkdir(parents=True, exist_ok=True)
    for p in sorted(src.iterdir()):
        if not p.is_file() or p.name.endswith(".part"):
            continue
        q = dst / p.name
        if not q.exists():                       # 새 위치에 이미 있으면(다시 보낸 프레임 · 새 결과) 그것이 새것
            tmp = dst / (p.name + ".part")
            shutil.copy2(p, tmp)
            if tmp.stat().st_size != p.stat().st_size:
                tmp.unlink()
                raise ArchiveError(f"복사 크기가 다릅니다: {rel}/{p.name}")
            os.replace(tmp, q)
        p.unlink()
    for p in src.iterdir():                      # .part 찌꺼기
        if p.is_file():
            p.unlink()
    d, base = src, Path(old_root).resolve()
    while d != base and d.is_dir() and not any(d.iterdir()):
        d.rmdir()
        d = d.parent


def _move_all(todo):
    from .db import now
    for o, rel in todo:
        try:
            _move_one(o, rel)
            _move["moved"] += 1
        except Exception as e:                   # 옮기지 못한 편은 옛 위치에 그대로 — 읽기는 계속 된다
            _move["failed"] += 1
            _move["last_error"] = f"{rel}: {e}"[:300]
    _move.update(running=False, finished_at=now())
    print(f"[archive] 옮기기 끝 — {_move['moved']}편" + (f" · 실패 {_move['failed']}편 (옛 위치에 남음)"
                                                           if _move["failed"] else ""), flush=True)
    if not _move["failed"]:
        _move["from"] = []
