"""0928(사용자 12:11 「GPU 서버에 영상 원본까지 저장 · 전송 및 추론까지 가장 짧게」): 서버가 받은 원본에서 프레임을 뽑는다.

전에는 올리기 도구(조사 PC)가 원본에서 1초 1장을 뽑아 JPEG(q95)로 보냈다. 이제 올리기 도구는 원본만 보내고
(원본을 서버에 두려면 어차피 보내야 하므로 프레임을 따로 보내지 않는 것이 전송량이 가장 적다), 서버가 같은 뽑기
(pipeline.read_frames · 1초 1장 · JPEG q95)로 보관소에 둔 뒤 판독 줄에 넣는다.
뽑기는 판독 작업자와 따로 도는 스레드라 — 다음 편을 받는 동안 앞 편을 뽑고, 그동안 GPU 는 그 앞 편을 판독한다.

upload_files.status: pending(받는 중) → received(원본 다 받음 · 뽑기 차례) → extracting → copied(판독 줄) → done
서버가 다시 켜지면 뽑던 편(extracting)은 received 로 돌아가 다시 뽑는다.
"""
import threading, time, traceback

from .config import cfg
from .db import connect, now
from . import archive as A

THREADS = 2                     # 뽑기 스레드 수(영상 풀기는 CPU — 판독(GPU)과 겹쳐 돈다)
JPEG_Q = 95                     # 올리기 도구가 보내던 것과 같게(재판독해도 같은 결과)
MAX_FRAMES = 3600               # 받기 API 와 같은 한도(1초 1장이면 한 시간)
_wake = threading.Event()
_stop = threading.Event()
_threads = []
_state = {}


def wake():
    _wake.set()


def claim(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        r = conn.execute("SELECT id FROM upload_files WHERE status='received' ORDER BY id LIMIT 1").fetchone()
        if r:
            conn.execute("UPDATE upload_files SET status='extracting' WHERE id=?", (r["id"],))
        conn.execute("COMMIT")
        return r["id"] if r else None
    except Exception:
        conn.execute("ROLLBACK")
        raise


def frames_jpeg(path):
    """원본 → [(번호, JPEG)] · (W, H) — 올리기 도구의 frames_of 와 같은 뽑기"""
    import cv2
    from .pipeline import read_frames
    fr, wh = read_frames(str(path), (cfg.pipeline or {}).get("fps_sample", 1), None)
    out = []
    for i, f in enumerate(fr):
        ok, buf = cv2.imencode(".jpg", f, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_Q])
        if not ok:
            raise ValueError("프레임 JPEG 변환 실패")
        out.append((i, buf.tobytes()))
    return out, wh


def process(conn, fid):
    from .api_ingest import _complete
    from . import worker as WK
    f = conn.execute("SELECT * FROM upload_files WHERE id=?", (fid,)).fetchone()
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (f["upload_id"],)).fetchone()
    t0 = time.time()
    try:
        p = A.orig_path(f["archive_rel"], f["orig_name"])
        if not p:
            raise ValueError("받은 원본이 보관소에 없습니다")
        items, wh = frames_jpeg(p)
        if not items or not wh:
            raise ValueError("프레임을 읽을 수 없습니다")
        if len(items) > MAX_FRAMES:
            raise ValueError(f"영상이 너무 깁니다(프레임 {len(items)}장 — {MAX_FRAMES}장까지)")
        A.put_frames(f["archive_rel"], items)
    except Exception as e:
        traceback.print_exc()
        conn.execute("UPDATE upload_files SET status='failed', error=? WHERE id=?", (f"프레임을 읽을 수 없습니다: {e}"[:200], fid))
        from .uploads import _refresh_counts
        _refresh_counts(conn, f["upload_id"])
        conn.commit()
        WK.maybe_finish(conn, f["upload_id"])
        return False
    conn.execute("UPDATE upload_files SET n_frames=?, frame_w=?, frame_h=? WHERE id=?", (len(items), wh[0], wh[1], fid))
    conn.commit()
    f = conn.execute("SELECT * FROM upload_files WHERE id=?", (fid,)).fetchone()
    by = conn.execute("SELECT display_name, username FROM users WHERE id=?", (u["created_by"],)).fetchone()
    _complete(conn, f, u, (by["display_name"] or by["username"]) if by else None)
    _state["last"] = {"file": fid, "frames": len(items), "sec": round(time.time() - t0, 2), "at": now()}
    return True


def _loop(name):
    conn = connect()
    while not _stop.is_set():
        try:
            fid = claim(conn)
            if fid is None:
                _wake.wait(2); _wake.clear()
                continue
            _state[name] = fid
            process(conn, fid)
        except Exception:
            traceback.print_exc()
            _stop.wait(5)
        finally:
            _state.pop(name, None)


def recover(conn):
    conn.execute("UPDATE upload_files SET status='received' WHERE status='extracting'")
    conn.commit()


def start(n=THREADS):
    if _threads or n <= 0:
        return
    recover(connect())
    for i in range(n):
        t = threading.Thread(target=_loop, args=(f"extract-{i + 1}",), daemon=True, name=f"extract-{i + 1}")
        t.start()
        _threads.append(t)
    print(f"[extract] 원본에서 프레임 뽑기 {n}개 시작", flush=True)


def status() -> dict:
    return {"threads": len(_threads), **{k: v for k, v in _state.items()}}
