"""실행(run) 워커와 결과 내보내기."""
import json, re, shutil, threading, traceback
from collections import defaultdict
from pathlib import Path

from .config import cfg
from .db import connect, now, log
from . import pipeline as P
from .species import kor, is_empty, EMPTY_SP, video_name

_lock = threading.Lock()
_current = {"run_id": None, "cancel": False, "message": "", "upload_id": None}


def status():
    with _lock:
        return dict(_current)


def cancel():
    with _lock:
        _current["cancel"] = True


# ------------------------------------------------------------------
# 실행
# ------------------------------------------------------------------
def start_run(user_id: int, model_id: int, input_dir: str, opts: dict) -> int:
    conn = connect()
    vids = P.list_videos(input_dir)
    cur = conn.execute(
        "INSERT INTO runs(model_id,folder_path,status,total,done,started_by,started_at,message)"
        " VALUES(?,?,?,?,0,?,?,?)",
        (model_id, str(input_dir), "pending", len(vids), user_id, now(),
         json.dumps(opts, ensure_ascii=False)))
    run_id = cur.lastrowid
    conn.commit()
    log(conn, user_id, "run_start", "run", run_id, f"{input_dir} ({len(vids)}개)")

    t = threading.Thread(target=_worker, args=(run_id, model_id, vids, opts), daemon=True)
    t.start()
    return run_id


def _worker(run_id, model_id, vids, opts):
    conn = connect()
    with _lock:
        _current.update(run_id=run_id, cancel=False, message="준비 중")

    def upd(**kw):
        sets = ",".join(f"{k}=?" for k in kw)
        conn.execute(f"UPDATE runs SET {sets} WHERE id=?", (*kw.values(), run_id))
        conn.commit()

    try:
        row = conn.execute("SELECT * FROM models WHERE id=?", (model_id,)).fetchone()
        model_path = row["path"] if row else ""
        pl, deps = P.make_pipeline(model_path, {**cfg.pipeline, **opts},
                                   prefer_real=not cfg.mock_pipeline,
                                   inference=cfg.inference)

        if isinstance(pl, P.RealPipeline):
            with _lock: _current["message"] = "모델 로딩 중(수 분 소요)"
            dev = pl.load(cfg.dino_model_dir, cfg.sam_checkpoint)
            mode = f"실제({dev})"
        else:
            missing = [k for k, v in deps.items()
                       if k not in ("can_real", "can_frames") and not v]
            mode = "모의" + (f" · 미설치: {', '.join(missing)}" if missing else "")

        upd(status="running", message=mode)
        with _lock: _current["message"] = mode

        frames_dir = cfg.frames_dir / f"run{run_id}"
        frames_dir.mkdir(parents=True, exist_ok=True)

        done = 0
        for v in vids:
            if status()["cancel"]:
                upd(status="canceled", finished_at=now()); break
            with _lock: _current["message"] = f"{mode} | {v.name}"
            try:
                r = pl.process(v, frames_dir, opts)
                _save_video(conn, run_id, r, f"run{run_id}")
            except Exception as e:
                conn.execute(
                    "INSERT INTO videos(run_id,filename,src_path,dominant,category,"
                    "confidence,count_json,n_frames,peak_frame,anomaly_json,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, v.name, str(v), None, "실패", 0.0, "{}", 0, 0,
                     json.dumps({"error": str(e)}, ensure_ascii=False), now()))
                conn.commit()
            done += 1
            upd(done=done)
        else:
            upd(status="done", finished_at=now())
    except Exception as e:
        upd(status="failed", finished_at=now(), message=str(e)[:400])
        traceback.print_exc()
    finally:
        with _lock:
            _current.update(run_id=None, cancel=False, message="")
        _next_queued()


# ------------------------------------------------------------------
# S3: 업로드 판독 — 업로드(수거 회차) 하나 = 실행 하나. 상태 queued → inferring → done/error/stopped
# ------------------------------------------------------------------
def _default_model(conn):
    r = conn.execute("SELECT id FROM models WHERE is_active=1 ORDER BY id DESC LIMIT 1").fetchone()
    return r["id"] if r else None


def start_upload_run(upload_id: int):
    """정리가 끝난 업로드를 판독한다. 다른 판독이 돌고 있으면 queued 로 두고 끝나면 이어서 시작.
    이미 실행이 있는 업로드(판독 중지 뒤 이어서 판독)는 같은 실행에 이어 붙인다."""
    conn = connect()
    with _lock:
        busy = _current["run_id"] is not None
        if not busy:
            _current.update(run_id=-1, cancel=False, message="준비 중")   # 자리 먼저 잡기
    if busy:
        conn.execute("UPDATE uploads SET status='queued' WHERE id=?", (upload_id,))
        conn.commit()
        return None
    try:
        u = conn.execute("SELECT * FROM uploads WHERE id=?", (upload_id,)).fetchone()
        todo = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status='copied'"
                            " AND stored_name IS NOT NULL AND video_id IS NULL", (upload_id,)).fetchone()["c"]
        opts = {"frame_mode": cfg.default_frame_mode,
                "fps_sample": (cfg.pipeline or {}).get("fps_sample", 1), "upload_id": upload_id}
        from .uploads import media_root
        if u["run_id"]:
            run_id = u["run_id"]
            row = conn.execute("SELECT model_id, message FROM runs WHERE id=?", (run_id,)).fetchone()
            model_id = row["model_id"]
            conn.execute("UPDATE runs SET status='pending', finished_at=NULL,"
                         " total=done+? WHERE id=?", (todo, run_id))
        else:
            model_id = _default_model(conn)
            cur = conn.execute(
                "INSERT INTO runs(model_id,folder_path,status,total,done,started_by,started_at,message)"
                " VALUES(?,?,?,?,0,?,?,?)",
                (model_id, str(media_root()), "pending", todo, u["created_by"], now(),
                 json.dumps(opts, ensure_ascii=False)))
            run_id = cur.lastrowid
            conn.execute("UPDATE uploads SET run_id=? WHERE id=?", (run_id, upload_id))
        conn.execute("UPDATE uploads SET status='inferring' WHERE id=?", (upload_id,))
        conn.commit()
        log(conn, u["created_by"], "upload_infer", "upload", upload_id, f"run {run_id} ({todo}개)")
    except Exception:
        with _lock:
            _current.update(run_id=None, cancel=False, message="")
        raise
    with _lock:
        _current.update(run_id=run_id, upload_id=upload_id)
    threading.Thread(target=_upload_worker, args=(run_id, upload_id, model_id, opts), daemon=True).start()
    return run_id


def _upload_worker(run_id, upload_id, model_id, opts):
    conn = connect()

    def upd(**kw):
        sets = ",".join(f"{k}=?" for k in kw)
        conn.execute(f"UPDATE runs SET {sets} WHERE id=?", (*kw.values(), run_id))
        conn.commit()

    stopped, down = False, None
    try:
        row = conn.execute("SELECT * FROM models WHERE id=?", (model_id,)).fetchone()
        pl, deps = P.make_pipeline(row["path"] if row else "", {**cfg.pipeline, **opts},
                                   prefer_real=not cfg.mock_pipeline,
                                   inference=cfg.inference)
        remote = getattr(pl, "name", "") == "원격"
        if isinstance(pl, P.RealPipeline):
            with _lock: _current["message"] = "GPU 서버 연결 중" if remote else "모델 로딩 중(수 분 소요)"
            dev = pl.load(cfg.dino_model_dir, cfg.sam_checkpoint)
            mode = f"원격({dev})" if remote else f"실제({dev})"
        else:
            mode = "모의"
        upd(status="running", message=json.dumps({**opts, "mode": mode}, ensure_ascii=False))
        frames_dir = cfg.frames_dir / f"run{run_id}"
        frames_dir.mkdir(parents=True, exist_ok=True)
        rows = conn.execute(
            "SELECT uf.*, f.offset_sec folder_off, f.camera_id, s.folder_name cam_name, u.src_root, u.src_kind"
            " FROM upload_files uf JOIN upload_folders f ON f.id=uf.folder_id"
            " JOIN uploads u ON u.id=uf.upload_id LEFT JOIN site_master s ON s.id=f.camera_id"
            " WHERE uf.upload_id=? AND uf.status='copied' AND uf.stored_name IS NOT NULL"
            " AND uf.video_id IS NULL ORDER BY uf.id", (upload_id,)).fetchall()
        for f in rows:
            if status()["cancel"]:
                stopped = True
                break
            with _lock: _current["message"] = f"{mode} | {f['stored_name']}"
            try:
                r = pl.process(Path(f["dest_path"]), frames_dir, {**opts, "frame_base": f"u{f['id']}"})
                r["filename"] = f["stored_name"]
                vid = _save_video(conn, run_id, r, f"run{run_id}", preset=_preset(f))
                conn.execute("UPDATE upload_files SET status='done', video_id=? WHERE id=?", (vid, f["id"]))
                conn.execute("UPDATE uploads SET n_done=n_done+1 WHERE id=?", (upload_id,))
                conn.commit()
                _after_video(conn, vid)
            except Exception as e:
                traceback.print_exc()
                if _unavailable(e):             # S7: GPU 서버가 꺼짐 → 이 편은 그대로 두고 멈춤([이어서 판독])
                    stopped, down = True, str(e)[:300]
                    break
                conn.execute("UPDATE upload_files SET status='failed', error=? WHERE id=?",
                             (str(e)[:200], f["id"]))
                conn.commit()
            conn.execute("UPDATE runs SET done=done+1 WHERE id=?", (run_id,))
            conn.commit()
        nf = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status='failed'",
                          (upload_id,)).fetchone()["c"]
        if stopped:
            upd(status="canceled", finished_at=now())
            conn.execute("UPDATE uploads SET status='stopped', n_failed=?" + (", message=?" if down else "")
                         + " WHERE id=?", (nf, down, upload_id) if down else (nf, upload_id))
        else:
            upd(status="done", finished_at=now())
            conn.execute("UPDATE uploads SET status=?, n_failed=?, finished_at=? WHERE id=?",
                         ("error" if nf else "done", nf, now(), upload_id))
            _notify_done(conn, upload_id)
        conn.commit()
    except Exception as e:
        traceback.print_exc()
        if _unavailable(e):                     # S7: 시작할 때 GPU 서버가 없으면 「중지」로 두고 나중에 이어서
            down = str(e)[:300]
            upd(status="canceled", finished_at=now())
            conn.execute("UPDATE uploads SET status='stopped', message=? WHERE id=?", (str(e)[:300], upload_id))
        else:
            upd(status="failed", finished_at=now(), message=str(e)[:400])
            conn.execute("UPDATE uploads SET status='error', message=? WHERE id=?", (str(e)[:300], upload_id))
        conn.commit()
    finally:
        with _lock:
            _current.update(run_id=None, upload_id=None, cancel=False, message="")
        if not down:
            _next_queued()


def _unavailable(e):
    """S7: GPU 서버에 닿지 않는 오류인가(다시 해 보면 될 일)"""
    return type(e).__name__ == "ServerUnavailable"


def _preset(f):
    """업로드 전에 읽어 둔 값 → videos 칸. 촬영 시각은 사람이 보정한 값까지 반영"""
    from .uploads import _eff, _iso
    d, src = _eff(dict(f), f["folder_off"])
    return {"upload_id": f["upload_id"], "camera_id": f["camera_id"], "site_folder": f["cam_name"],
            "shot_at": _iso(d), "shot_raw": f["shot_raw"], "shot_src": src,
            "shot_offset": (f["folder_off"] or 0) + (f["shot_offset"] or 0),
            "media_kind": f["media_kind"], "duration_sec": f["duration_sec"],
            "file_hash": f["file_hash"],
            # S4: 끌어다 놓은 파일은 원래 경로를 모른다(브라우저가 주지 않음) — 상대경로만 남긴다
            "orig_path": ("(끌어다 놓기) " + f["rel_path"]) if f["src_kind"] == "drop" else
            (_agent_orig(f) if f["src_kind"] == "agent" else
             (str(Path(f["src_root"]) / f["rel_path"]) if f["src_root"] else None))}


def _agent_orig(f):
    """C1: 올리기 도구로 받은 파일 — 원본은 올린 PC 에 있다. 「(올리기 도구 · PC 이름) 상대경로」"""
    keys = f.keys() if hasattr(f, "keys") else f
    pc = f["src_pc"] if "src_pc" in keys else None
    return f"(올리기 도구{' · ' + pc if pc else ''}) {f['rel_path'] or f['filename']}"


def _after_video(conn, vid):
    """영상 한 편 저장 뒤 — 종별 썸네일(320×180 WebP). 실패해도 판독은 계속한다"""
    try:
        from .thumbs import build_video_thumbs
        build_video_thumbs(conn, vid)
    except Exception:
        traceback.print_exc()


def _notify_done(conn, upload_id):
    """N-11: 올린 사람에게 「AI 판독 완료 · N편 중 자동 처리 가능 M편」"""
    from . import rules
    u = conn.execute("SELECT created_by FROM uploads WHERE id=?", (upload_id,)).fetchone()
    c = rules.count(conn, "upload_id=?", (upload_id,))
    if u and u["created_by"]:
        conn.execute("INSERT INTO notifications(user_id, kind, body, link, created_at) VALUES(?,?,?,?,?)",
                     (u["created_by"], "infer_done",
                      f"AI 판독 완료 · {c['total']}편 중 자동 처리 가능 {c['auto']}편",
                      f"#review?upload={upload_id}", now()))


def _next_queued():
    """판독이 끝나면 기다리던 업로드(가장 먼저 올린 것)를 이어서 시작"""
    try:
        conn = connect()
        r = conn.execute("SELECT id FROM uploads WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
        if r:
            start_upload_run(r["id"])
    except Exception:
        traceback.print_exc()


def _save_video(conn, run_id, r, sub, preset=None):
    cur = conn.execute(
        "INSERT INTO videos(run_id,filename,src_path,dominant,category,confidence,"
        "count_json,n_frames,peak_frame,anomaly_json,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, r["filename"], r["src_path"], r["dominant"], r["category"],
         r["confidence"], json.dumps(r["counts"], ensure_ascii=False),
         r["n_frames"], r["peak_frame"],
         json.dumps({"items": r["anomalies"], "frames": r["frames"], "sub": sub,
                     "frame_counts": r.get("frame_counts", [])},
                    ensure_ascii=False), now()))
    vid = cur.lastrowid
    if preset:        # S3: 업로드 전에 읽어 둔 값을 먼저 넣는다 — _fill_media 는 비어 있는 칸만 채운다
        keys = [k for k in preset if preset[k] is not None]
        if keys:
            conn.execute(f"UPDATE videos SET {','.join(k + '=?' for k in keys)} WHERE id=?",
                         (*[preset[k] for k in keys], vid))
    _fill_media(conn, vid, r["src_path"], r.get("sat_mean"))
    rows = []
    for fr in r["frames"]:
        for b in fr["boxes"]:
            rows.append((vid, fr["idx"], b["x"], b["y"], b["w"], b["h"],
                         b["cls"], b.get("cls_conf"), b.get("box_conf"), 1))
    if rows:
        conn.executemany(
            "INSERT INTO detections(video_id,frame_idx,x,y,w,h,cls,cls_conf,box_conf,is_kept)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    return vid


def _fill_media(conn, vid, src, sat_mean=None):
    """S2: 촬영일시(파일 메타데이터) · 영상 길이 · 사진/영상 · 카메라를 채운다.

    판독 중에 원래 자리에서 읽는다. S3 부터는 업로드 전에 먼저 읽어 두므로(shot_at 이
    이미 있으면) 덮어쓰지 않는다 — 사람이 보정한 값(manual · offset)을 지키기 위해서다.
    """
    from .mediameta import read_shot
    from .master import camera_for, org_flag
    from .codes import MP4_TIME_IS_LOCAL, NIGHT_SAT_THRESHOLD
    try:
        if sat_mean is not None:       # 주야 = 채도 < 기준(org_settings night_sat_threshold 가 있으면 그 값)
            th = NIGHT_SAT_THRESHOLD
            r0 = conn.execute("SELECT value FROM org_settings WHERE key='night_sat_threshold'").fetchone()
            try:
                th = float(r0["value"]) if r0 and r0["value"] not in (None, "") else th
            except ValueError:
                pass
            conn.execute("UPDATE videos SET sat_mean=?, is_night=? WHERE id=?",
                         (sat_mean, 1 if sat_mean < th else 0, vid))
        if not src or not Path(src).is_file():
            conn.execute("UPDATE videos SET media_kind=COALESCE(media_kind,'video') WHERE id=?", (vid,))
            return                     # C1: 보관소 판독 — 원본이 서버에 없다(촬영일시 · 길이는 올리기 도구가 보냄)
        m = read_shot(src, mp4_local=org_flag(conn, "shot_mp4_local", MP4_TIME_IS_LOCAL))
        cam = camera_for(conn, Path(src).parent.name)
        conn.execute(
            "UPDATE videos SET"
            " shot_raw=CASE WHEN shot_at IS NULL THEN ? ELSE shot_raw END,"
            " shot_src=CASE WHEN shot_at IS NULL THEN ? ELSE shot_src END,"
            " shot_at=COALESCE(shot_at, ?),"
            " duration_sec=COALESCE(duration_sec, ?), media_kind=?,"
            " camera_id=COALESCE(camera_id, ?) WHERE id=?",
            (m["shot_raw"], m["shot_src"], m["shot_at"], m["duration_sec"],
             m["media_kind"], cam, vid))
    except Exception:
        traceback.print_exc()          # 촬영일시를 못 읽어도 판독 결과 저장은 계속한다


# ------------------------------------------------------------------
# 내보내기 (종별 이름 변경)
# ------------------------------------------------------------------
SAFE = re.compile(r'[\\/:*?"<>|]+')


def _safe(name: str) -> str:
    return SAFE.sub("_", str(name)).strip() or "미분류"


def preview_export(run_id: int, opts: dict) -> list:
    """실제로 옮기기 전 새 이름 미리보기"""
    conn = connect()
    q = ("SELECT id,filename,src_path,dominant,category,confidence,count_json,"
         "status,final_species,final_count FROM videos WHERE run_id=?")
    args = [run_id]
    if opts.get("only_confirmed", True):
        q += " AND status='confirmed'"
    q += " ORDER BY filename"
    rows = conn.execute(q, args).fetchall()

    pattern = opts.get("pattern", "{종}_{번호}")
    start = 0
    # 자릿수 자동: 종별 최대 개수 기준
    from collections import Counter as _C
    per = _C()
    for r0 in rows:
        per[(r0["final_species"] or video_name(r0["dominant"]))] += 1
    mx = max(per.values()) if per else 1
    pad = int(opts.get("pad") or 0) or max(2, len(str(mx - 1 if mx else 0)))
    group = bool(opts.get("group_by_species", True))
    include_bg = bool(opts.get("include_background", False))

    counter = defaultdict(int)
    out = []
    for r in rows:
        sp_ko = r["final_species"] or video_name(r["dominant"])
        sp = sp_ko
        if is_empty(sp_ko) and not include_bg:
            out.append({"video_id": r["id"], "src": r["src_path"],
                        "original": r["filename"], "skip": True,
                        "reason": "빈영상"})
            continue
        idx = start + counter[sp_ko]; counter[sp_ko] += 1
        ext = Path(r["filename"]).suffix
        num = str(idx).zfill(pad) if pad else str(idx)
        counts = {}
        try: counts = json.loads(r["count_json"] or "{}")
        except Exception: pass
        cnt_final = r["final_count"] if r["final_count"] is not None else counts.get(sp_ko, 1)
        newname = (pattern
                   .replace("{종}", _safe(sp_ko))
                   .replace("{번호}", num)
                   .replace("{원본}", Path(r["filename"]).stem)
                   .replace("{마리수}", str(cnt_final))
                   .replace("{분류}", _safe(r["category"] or ""))) + ext
        rel = (Path(_safe(sp_ko)) / newname) if group else Path(newname)
        out.append({"video_id": r["id"], "src": r["src_path"],
                    "original": r["filename"], "new": str(rel),
                    "species": sp_ko, "count": cnt_final, "skip": False})
    return out


def do_export(run_id: int, out_dir: str, opts: dict, user_id: int) -> dict:
    plan = preview_export(run_id, opts)
    mode = opts.get("mode", "copy")          # copy | move
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)

    okc = skip = err = 0
    errors = []
    for p in plan:
        if p.get("skip"):
            skip += 1; continue
        src = Path(p["src"]); dst = root / p["new"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            if not src.exists():
                raise FileNotFoundError("원본 없음")
            if dst.exists():
                stem, ext = dst.stem, dst.suffix
                k = 1
                while dst.exists():
                    dst = dst.with_name(f"{stem}({k}){ext}"); k += 1
            if mode == "move":
                shutil.move(str(src), str(dst))
            else:
                shutil.copy2(str(src), str(dst))
            okc += 1
        except Exception as e:
            err += 1; errors.append(f"{p['original']}: {e}")

    # 목록 CSV 도 같이
    try:
        import csv
        with open(root / "목록.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["원본파일", "새이름", "종", "마리수"])
            for p in plan:
                if p.get("skip"):
                    w.writerow([p["original"], "", EMPTY_SP, 0])
                else:
                    w.writerow([p["original"], p["new"], p["species"], p.get("count") or ""])
    except Exception:
        pass

    conn = connect()
    log(conn, user_id, "export", "run", run_id,
        f"{out_dir} | {mode} | 성공 {okc} 건너뜀 {skip} 실패 {err}")
    return {"ok": okc, "skipped": skip, "failed": err,
            "errors": errors[:20], "out_dir": str(root)}
