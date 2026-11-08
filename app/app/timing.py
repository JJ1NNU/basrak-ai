"""0927: 처리 시간 — 업로드 시작 · 업로드 완료(다 받음) · AI 판독 완료 시각과 판독 시간(#3 · #4).

기록하는 곳
- uploads.started_at(올리기 시작) · uploads.uploaded_at(파일을 다 받음 — 올리기 도구 업로드는 서버가 마지막 파일을 받은 때)
  · uploads.finished_at(판독까지 끝남, 전부터 있던 칸).
- infer_jobs.started_at · finished_at(한 편 판독 — 서버 판독 작업자).
- 서버 로그(data/logs/server.log): 한 편마다 「[timing] 판독 …」, 업로드가 끝나면 「[timing] 업로드 … 완료」 한 줄.

보는 곳: /v1/admin/info 의 timing(관리자 도구 서버정보_보기.bat) · 설정 › 판독 서버(최근 판독 평균) ·
업로드 진행 칸의 「AI 판독 예상」(편당 초 × 남은 편수).
"""
from datetime import datetime

DEFAULT_SPV = 6.0          # 기록이 없을 때 편당 판독 초(가안 — GPU 서버 자가 시험 장당 0.37초 × 1초 1장 약 16장)


def _t(s):
    try:
        return datetime.fromisoformat(str(s)) if s else None
    except ValueError:
        return None


def _sec(a, b):
    ta, tb = _t(a), _t(b)
    return (tb - ta).total_seconds() if ta and tb and tb >= ta else None


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def spv(conn, n=200):
    """최근 판독 n편의 편당 판독 초(중앙값). 기록이 없으면 DEFAULT_SPV"""
    try:
        rows = conn.execute("SELECT started_at, finished_at FROM infer_jobs WHERE status='done'"
                            " AND started_at IS NOT NULL AND finished_at IS NOT NULL ORDER BY id DESC LIMIT ?",
                            (n,)).fetchall()
    except Exception:
        return DEFAULT_SPV
    m = _median(_sec(r["started_at"], r["finished_at"]) for r in rows)
    return round(m, 2) if m else DEFAULT_SPV


def upload_stats(conn, uid) -> dict:
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        return {}
    keys = u.keys()
    jobs = conn.execute("SELECT j.started_at, j.finished_at, f.n_frames FROM infer_jobs j"
                        " LEFT JOIN upload_files f ON f.id=j.file_id WHERE j.upload_id=? AND j.status='done'",
                        (uid,)).fetchall()
    per = [_sec(j["started_at"], j["finished_at"]) for j in jobs]
    per = [x for x in per if x is not None]
    frames = sum(j["n_frames"] or 0 for j in jobs)
    started = (u["started_at"] if "started_at" in keys else None) or u["created_at"]
    uploaded = u["uploaded_at"] if "uploaded_at" in keys else None
    first_job = min((j["started_at"] for j in jobs if j["started_at"]), default=None)
    last_job = max((j["finished_at"] for j in jobs if j["finished_at"]), default=None)
    return {
        "id": uid, "label": u["src_label"] if "src_label" in keys else None,
        "pc": u["src_pc"] if "src_pc" in keys else None, "status": u["status"],
        "n_videos": len(jobs), "n_frames": frames,
        "started_at": started, "uploaded_at": uploaded, "finished_at": u["finished_at"],
        "receive_sec": _sec(started, uploaded),
        "infer_sec": round(sum(per), 1) if per else None,
        "infer_span_sec": _sec(first_job, last_job),
        "sec_per_video": round(sum(per) / len(per), 2) if per else None,
        "sec_per_frame": round(sum(per) / frames, 3) if per and frames else None,
        "total_sec": _sec(started, u["finished_at"]),
    }


def summary(conn, n=10) -> dict:
    """최근 n개 업로드(판독한 편이 있는 것)의 처리 시간 + 전체 평균 — 배포 안내용 측정"""
    ids = [r["upload_id"] for r in conn.execute(
        "SELECT upload_id, MAX(id) m FROM infer_jobs WHERE status='done' GROUP BY upload_id ORDER BY m DESC LIMIT ?",
        (n,)).fetchall()]
    items = [upload_stats(conn, i) for i in ids]
    nv = sum(x["n_videos"] for x in items)
    isum = sum(x["infer_sec"] or 0 for x in items)
    fr = sum(x["n_frames"] for x in items)
    return {"uploads": items, "n_videos": nv, "sec_per_video": round(isum / nv, 2) if nv else None,
            "sec_per_frame": round(isum / fr, 3) if fr else None, "spv_median": spv(conn)}


def log_video(upload_id, file_id, video_id, n_frames, sec):
    print(f"[timing] 판독 업로드 {upload_id} · 받기 {file_id} → 영상 {video_id} · 프레임 {n_frames}장 · "
          f"{sec:.1f}초 ({(sec / n_frames if n_frames else 0):.2f}초/장)", flush=True)


def log_upload(conn, uid):
    s = upload_stats(conn, uid)
    if not s:
        return
    m = lambda x: "—" if x is None else f"{x / 60:.1f}분"
    print(f"[timing] 업로드 {uid} 완료 · 영상 {s['n_videos']}편 · 프레임 {s['n_frames']}장 · "
          f"올리기 시작→다 받음 {m(s['receive_sec'])} · 판독 합계 {m(s['infer_sec'])}"
          f"(편당 {s['sec_per_video'] or 0:.1f}초 · 장당 {s['sec_per_frame'] or 0:.2f}초) · 전체 {m(s['total_sec'])}", flush=True)
