"""C1: 판독 작업자 — 작업 줄(infer_jobs)에서 한 편씩 가져와 보관소 프레임으로 판독한다.

서버 모드(mode: server)에서 웹 · API 와 같은 프로세스의 스레드로 뜬다(worker.threads, 기본 1).
작업 줄이 DB 표라 판독 작업자를 따로 띄워 늘릴 수 있다(GPU 가 여러 대 · 웹 서버와 GPU 서버를 나눌 때):
    python -m app.worker          (같은 설정 파일 CAMTRAP_CONFIG, 같은 DB · 보관소를 보는 곳에서)

한 편 = 보관소 프레임 읽기 → 판독(RealPipeline 규칙 그대로) → videos · detections 저장(0831 과 같은 모양)
→ 보관소 ai_<버전>.json → 썸네일. 업로드 하나 = 실행 하나(runs), 다 끝나면 올린 사람에게 「판독 완료」 알림.
GPU 엔진이 아직 준비 안 됨 · 연결 안 됨이면 그 편을 줄에 되돌리고 잠시 뒤 다시 한다(실패로 세지 않음).
"""
import json, os, socket, statistics, threading, time, traceback
from collections import deque
from pathlib import Path

from .config import cfg
from .db import connect, now
from . import archive as A

MAX_ATTEMPTS = 2
_wake = threading.Event()
_stop = threading.Event()
_threads = []
_state = {}                 # 작업자 이름 → {"job": id, "file": 이름, "since": 시각}


def enqueue(conn, upload_id, file_id, prio=0):
    """판독 줄에 넣는다. 업로드가 「판독 중지」 상태면 붙잡아 둔 채로(held) — [이어서 판독] 때 풀린다"""
    u = conn.execute("SELECT status FROM uploads WHERE id=?", (upload_id,)).fetchone()
    st = "held" if u and u["status"] == "stopped" else "queued"
    conn.execute("INSERT INTO infer_jobs(upload_id, file_id, status, prio, attempts, created_at)"
                 " VALUES(?,?,?,?,0,?) ON CONFLICT(file_id) DO UPDATE SET status=excluded.status,"
                 " attempts=0, error=NULL, worker=NULL, finished_at=NULL",
                 (upload_id, file_id, st, prio, now()))
    _wake.set()


def queue_pos(conn, upload_id):
    """이 업로드의 첫 대기 편 앞에 몇 편이 기다리는지(0 = 지금 판독 중이거나 바로 다음)"""
    r = conn.execute("SELECT MIN(id) m FROM infer_jobs WHERE upload_id=? AND status='queued'",
                     (upload_id,)).fetchone()
    if not r or r["m"] is None:
        return None
    return conn.execute("SELECT COUNT(*) c FROM infer_jobs WHERE status='queued' AND id<? AND upload_id!=?",
                        (r["m"], upload_id)).fetchone()["c"]


def counts(conn, upload_id) -> dict:
    return {r["status"]: r["c"] for r in conn.execute(
        "SELECT status, COUNT(*) c FROM infer_jobs WHERE upload_id=? GROUP BY status", (upload_id,))}


def claim(conn, name):
    """대기 중인 한 편을 가져간다(BEGIN IMMEDIATE — 작업자가 여럿이어도 한 편은 한 곳에서만)"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        r = conn.execute("SELECT * FROM infer_jobs WHERE status='queued' ORDER BY prio, id LIMIT 1").fetchone()
        if r:
            conn.execute("UPDATE infer_jobs SET status='running', worker=?, started_at=? WHERE id=?",
                         (name, now(), r["id"]))
        conn.execute("COMMIT")
        return r
    except Exception:
        conn.execute("ROLLBACK")
        raise


def hold(conn, upload_id):
    """[판독 중지](N-3) — 기다리는 편을 붙잡아 둔다. 지금 판독 중인 편은 끝까지 한다"""
    conn.execute("UPDATE infer_jobs SET status='held' WHERE upload_id=? AND status='queued'", (upload_id,))
    conn.execute("UPDATE uploads SET status='stopped' WHERE id=?", (upload_id,))
    conn.commit()


def release(conn, upload_id):
    """[이어서 판독] — 붙잡아 둔 편과 실패한 편을 다시 줄에"""
    conn.execute("UPDATE infer_jobs SET status='queued', attempts=0, error=NULL, worker=NULL"
                 " WHERE upload_id=? AND status IN ('held','failed')", (upload_id,))
    conn.execute("UPDATE upload_files SET status='copied', error=NULL WHERE upload_id=? AND status='failed'"
                 " AND archive_rel IS NOT NULL AND video_id IS NULL", (upload_id,))
    conn.execute("UPDATE uploads SET status='transferring', message=NULL, finished_at=NULL WHERE id=?",
                 (upload_id,))
    conn.commit()
    _wake.set()
    maybe_finish(conn, upload_id)


# ---------------------------------------------------------------- 업로드 상태
def maybe_finish(conn, upload_id):
    """전송 중 → (다 받았으면) 판독 중 → (판독도 끝났으면) 완료 · 알림"""
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (upload_id,)).fetchone()
    if not u or u["src_kind"] != "agent" or u["status"] in ("stopped", "done", "error"):
        return u["status"] if u else None
    reg = conn.execute("SELECT COUNT(*) c, SUM(status IN ('pending','received','extracting')) p FROM upload_files"
                       " WHERE upload_id=?", (upload_id,)).fetchone()     # 0928(12:11): 원본을 받아 프레임을 뽑는 중도 받는 중
    if (u["n_expected"] and reg["c"] < u["n_expected"]) or (reg["p"] or 0):
        return u["status"]                          # 아직 받는 중
    if not u["uploaded_at"]:                        # 0927: 다 받음 = 「업로드 완료」
        conn.execute("UPDATE uploads SET uploaded_at=? WHERE id=? AND uploaded_at IS NULL", (now(), upload_id))
        conn.commit()
    jc = counts(conn, upload_id)
    if jc.get("queued") or jc.get("running"):
        if u["status"] != "inferring":        # 조건부 — 그사이 작업자가 완료로 바꿨으면 덮지 않는다
            conn.execute("UPDATE uploads SET status='inferring' WHERE id=? AND status='transferring'", (upload_id,))
            conn.commit()
        return "inferring"
    if jc.get("held"):
        return u["status"]
    nf = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status='failed'",
                      (upload_id,)).fetchone()["c"]
    st = "error" if nf else "done"
    from .uploads import _refresh_counts
    _refresh_counts(conn, upload_id)
    cur = conn.execute("UPDATE uploads SET status=?, n_failed=?, finished_at=? WHERE id=?"
                       " AND status IN ('transferring','inferring')", (st, nf, now(), upload_id))
    if not cur.rowcount:                      # 다른 쪽이 먼저 끝냈음
        conn.commit()
        return st
    conn.execute("UPDATE upload_folders SET status='uploaded' WHERE upload_id=? AND status='transferring'",
                 (upload_id,))
    if u["run_id"]:
        conn.execute("UPDATE runs SET status='done', finished_at=? WHERE id=?", (now(), u["run_id"]))
        from .runner import _notify_done
        _notify_done(conn, upload_id)
    conn.commit()
    try:
        from .timing import log_upload
        log_upload(conn, upload_id)                  # 0927 #4: 처리 시간 한 줄(서버 로그)
    except Exception:
        traceback.print_exc()
    return st


def _ensure_run(conn, upload_id, mode):
    """업로드 하나 = 실행 하나. 처음 판독하는 편이 실행을 만든다"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        u = conn.execute("SELECT run_id, created_by FROM uploads WHERE id=?", (upload_id,)).fetchone()
        if u["run_id"]:
            conn.execute("COMMIT")
            return u["run_id"]
        from .runner import _default_model
        opts = {"frame_mode": "all", "fps_sample": (cfg.pipeline or {}).get("fps_sample", 1),
                "upload_id": upload_id, "source": "archive", "mode": mode}
        total = conn.execute("SELECT COUNT(*) c FROM infer_jobs WHERE upload_id=?", (upload_id,)).fetchone()["c"]
        cur = conn.execute(
            "INSERT INTO runs(model_id,folder_path,status,total,done,started_by,started_at,message)"
            " VALUES(?,?,?,?,0,?,?,?)",
            (_default_model(conn), str(A.root()), "running", total, u["created_by"], now(),
             json.dumps(opts, ensure_ascii=False)))
        rid = cur.lastrowid
        conn.execute("UPDATE uploads SET run_id=? WHERE id=?", (rid, upload_id))
        conn.execute("COMMIT")
        return rid
    except Exception:
        conn.execute("ROLLBACK")
        raise


# ---------------------------------------------------------------- 한 편 판독
# 0928(사용자 09:05 「밤새 AI 판독이 너무 적게 됨」): 서버를 오래 켜 두자 판독이 장당 0.32초 → 4~5초로 점점 느려졌고
# 서버를 다시 켜자 곧바로 0.3초대로 돌아왔다(오래 돈 프로세스 쪽 문제 — GPU 메모리 등). 사람이 없어도 스스로 회복한다:
# 켜진 뒤 처음 SPEED_BASE_N 편의 장당 시간 중앙값 = 기준. 연속 SPEED_SLOW_RUN 편이 기준 × SPEED_RATIO 와 SPEED_MIN_SPF 를
# 둘 다 넘으면 ① 모델을 내려놓고 다시 올림 ② 그래도 느리면 서버를 다시 켬(실행기가 같은 코드로 · 한 시간에 한 번까지).
SPEED_BASE_N = 10
SPEED_SLOW_RUN = 5
SPEED_RATIO = 3.0
SPEED_MIN_SPF = 1.0
SPEED_MEM_EVERY = 50            # 이만큼 판독할 때마다 로그에 속도 · GPU 메모리 한 줄(다음에 원인을 보려고)
RESTART_GAP_SEC = 3600
_IN_SERVER = False              # 서버 프로세스 안의 작업자만 서버를 다시 켤 수 있다(따로 띄운 python -m app.worker 는 아님)


def _gpu_mem() -> str:
    try:
        import torch
        if torch.cuda.is_available():
            return (f"GPU 메모리 할당 {torch.cuda.memory_allocated() / 2**20:.0f}MB · "
                    f"예약 {torch.cuda.memory_reserved() / 2**20:.0f}MB")
    except Exception:
        pass
    return ""


class _Pipe:
    """작업자마다 판독기 하나(모델 · 엔진 연결을 한 번만)"""

    def __init__(self):
        self.pl, self.mode = None, None
        self.base, self.first, self.recent = None, [], deque(maxlen=20)
        self.slow, self.reloaded, self.n, self.reloads, self.action = 0, False, 0, 0, None

    def note(self, n_frames, sec):
        """한 편 판독 시간 → 느려졌으면 action = reload · restart(run_one 이 그 편을 마친 뒤 한다)"""
        if not n_frames or n_frames < 5:
            return
        spf = sec / n_frames
        self.n += 1
        self.recent.append(spf)
        if self.base is None:
            self.first.append(spf)
            if len(self.first) >= SPEED_BASE_N:
                self.base = max(0.01, statistics.median(self.first))
                print(f"[worker] 판독 속도 기준 장당 {self.base:.2f}초(켜진 뒤 {len(self.first)}편)", flush=True)
        elif spf > max(self.base * SPEED_RATIO, SPEED_MIN_SPF):
            self.slow += 1
        else:
            self.slow = 0
            self.reloaded = False
        if self.n % SPEED_MEM_EVERY == 0 and self.mode != "모의":
            print(f"[worker] {self.n}편 판독 · 최근 {len(self.recent)}편 장당 {statistics.median(self.recent):.2f}초"
                  f"{' · 기준 %.2f초' % self.base if self.base else ''} · {_gpu_mem()}", flush=True)
        if self.base is not None and self.slow >= SPEED_SLOW_RUN:
            self.action = "restart" if self.reloaded else "reload"
            self.slow = 0

    def release(self):
        """모델을 내려놓는다(다음 편에서 get 이 새로 올림)"""
        pl, self.pl = self.pl, None
        del pl
        import gc
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def get(self, conn):
        from . import pipeline as P
        if self.pl is None:
            from .runner import _default_model
            mid = _default_model(conn)
            row = conn.execute("SELECT path FROM models WHERE id=?", (mid,)).fetchone() if mid else None
            pl, deps = P.make_pipeline(row["path"] if row else "", dict(cfg.pipeline),
                                       prefer_real=not cfg.mock_pipeline, inference=cfg.inference)
            if isinstance(pl, P.RealPipeline):
                dev = pl.load(cfg.dino_model_dir, cfg.sam_checkpoint)    # 엔진이 아직이면 ServerUnavailable
                self.mode = f"{'서버' if pl.name == '서버' else ('원격' if pl.name == '원격' else '실제')}({dev})"
            else:
                self.mode = "모의"
            self.pl = pl
        return self.pl


def _raw_json(fd):
    if not fd:
        return None
    return [[{"bx": [int(v) for v in bx], "sc": round(float(sc), 4),
              "votes": [[int(k), int(n)] for k, n in vt.items()]} for (bx, sc, vt) in row] for row in fd]


def process(conn, job, pipe: _Pipe):
    from .runner import _save_video, _preset, _after_video
    f = conn.execute(
        "SELECT uf.*, f.offset_sec folder_off, f.camera_id, s.folder_name cam_name, u.src_root, u.src_kind,"
        " u.src_label, u.src_pc FROM upload_files uf JOIN upload_folders f ON f.id=uf.folder_id"
        " JOIN uploads u ON u.id=uf.upload_id LEFT JOIN site_master s ON s.id=f.camera_id"
        " WHERE uf.id=?", (job["file_id"],)).fetchone()
    if not f or not f["archive_rel"]:
        raise RuntimeError("받은 파일이 없습니다")
    if f["video_id"]:
        return f["video_id"]                         # 이미 판독함(다시 켜진 뒤 중복 등)
    pl = pipe.get(conn)
    run_id = _ensure_run(conn, job["upload_id"], pipe.mode)
    rel = f["archive_rel"]
    frames, wh = A.load_frames(rel)
    if not frames:
        raise A.ArchiveError("보관소에 프레임이 없습니다")
    frames_dir = cfg.frames_dir / f"run{run_id}"       # C3: 그림 파일은 만들지 않는다(보관소 프레임 + 화면이 박스)
    opts = {**cfg.pipeline, "frame_mode": "all", "upload_id": job["upload_id"], "frame_base": f"u{f['id']}",
            "_frames": (frames, wh), "_archive": True}
    pl.last_raw = None
    t0 = time.time()
    # 영상 자리(화면의 폴더 이름 · 포유류 우선권 판단용) — S3 저장소와 같은 모양 <카메라>/<촬영일>/<파일>.
    # 실제 파일은 없다(원본은 올린 PC 에만). 프레임 · 결과는 archive_rel 이 가리키는 보관소에
    pre = _preset(f)
    day = (pre.get("shot_at") or "")[:10].replace("-", "") or "nodate"
    vpath = A.root() / A._safe(f["cam_name"] or "미지정") / day / f["filename"]
    r = pl.process(vpath, frames_dir, opts)
    r["filename"] = f["stored_name"] or f["filename"]
    vid = _save_video(conn, run_id, r, f"run{run_id}", preset=pre)
    ver = getattr(pl, "version", None) or ("mock" if pl.name == "모의" else "local")
    # S5e: 판독에 쓴 AI 버전(16 AI 성장 기록) — 모의 · 로컬처럼 버전이 없으면 비워 둔다(= v1.0)
    conn.execute("UPDATE videos SET archive_rel=?, ai_version=? WHERE id=?",
                 (rel, getattr(pl, "version", None), vid))
    conn.execute("UPDATE upload_files SET status='done', video_id=? WHERE id=?", (vid, f["id"]))
    conn.execute("UPDATE uploads SET n_done=n_done+1 WHERE id=?", (job["upload_id"],))
    conn.execute("UPDATE runs SET done=done+1, total=MAX(total, done+1) WHERE id=?", (run_id,))
    conn.execute("UPDATE infer_jobs SET status='done', finished_at=?, error=NULL WHERE id=?", (now(), job["id"]))
    conn.commit()
    from .timing import log_video
    sec = time.time() - t0
    log_video(job["upload_id"], f["id"], vid, len(frames), sec)
    pipe.note(len(frames), sec)                       # 0928(09:05): 느려지면 스스로 회복
    try:
        A.write_json(rel, A.ai_name(ver), {
            "version": ver, "engine": pl.name, "mode": pipe.mode, "created_at": now(), "video_id": vid,
            "classes": list(getattr(pl, "classes", []) or []), "W": wh[0], "H": wh[1], "n_frames": len(frames),
            "pipeline": {k: cfg.pipeline.get(k) for k in ("sam_conf", "sam_imgsz", "det_pad", "knn_k", "fps_sample")},
            "raw": _raw_json(getattr(pl, "last_raw", None)),
            "result": {k: r.get(k) for k in ("dominant", "confidence", "counts_raw", "n_frames", "peak_frame",
                                             "frame_counts", "anomalies")}
                      | {"frames": [{"idx": x["idx"], "boxes": x["boxes"]} for x in r["frames"]]}})
    except Exception:
        traceback.print_exc()                         # 결과는 DB 에 있다 — JSON 사본 실패로 판독을 멈추지 않는다
    _after_video(conn, vid)
    return vid


def _fail(conn, job, err):
    att = (job["attempts"] or 0) + 1
    if att >= MAX_ATTEMPTS:
        conn.execute("UPDATE infer_jobs SET status='failed', attempts=?, error=?, finished_at=? WHERE id=?",
                     (att, err[:300], now(), job["id"]))
        conn.execute("UPDATE upload_files SET status='failed', error=? WHERE id=?", (err[:200], job["file_id"]))
    else:
        conn.execute("UPDATE infer_jobs SET status='queued', attempts=?, error=?, worker=NULL WHERE id=?",
                     (att, err[:300], job["id"]))
    conn.commit()


def run_one(conn, name, pipe) -> bool:
    job = claim(conn, name)
    if not job:
        return False
    _state[name] = {"job": job["id"], "file": job["file_id"], "since": now()}
    try:
        process(conn, job, pipe)
    except Exception as e:
        conn.rollback()
        if type(e).__name__ == "ServerUnavailable":     # 엔진 준비 중 · 연결 안 됨 — 실패로 세지 않고 잠시 뒤
            conn.execute("UPDATE infer_jobs SET status='queued', worker=NULL WHERE id=?", (job["id"],))
            conn.commit()
            pipe.pl = None
            _state[name] = {"waiting": str(e)[:200], "since": now()}
            _stop.wait(10)
            return True
        traceback.print_exc()
        _fail(conn, job, f"{type(e).__name__}: {e}")
    finally:
        if "waiting" not in _state.get(name, {}):
            _state.pop(name, None)
    maybe_finish(conn, job["upload_id"])
    _heal(pipe)
    return True


def _restart_mark() -> Path:
    from .config import cfg as _c
    return Path(_c.db_path).parent / "worker_restart.txt"


def _exit_for_restart():                     # 시험에서 바꿔 끼운다
    os._exit(3)


def _heal(pipe):
    """0928(09:05): 판독이 기준보다 크게 느려졌을 때 — ① 모델 다시 올림 ② 그래도 느리면 서버 다시 켬(서버 모드 · 한 시간에 한 번)"""
    act, pipe.action = pipe.action, None
    if not act:
        return
    recent = statistics.median(list(pipe.recent)[-SPEED_SLOW_RUN:]) if pipe.recent else 0   # 느려진 마지막 몇 편
    if act == "reload":
        print(f"[worker] 판독이 느려짐(최근 장당 {recent:.2f}초 · 기준 {pipe.base:.2f}초) → 모델을 다시 올림 · {_gpu_mem()}", flush=True)
        pipe.release()
        pipe.reloaded = True
        pipe.reloads += 1
        return
    mark = _restart_mark()
    try:
        last = float(mark.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        last = 0
    if not _IN_SERVER or cfg.mode != "server" or time.time() - last < RESTART_GAP_SEC:
        print(f"[worker] 모델을 다시 올려도 느림(최근 장당 {recent:.2f}초) — "
              + ("한 시간 안에 이미 다시 켰으므로 이번에는 그대로" if _IN_SERVER and cfg.mode == "server" else "서버 안의 작업자가 아니어서 그대로"), flush=True)
        pipe.reloaded = False
        return
    try:
        mark.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass
    print(f"[worker] 모델을 다시 올려도 느림(최근 장당 {recent:.2f}초 · 기준 {pipe.base:.2f}초) → 서버를 다시 켬 · {_gpu_mem()}", flush=True)
    _exit_for_restart()


def sweep(conn):
    """한가할 때 — 받기 · 판독이 다 끝났는데 상태가 남은 업로드를 마무리(동시에 끝난 경우 대비)"""
    for r in conn.execute("SELECT id FROM uploads WHERE src_kind='agent' AND status IN ('transferring','inferring')"
                          ).fetchall():
        maybe_finish(conn, r["id"])


def _loop(name):
    conn = connect()
    pipe = _Pipe()
    _PIPES.append(pipe)
    while not _stop.is_set():
        try:
            if not run_one(conn, name, pipe):
                sweep(conn)
                _wake.wait(2); _wake.clear()
        except Exception:
            traceback.print_exc()
            _stop.wait(5)


def recover(conn):
    """다시 켜졌을 때 — 판독 중이던 편(작업자가 죽음)은 줄에 되돌린다"""
    conn.execute("UPDATE infer_jobs SET status='queued', worker=NULL WHERE status='running'")
    conn.commit()


def start(n=None):
    global _IN_SERVER
    n = cfg.worker_threads if n is None else n
    if _threads or n <= 0:
        return
    _IN_SERVER = True
    recover(connect())
    host = socket.gethostname()
    for i in range(n):
        t = threading.Thread(target=_loop, args=(f"{host}-{i + 1}",), daemon=True, name=f"infer-worker-{i + 1}")
        t.start()
        _threads.append(t)
    print(f"[worker] 판독 작업자 {n}개 시작", flush=True)


_PIPES = []


def status() -> dict:
    sp = [{"base_spf": p.base, "recent_spf": round(statistics.median(p.recent), 3) if p.recent else None,
           "n": p.n, "reloads": p.reloads} for p in _PIPES]
    return {"threads": len(_threads), "workers": dict(_state), "speed": sp}


if __name__ == "__main__":          # 따로 뜨는 판독 작업자(같은 DB · 보관소를 보는 곳에서)
    from .db import init_db
    init_db(seed=False)
    host = socket.gethostname()
    c = connect()
    p = _Pipe()
    print(f"[worker] {host} 시작", flush=True)
    while True:
        if not run_one(c, f"{host}-cli", p):
            time.sleep(2)
