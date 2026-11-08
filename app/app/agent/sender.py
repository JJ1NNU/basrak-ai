"""C2: 업로드 한 묶음을 서버로 보낸다 — 이 PC 저장소(work/media)에 정리된 원본에서 1초 1장 프레임을 뽑아
JPEG(q95)로 수신 API 에 보내고, 서버 판독 진행을 이 PC 업로드에 따라 적는다(작업 화면 진행 칸이 그대로 보임).

순서: 서버 업로드 만들기(폴더 · 카메라 이름 · 설치 기간 · 점검 요약) → 파일마다 등록 → 모자란 프레임만 →
다 보냄 → 서버 진행 따라가기(파일별 done · failed · dup 을 이 PC 에도) → 서버가 끝나면 이 PC 도 완료.
서버가 꺼지면(연결 안 됨 · 5xx · 공간 부족) 「중지」 + 안내 → [이어서 판독] 하면 받은 프레임은 건너뛰고 이어서.
원본은 이 PC 에만 남는다(결정 21). 서버 로그인이 끊기면 다시 로그인한 뒤 [이어서 판독].
0928(사용자 12:11 「GPU 서버에 영상 원본까지 저장」): 서버가 원본을 받으면(응답 orig) 프레임 대신 원본을 조각으로 보낸다
(send_orig — 끊기면 받은 곳부터). 프레임은 서버가 같은 방법으로 뽑는다(app/extract.py). 옛 서버에는 전처럼 프레임.
0928(사용자 13:50 「진행 중 · 대기 중으로 뜨는데 움직이지 않음」): 보내기 감시(_watchdog, 1분마다) — ① 보내기 스레드가
STALL_SEC 동안 아무 진척이 없으면(파일 읽기 · 네트워크에서 막힘) 로그에 그 자리(스택)를 남기고 새 스레드로 이어서(같은 편에서
두 번 막히면 「멈춤」 + 안내) ② 스레드 없이 「판독 중」으로 남은 업로드(보내다 죽음)는 이어서 ③ 아무것도 안 올리는데
「업로드 대기」가 있으면 다음 차례를 시작. 옛 스레드가 나중에 풀려도 _Retired 로 조용히 끝난다(상태를 건드리지 않음).
"""
import itertools, logging, sys, threading, time, traceback
from pathlib import Path

from ..config import cfg
from ..db import connect, now
from ..inference.remote import ServerUnavailable
from . import link
from .client import ServerAuth, ServerRejected

_lock = threading.Lock()
_jobs = {}                      # 업로드 번호 → {"stop", "gen"(스레드 차례), "beat"(마지막 진척), "what", "file", "thread"}
_GEN = itertools.count(1)
_tls = threading.local()        # 이 스레드의 (업로드 번호, 차례)
log = logging.getLogger("camtrap")
STALL_SEC = 20 * 60             # 이만큼 진척이 없으면 막힌 것으로 본다(원본 8MB 조각 · 서버 판독 따라가기는 몇 초마다 진척)
WATCH_SEC = 60


class _Retired(Exception):
    """감시가 새 스레드로 바꾼 옛 스레드 — 조용히 끝낸다"""
_LIVE = {}                      # 0928(사용자 13:16 「진행 현황이 어긋남」): 업로드 번호 → 지금 보내는 편에서 서버가 받은 바이트


def live_bytes(uid) -> int:
    return int(_LIVE.get(uid) or 0)


def running(uid) -> bool:
    with _lock:
        return uid in _jobs


def active_ids() -> list:
    """0927b: 보내기 · 서버 따라가기 스레드가 도는 업로드(uploads.uploading 이 「다 보냈는지」로 대기열 차례를 본다)"""
    with _lock:
        return list(_jobs)


def _kick():
    try:
        from ..uploads import kick_next
        kick_next()
    except Exception:
        traceback.print_exc()


def spawn(uid):
    _watch_start()
    with _lock:
        if uid in _jobs:
            return False
        g = next(_GEN)
        t = threading.Thread(target=_run, args=(uid, g), daemon=True, name=f"agent-send-{uid}-{g}")
        _jobs[uid] = {"stop": False, "gen": g, "beat": time.time(), "what": "시작", "file": None, "thread": t}
    t.start()
    return True


def _mine(uid):
    """이 스레드가 지금 그 업로드를 맡은 스레드인가(감시가 바꿨으면 _Retired). 스레드 밖(시험 · 화면 요청)은 늘 그렇다고 봄"""
    g = getattr(_tls, "gen", None)
    j = _jobs.get(uid)
    if g is not None and getattr(_tls, "uid", None) == uid and (not j or j["gen"] != g):
        raise _Retired()
    return j


def _beat(uid, what=None, file=None):
    with _lock:
        j = _mine(uid)
        if j:
            j["beat"] = time.time()
            if what:
                j["what"] = what
            if file is not None:
                j["file"] = file


def stop(uid) -> bool:
    with _lock:
        if uid in _jobs:
            _jobs[uid]["stop"] = True
            return True
    return False


def _stopping(uid):
    with _lock:
        j = _mine(uid)
        if j:
            j["beat"] = time.time()
        return bool((j or {}).get("stop"))


def resume_all():
    """올리기 도구가 다시 켜졌을 때 — 보내던 · 서버 판독을 기다리던 업로드를 이어서"""
    conn = connect()
    for r in conn.execute("SELECT id FROM uploads WHERE status IN ('queued','inferring')"
                          " AND (server_upload_id IS NOT NULL OR status='queued')").fetchall():
        spawn(r["id"])


# ---------------------------------------------------------------- 프레임
def frames_of(path, quality=95):
    """원본 → [(번호, JPEG)] · (W, H). 서버 판독 · 원격 판독과 같은 뽑기(read_frames, 1초 1장)"""
    import cv2
    from ..pipeline import read_frames
    fr, wh = read_frames(str(path), (cfg.pipeline or {}).get("fps_sample", 1), None)
    out = []
    for i, f in enumerate(fr):
        ok, buf = cv2.imencode(".jpg", f, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
        if not ok:
            raise ValueError("프레임 JPEG 변환 실패")
        out.append((i, buf.tobytes()))
    return out, wh


# ---------------------------------------------------------------- 서버 업로드
def _create(conn, c, u) -> int:
    from ..uploads import _window
    import json
    folders = conn.execute(
        "SELECT f.*, s.folder_name cam FROM upload_folders f LEFT JOIN site_master s ON s.id=f.camera_id"
        " WHERE f.upload_id=? AND f.status IN ('transferring','uploaded') ORDER BY f.id", (u["id"],)).fetchall()
    n = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status IN ('copied','done')"
                     " AND stored_name IS NOT NULL", (u["id"],)).fetchone()["c"]
    body = {"label": u["src_label"] or Path(u["src_root"] or "").name or f"업로드 {u['id']}",
            "pc": cfg.agent["pc_name"], "n_files": n, "folders": [], "started_at": u["started_at"]}
    for f in folders:
        cj = json.loads(f["check_json"] or "{}")
        dep = cj.get("deploy") or {}
        body["folders"].append({
            "key": str(f["id"]), "folder_name": f["folder_name"], "camera": f["cam"],
            "installed_at": (dep.get("installed") or "")[:10] or None,
            "retrieved_at": (dep.get("retrieved") or "")[:10] or None,
            "deploy_edited": bool(dep.get("edited")), "offset_sec": f["offset_sec"] or 0,
            "check": {"level": cj.get("level"),
                      "issues": [{k: i.get(k) for k in ("code", "level", "n", "msg")} for i in cj.get("issues") or []]}})
    r = c.post("/api/ingest/uploads", body)
    for sf in r["folders"]:
        conn.execute("UPDATE upload_folders SET server_folder_id=? WHERE id=?", (sf["id"], int(sf["key"])))
    conn.execute("UPDATE uploads SET server_upload_id=? WHERE id=?", (r["upload_id"], u["id"]))
    conn.commit()
    return r["upload_id"]


def _body(f, sid, sfid, wh, n):
    from ..uploads import _eff, _iso
    d, src = _eff(dict(f), f["folder_off"])
    return {"upload_id": sid, "folder_id": sfid, "file_hash": f["file_hash"], "filename": f["stored_name"] or f["filename"],
            "rel_path": f["rel_path"], "size": f["size"], "mtime": f["mtime"], "media_kind": f["media_kind"] or "video",
            "shot_at": _iso(d), "shot_at0": f["shot_at0"], "shot_raw": f["shot_raw"], "shot_src": src,
            "duration_sec": f["duration_sec"], "W": wh[0] if wh else 1, "H": wh[1] if wh else 1, "n_frames": n,
            "sat_pre": f["sat_pre"], "fp": f["fp"] if "fp" in f.keys() else None}


ORIG_CHUNK = 8 << 20            # 원본 한 조각(서버 PUT 한 번)


def send_orig(conn, c, uid, sid, f):
    """0928(12:11): 한 편 — 등록(orig) → 원본 조각(서버가 받은 곳부터) → done(서버가 크기 · 해시 확인).
    이 편을 업데이트 전에 프레임으로 보내기 시작했으면(서버 mode=frames) 프레임으로 마저 보낸다"""
    p = Path(f["dest_path"] or "")
    try:
        size, err = p.stat().st_size, None
        if not size:                             # 빈 파일(복사가 끊긴 파일 등) — 서버에 실패로만 등록(업로드 전체를 멈추지 않게)
            err = "빈 파일(0바이트)이라 읽을 수 없습니다"
    except OSError as e:
        size, err = f["size"] or 0, f"원본을 읽을 수 없습니다: {e}"[:200]
    body = _body(f, sid, f["server_folder_id"], None, 0)
    body.update(orig=True, size=size, W=1, H=1, n_frames=0)
    if err:
        body.update(error=err)
    r = c.post("/api/ingest/videos", body)
    conn.execute("UPDATE upload_files SET server_file_id=? WHERE id=?", (r["id"], f["id"]))
    conn.commit()
    if err or r["state"] in ("dup", "done") or r.get("status") == "failed":
        st = {"dup": "dup"}.get(r["state"], "failed" if err else f["status"])
        conn.execute("UPDATE upload_files SET sent_at=?, status=?, error=? WHERE id=?", (now(), st, err, f["id"]))
        conn.commit()
        if not err:
            _drop_copy(conn, f)
        return r["state"]
    if r.get("mode") != "orig":
        return send_file(conn, c, uid, sid, f, reg=r)
    for attempt in range(2):
        off = int(r.get("have_bytes") or 0) if attempt == 0 else 0
        with open(p, "rb") as fh:
            while off < size:
                if _stopping(uid):
                    return "stopped"
                fh.seek(off)
                data = fh.read(min(ORIG_CHUNK, size - off))
                if not data:
                    raise OSError("원본을 끝까지 읽지 못했습니다")
                try:
                    res = c.put_orig(r["id"], off, data)
                    off = int(res["have_bytes"])
                    _LIVE[uid] = off
                except ServerRejected as e:
                    d = e.detail if isinstance(e.detail, dict) else {}
                    if e.code == 409 and d.get("code") == "offset":      # 끊겼던 조각 — 서버가 받은 곳부터
                        off = int(d.get("have") or 0)
                        continue
                    raise
                _alive(uid)
        try:
            c.post(f"/api/ingest/videos/{r['id']}/done")
            break
        except ServerRejected as e:
            d = e.detail if isinstance(e.detail, dict) else {}
            if attempt or e.code != 409 or d.get("code") not in ("hash", "size"):
                raise
    _LIVE.pop(uid, None)
    _beat(uid)                                   # 감시가 바꾼 옛 스레드면 여기서 끝(새 스레드가 읽는 사본을 지우지 않게)
    conn.execute("UPDATE upload_files SET sent_at=? WHERE id=?", (now(), f["id"]))
    conn.commit()
    _drop_copy(conn, f)
    return "sent"


def send_file(conn, c, uid, sid, f, reg=None):
    """한 편 — 등록 → 모자란 프레임만 → done. 원본을 못 읽으면 서버에 실패로 등록(서버가 완료를 셀 수 있게).
    reg = 이미 등록한 응답(send_orig 가 넘김 — 업데이트 전에 프레임으로 보내기 시작한 편)"""
    a = cfg.agent
    try:
        frames, wh = frames_of(f["dest_path"], a["jpeg_quality"])
        err = None if frames else "프레임을 읽을 수 없습니다"
    except Exception as e:
        frames, wh, err = [], None, f"프레임을 읽을 수 없습니다: {e}"[:200]
    _beat(uid)                                   # 프레임 뽑기에서 오래 막혔다 풀린 옛 스레드면 여기서 끝
    body = _body(f, sid, f["server_folder_id"], wh, len(frames))
    if err:
        body.update(error=err, n_frames=0)
    r = reg or c.post("/api/ingest/videos", body)
    conn.execute("UPDATE upload_files SET server_file_id=? WHERE id=?", (r["id"], f["id"]))
    conn.commit()
    if err or r["state"] in ("dup", "done") or r.get("status") == "failed":
        st = {"dup": "dup"}.get(r["state"], "failed" if err else f["status"])
        conn.execute("UPDATE upload_files SET sent_at=?, status=?, error=? WHERE id=?",
                     (now(), st, err, f["id"]))
        conn.commit()
        if not err:
            _drop_copy(conn, f)                   # 서버에 이미 있음(중복 · 받음) — 사본은 필요 없다
        return r["state"]
    have = set(r.get("have") or [])
    todo = [x for x in frames if x[0] not in have]
    k = max(1, int(a["chunk_frames"]))
    for i in range(0, len(todo), k):
        _beat(uid)
        c.put_frames(r["id"], todo[i:i + k])
    c.post(f"/api/ingest/videos/{r['id']}/done")
    _beat(uid)
    conn.execute("UPDATE upload_files SET sent_at=? WHERE id=?", (now(), f["id"]))
    conn.commit()
    _drop_copy(conn, f)
    return "sent"


def _drop_copy(conn, f):
    """0928(사용자 03:47): 서버로 보낸 파일의 이 PC 사본(앱 저장소 안 — 끌어다 놓아 받은 파일)은 바로 지운다. 원래 폴더의 파일은 그대로"""
    try:
        _cleanup_one(conn, f["id"])
    except Exception:
        traceback.print_exc()


def _cleanup_one(conn, fid):
    from pathlib import Path as _P
    from ..uploads import copy_roots
    r = conn.execute("SELECT dest_path FROM upload_files WHERE id=? AND (sent_at IS NOT NULL OR status='dup')", (fid,)).fetchone()
    if not r or not r["dest_path"]:
        return
    roots = copy_roots()
    p = _P(r["dest_path"]).resolve()
    if any(root in p.parents for root in roots):
        try:
            p.unlink()
        except OSError:
            pass
        conn.execute("UPDATE upload_files SET dest_path=NULL WHERE id=?", (fid,))
        conn.commit()


def _mirror(conn, uid, s) -> str:
    """서버 진행 → 이 PC. 반환 = 서버 업로드 상태"""
    m = {"done": "done", "failed": "failed", "dup": "dup"}
    for it in s.get("items") or []:
        st = m.get(it["status"])
        if st:
            conn.execute("UPDATE upload_files SET status=?, error=CASE WHEN ?='failed' THEN"
                         " COALESCE(error,'서버 판독 실패') ELSE error END WHERE upload_id=? AND server_file_id=?"
                         " AND status!=?", (st, st, uid, it["id"], st))
    nd = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status='done'", (uid,)).fetchone()["c"]
    nf = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status='failed'", (uid,)).fetchone()["c"]
    conn.execute("UPDATE uploads SET n_done=?, n_failed=? WHERE id=?", (nd, nf, uid))
    spv = (s.get("progress") or {}).get("ai_spv")          # 0927: 서버의 편당 판독 초 → 「AI 판독 예상」
    if spv:
        conn.execute("UPDATE uploads SET ai_spv=? WHERE id=?", (float(spv), uid))
    conn.commit()
    return s.get("status")


def _finish(conn, uid, st, msg=None):
    with _lock:
        _mine(uid)                               # 감시가 바꾼 옛 스레드면 _Retired(상태를 쓰지 않음)
    conn.execute("UPDATE uploads SET status=?, message=?, finished_at=? WHERE id=?",
                 (st, msg, now() if st in ("done", "error") else None, uid))
    if st in ("done", "error"):
        conn.execute("UPDATE upload_folders SET status='uploaded' WHERE upload_id=? AND status='transferring'", (uid,))
    conn.commit()
    if st in ("done", "error"):                    # 0928(03:47): 보낸 파일의 이 PC 사본(남은 것) 정리
        try:
            from ..uploads import cleanup_copies
            cleanup_copies(conn, uid)
        except Exception:
            traceback.print_exc()


# 0928(사용자 #18 · 100GB 업로드): 몇 시간씩 보내는 동안 인터넷 · 서버가 잠깐 끊겨도 멈추지 않는다.
# 전에는 요청 한 번이 세 번(2 · 5 · 15초) 실패하면 「중지」 — 사람이 [이어서 판독]을 눌러야 했다.
# 이제 끊기면 30초 → 1분 → 2분 → 5분 간격으로 스스로 다시 연결해 이어서 보낸다(받은 프레임은 건너뜀).
# 12시간 넘게 끊겨 있으면 그때 「중지」. 서버 로그인이 끊기면(세션 12시간) 프로그램에 다시 로그인하는 대로 이어서.
# 서버 보관소가 꽉 차면(507) 기다려도 소용없으므로 곧바로 「중지」.
RECONNECT_WAITS = (30, 60, 120, 300)
MIRROR_SEC = 10
RECONNECT_MAX_SEC = 12 * 3600
_ALIVE = {}                     # 업로드 번호 → 서버와 마지막으로 주고받은 때(다시 연결하는 중 · 되살아났는지)


def _alive(uid):
    _ALIVE[uid] = time.time()
    _beat(uid)


def _note(conn, uid, msg):
    conn.execute("UPDATE uploads SET message=? WHERE id=?", (msg[:300], uid))
    conn.commit()


def _pause(uid, sec) -> bool:
    """sec 초 기다림(1초마다 [중지]를 봄 — 기다리는 것도 진척으로 봄) — 중지되면 False"""
    end = time.time() + sec
    while time.time() < end:
        if _stopping(uid):
            return False
        time.sleep(1)
    return True


def _run(uid, gen=None):
    _tls.uid, _tls.gen = uid, gen
    conn = connect()
    retired = False
    log.info("업로드 %s 보내기 시작(스레드 %s)", uid, gen)
    try:
        _run_body(conn, uid)
    except _Retired:                             # 감시가 새 스레드로 바꾼 뒤 풀림 — 상태를 건드리지 않고 끝
        retired = True
        log.info("업로드 %s 옛 보내기 스레드(%s)가 풀려 조용히 끝냄", uid, gen)
    finally:
        with _lock:
            if gen is None or _jobs.get(uid, {}).get("gen") == gen:
                _jobs.pop(uid, None)
            else:
                retired = True
        if not retired:
            log.info("업로드 %s 보내기 끝(스레드 %s)", uid, gen)
            _kick()                                  # 멈춤 · 오류로 끝나도 대기열은 이어서


def _run_body(conn, uid):
    lost = None                 # 연결이 끊긴 때(다시 연결하는 중)
    tries = 0
    try:
        while True:
            try:
                return _once(conn, uid)
            except (ServerAuth, ServerUnavailable) as e:
                if isinstance(e, ServerUnavailable) and "공간" in str(e):
                    _finish(conn, uid, "stopped", f"서버 보관소 공간이 모자랍니다 — 관리자가 공간을 비운 뒤 [이어서 판독]을 누르세요 ({e})"[:300])
                    return
                if lost and _ALIVE.get(uid, 0) > lost:       # 한동안 잘 보내다가 다시 끊김 — 처음부터 센다
                    lost, tries = None, 0
                lost = lost or time.time()
                if time.time() - lost > RECONNECT_MAX_SEC:
                    raise
                if isinstance(e, ServerAuth):
                    if not _pause_retry(conn, uid, "서버 로그인이 끊겼습니다 — 프로그램에 다시 로그인하면 이어서 보냅니다", 30):
                        _finish(conn, uid, "stopped", str(e)[:300])
                        return
                    continue
                ws = tuple(cfg.agent.get("reconnect_waits") or RECONNECT_WAITS)   # 시험은 짧게(config agent.reconnect_waits)
                w = ws[min(tries, len(ws) - 1)]
                tries += 1
                if not _pause_retry(conn, uid, f"서버 연결이 끊겨 다시 연결하는 중입니다({tries}번째 · {w}초 뒤) — 연결되면 이어서 보냅니다", w):
                    _finish(conn, uid, "stopped")
                    return
    except _Retired:
        raise
    except ServerUnavailable as e:
        log.warning("업로드 %s 서버 연결 안 됨 — 멈춤: %s", uid, e)
        _finish(conn, uid, "stopped", f"서버에 연결할 수 없습니다 — 서버가 켜진 뒤 [이어서 판독]을 누르세요 ({e})"[:300])
    except ServerAuth as e:
        _finish(conn, uid, "stopped", str(e)[:300])
    except ServerRejected as e:
        log.exception("업로드 %s 서버가 거절", uid)
        _finish(conn, uid, "error", str(e)[:300])
    except Exception as e:
        log.exception("업로드 %s 보내기 오류", uid)
        _finish(conn, uid, "error", f"{type(e).__name__}: {e}"[:300])


# ---------------------------------------------------------------- 보내기 감시(0928 13:50)
_watch = {"on": False}
_stalls = {}                    # 업로드 번호 → (막힌 편, 횟수)


def _watch_start():
    with _lock:
        if _watch["on"]:
            return
        _watch["on"] = True
    threading.Thread(target=_watchdog, daemon=True, name="agent-send-watch").start()


def _watchdog():
    while True:
        time.sleep(WATCH_SEC)
        try:
            check()
        except Exception:
            log.exception("보내기 감시 오류")


def _stack(t):
    try:
        fr = sys._current_frames().get(t.ident) if t else None
        return "".join(traceback.format_stack(fr)[-8:]) if fr else "(스레드 없음)"
    except Exception:
        return "(스택을 못 읽음)"


def check():
    """한 번 둘러보기 — 막힌 스레드 바꾸기 · 스레드 없는 업로드 이어서 · 대기열 다음 차례"""
    conn = connect()
    now_t = time.time()
    with _lock:
        jobs = {u: dict(j) for u, j in _jobs.items()}
    done = set()
    for uid, j in jobs.items():
        idle = now_t - j["beat"]
        if idle < STALL_SEC:
            continue
        log.warning("업로드 %s 보내기가 %d분째 진척 없음(%s) — 자리:\n%s", uid, idle // 60, j["what"], _stack(j.get("thread")))
        with _lock:
            if _jobs.get(uid, {}).get("gen") != j["gen"]:
                continue
            _jobs.pop(uid, None)                 # 옛 스레드는 풀리면 _Retired 로 끝남
        done.add(uid)
        key = j.get("file")
        prev = _stalls.get(uid)                  # 같은 편에서 잇달아(STALL_SEC 세 번 안에) 두 번 막히면 멈춤으로
        n = prev[1] + 1 if prev and key is not None and prev[0] == key and now_t - prev[2] < 3 * STALL_SEC + 2 * WATCH_SEC else 1
        _stalls[uid] = (key, n, now_t)
        if j.get("stop") or n >= 2:
            w = str(j.get("what") or "")
            at = f"「{w[len('보내는 중 '):]}」을 보내다가" if w.startswith("보내는 중 ") else "서버와 주고받다가"
            msg = None if j.get("stop") else (
                f"{at} 오래 멈췄습니다(외장 디스크 · 네트워크 연결을 확인하세요) — [이어서 판독]을 누르면 이어서 합니다")[:300]
            _finish(conn, uid, "stopped", msg)
            log.warning("업로드 %s 멈춤으로 둠(같은 곳에서 %d번 막힘)", uid, n)
            _kick()
        else:
            spawn(uid)
    for r in conn.execute("SELECT id FROM uploads WHERE status IN ('queued','inferring')"
                          " AND (server_upload_id IS NOT NULL OR status='queued')").fetchall():
        if r["id"] not in done and not running(r["id"]):
            log.warning("업로드 %s 보내기 스레드 없이 「판독 중」으로 남음 — 이어서", r["id"])
            spawn(r["id"])
    _kick()


def _pause_retry(conn, uid, msg, sec) -> bool:
    if _stopping(uid):
        return False
    _note(conn, uid, msg)
    return _pause(uid, sec)


def _source_gone(conn, uid, f) -> bool:
    """복사하지 않고 올린 업로드(원본 폴더에서 바로) — 원본 폴더(외장 디스크 · USB)가 끊겼으면 실패로 두지 않고 멈춘다"""
    try:
        if Path(f["dest_path"] or "").is_file():
            return False
        u = conn.execute("SELECT src_root FROM uploads WHERE id=?", (uid,)).fetchone()
        return bool(u and u["src_root"]) and not Path(u["src_root"]).is_dir()
    except OSError:
        return True


def _once(conn, uid):
    """한 번 돌기 — 끝나면(완료 · 멈춤 · 오류) 돌아온다. 연결이 끊기면 ServerUnavailable 을 그대로 올려 _run 이 다시 부른다"""
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    tok = link.server_token(conn, u["created_by"])
    if not tok:
        raise ServerAuth("서버 로그인이 끊겼습니다 — 다시 로그인한 뒤 [이어서 판독]을 누르세요")
    c = link.client(tok)
    left = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status IN ('copied','done')"
                        " AND stored_name IS NOT NULL", (uid,)).fetchone()["c"]
    if not u["server_upload_id"] and not left:      # 보낼 것이 없음(전부 중복 · 실패) — 서버에 묶음을 만들지 않는다
        nf = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status='failed'",
                          (uid,)).fetchone()["c"]
        _finish(conn, uid, "error" if nf else "done")
        return
    conn.execute("UPDATE uploads SET status='inferring' WHERE id=?", (uid,))
    conn.commit()
    sid = u["server_upload_id"] or _create(conn, c, u)
    s = c.get(f"/api/ingest/uploads/{sid}")
    conn.execute("UPDATE uploads SET message=NULL WHERE id=?", (uid,))      # 서버에 닿은 뒤에 「다시 연결하는 중」을 지운다
    conn.commit()
    _alive(uid)
    if s["status"] == "stopped":                 # 서버에서 멈춘 묶음 — 이어서
        c.post(f"/api/uploads/{sid}/resume")
    orig = bool(s.get("orig"))                   # 0928(12:11): 서버가 원본을 받는다 — 프레임 대신 원본
    rows = conn.execute(
        "SELECT uf.*, f.offset_sec folder_off, f.server_folder_id FROM upload_files uf"
        " JOIN upload_folders f ON f.id=uf.folder_id WHERE uf.upload_id=? AND uf.status='copied'"
        " AND uf.stored_name IS NOT NULL AND uf.sent_at IS NULL ORDER BY uf.id", (uid,)).fetchall()
    last_m = time.time()
    for f in rows:
        _LIVE.pop(uid, None)
        _beat(uid, f"보내는 중 {f['filename']}", f["id"])
        if time.time() - last_m > MIRROR_SEC:        # 0928(13:16): 보내는 동안에도 서버 판독 진행을 이 PC 에 적는다(전에는 다 보낸 뒤에야)
            last_m = time.time()
            _mirror(conn, uid, c.get(f"/api/ingest/uploads/{sid}"))
        if _stopping(uid):
            _finish(conn, uid, "stopped")
            return
        if _source_gone(conn, uid, f):             # 0928 #18
            _finish(conn, uid, "stopped", "원본 폴더에 연결할 수 없습니다(외장 디스크 · USB 연결을 확인하세요) — 다시 연결한 뒤 [이어서 판독]을 누르세요")
            return
        if (send_orig if orig else send_file)(conn, c, uid, sid, f) == "stopped":     # 원본을 보내다 [판독 중지]
            _LIVE.pop(uid, None)
            _finish(conn, uid, "stopped")
            return
        _alive(uid)
    _LIVE.pop(uid, None)
    conn.execute("UPDATE uploads SET uploaded_at=COALESCE(uploaded_at, ?) WHERE id=?", (now(), uid))   # 0927: 다 보냄
    conn.commit()
    _kick()                                      # 0927b: 다 보냈으면 대기 중인 다음 업로드를 올린다(판독은 서버가 따로)
    _beat(uid, "서버 판독 따라가기", 0)
    while True:                                  # 서버 판독 따라가기
        st = _mirror(conn, uid, c.get(f"/api/ingest/uploads/{sid}"))
        _alive(uid)
        if st in ("done", "error"):
            _finish(conn, uid, st)
            return
        if st == "stopped":
            _finish(conn, uid, "stopped", "서버에서 판독을 멈췄습니다 — [이어서 판독]을 누르면 이어서 합니다")
            return
        if _stopping(uid):
            _finish(conn, uid, "stopped")
            return
        time.sleep(max(0.5, float(cfg.agent["poll_sec"])))
