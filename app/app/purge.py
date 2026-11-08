"""0927b(사용자 17:54 #10): 서버 기록 지우기 — 시험으로 올린 업로드의 조사기록 · 영상을 서버에서 지운다.

누가 · 어떻게: 관리자 도구 「서버_기록삭제.bat」 → POST /v1/admin/purge(관리자 키, gpu_server/server.py).
  ① 미리보기(dry_run) — 지울 업로드 목록 · 영상 · 조사기록 · 보관소 크기 ② 확인 문구를 넣어야 실제로 지운다.
대상: before(그 날짜 00:00) 전에 만든 업로드 가운데 끝난 것(done · error · stopped)만 — 올리는 중 · 판독 중 · 확인 대기 ·
  업로드 대기(지금 올리고 있는 업로드)와 그날 이후 업로드는 건드리지 않는다. keep = 남길 업로드 번호.
지우는 것(그 업로드의 영상 모두): 조사기록 · 박스 · 썸네일 · 보류 · 베스트 컷 · 학습 후보 · 변경 이력 · 판독 작업 · 설치 기록 ·
  업로드 · 실행 기록 + 보관소 프레임 폴더(다른 업로드가 같은 영상을 쓰면 남김). 알림 · 계정 · 조사지점 · 종 목록 · 모델은 그대로.
먼저 DB 를 work/backups 에 떠 두고(되돌릴 때), 보관소 폴더는 지우지 않고 보관소 안 「.지운기록/<시각>」으로 옮긴다
  (같은 드라이브라 곧바로 — 확인 뒤 그 폴더를 직접 지우면 공간이 빈다).
"""
import shutil, sqlite3
from datetime import datetime
from pathlib import Path

FINAL = ("done", "error", "stopped")


def _q(n):
    return ",".join("?" * n)


def targets(conn, before, keep=()) -> list:
    keep = {int(x) for x in keep or ()}
    rows = conn.execute("SELECT * FROM uploads WHERE created_at < ? ORDER BY id", (str(before),)).fetchall()
    return [r for r in rows if r["id"] not in keep and r["status"] in FINAL]


def _video_ids(conn, uids):
    if not uids:
        return []
    q = _q(len(uids))
    v = {r[0] for r in conn.execute(f"SELECT id FROM videos WHERE upload_id IN ({q})", uids)}
    v |= {r[0] for r in conn.execute(f"SELECT video_id FROM upload_files WHERE upload_id IN ({q}) AND video_id IS NOT NULL", uids)}
    return sorted(v)


def plan(conn, before, keep=()) -> dict:
    """미리보기 — 지울 업로드 · 영상 · 조사기록 수, 남는 것"""
    ts = targets(conn, before, keep)
    uids = [r["id"] for r in ts]
    vids = _video_ids(conn, uids)
    users = {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}
    n_obs = conn.execute(f"SELECT COUNT(*) FROM observations WHERE video_id IN ({_q(len(vids))})", vids).fetchone()[0] if vids else 0
    rels = _rels(conn, uids)
    left = conn.execute("SELECT id, created_at, status, src_label, src_pc FROM uploads"
                        + (f" WHERE id NOT IN ({_q(len(uids))})" if uids else "") + " ORDER BY id", uids).fetchall()
    return {"before": str(before), "uploads": [{"id": r["id"], "created_at": r["created_at"], "status": r["status"],
                                                "name": r["src_label"] or Path(r["src_root"] or "").name, "pc": r["src_pc"],
                                                "by": users.get(r["created_by"]), "n_videos": r["n_videos"], "n_photos": r["n_photos"]}
                                               for r in ts],
            "videos": len(vids), "observations": n_obs, "archive_dirs": len(rels),
            "archive_mb": round(sum(_size(p) for p in rels) / 2**20, 1),
            "kept": [{"id": r["id"], "created_at": r["created_at"], "status": r["status"], "name": r["src_label"], "pc": r["src_pc"]}
                     for r in left]}


def _rels(conn, uids):
    """지울 업로드만 쓰는 보관소 폴더(다른 업로드 · 영상이 같은 폴더를 쓰면 뺌)"""
    from . import archive as A
    if not uids:
        return []
    q = _q(len(uids))
    mine = {r[0] for r in conn.execute(f"SELECT DISTINCT archive_rel FROM upload_files WHERE upload_id IN ({q})"
                                       " AND archive_rel IS NOT NULL AND archive_rel != ''", uids)}
    other = {r[0] for r in conn.execute(f"SELECT DISTINCT archive_rel FROM upload_files WHERE upload_id NOT IN ({q})"
                                        " AND archive_rel IS NOT NULL", uids)}
    out = []
    for rel in sorted(mine - other):
        try:
            p = A.abs_dir(rel)
        except Exception:
            continue
        if p.is_dir():
            out.append(p)
    return out


def _size(p: Path) -> int:
    n = 0
    for f in p.rglob("*"):
        try:
            if f.is_file():
                n += f.stat().st_size
        except OSError:
            pass
    return n


def _backup(conn_path, tag):
    from .config import cfg
    bdir = cfg.work_dir / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    dst = bdir / f"camtrap_{datetime.now():%Y%m%d_%H%M%S}_{tag}.db"
    src = sqlite3.connect(conn_path)
    try:
        tgt = sqlite3.connect(dst)
        src.backup(tgt)
        tgt.close()
    finally:
        src.close()
    return dst


def run(conn, before, keep=(), actor=None) -> dict:
    """실제로 지운다(미리보기와 같은 대상). 반환 = 지운 수 · DB 사본 · 보관소 옮긴 자리"""
    from .config import cfg
    from . import archive as A
    ts = targets(conn, before, keep)
    uids = [r["id"] for r in ts]
    if not uids:
        return {"ok": True, "uploads": 0, "videos": 0, "observations": 0, "backup": None, "trash": None}
    backup = _backup(str(cfg.db_path), "before_purge")
    vids = _video_ids(conn, uids)
    rels = _rels(conn, uids)
    runs = sorted({r["run_id"] for r in ts if r["run_id"]} |
                  ({r[0] for r in conn.execute(f"SELECT DISTINCT run_id FROM videos WHERE id IN ({_q(len(vids))})"
                                               " AND run_id IS NOT NULL", vids)} if vids else set()))
    thumbs = {r[0] for r in conn.execute(f"SELECT DISTINCT hash FROM video_thumbs WHERE video_id IN ({_q(len(vids))})", vids)} \
        if vids else set()
    n = {}
    uq = _q(len(uids))
    try:
        if vids:
            vq = _q(len(vids))
            holds = [r[0] for r in conn.execute(f"SELECT id FROM hold_requests WHERE video_id IN ({vq})", vids)]
            if holds:
                conn.execute(f"DELETE FROM hold_replies WHERE hold_id IN ({_q(len(holds))})", holds)
            for t in ("observations", "detections", "video_thumbs", "hold_requests", "best_photos", "best_metrics",
                      "staged", "train_candidates", "change_log"):
                try:
                    n[t] = conn.execute(f"DELETE FROM {t} WHERE video_id IN ({vq})", vids).rowcount
                except sqlite3.OperationalError:          # 옛 DB 에 없는 표
                    n[t] = 0
            conn.execute(f"UPDATE users SET last_video_id=NULL WHERE last_video_id IN ({vq})", vids)
            n["videos"] = conn.execute(f"DELETE FROM videos WHERE id IN ({vq})", vids).rowcount
        for t in ("infer_jobs", "camera_deployments", "upload_files", "upload_folders"):
            n[t] = conn.execute(f"DELETE FROM {t} WHERE upload_id IN ({uq})", uids).rowcount
        n["uploads"] = conn.execute(f"DELETE FROM uploads WHERE id IN ({uq})", uids).rowcount
        for rid in runs:
            if not conn.execute("SELECT 1 FROM videos WHERE run_id=? LIMIT 1", (rid,)).fetchone() and \
                    not conn.execute("SELECT 1 FROM uploads WHERE run_id=? LIMIT 1", (rid,)).fetchone():
                conn.execute("DELETE FROM runs WHERE id=?", (rid,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    # 파일 — 지우지 않고 보관소 안 「.지운기록/<시각>」으로(같은 드라이브, 확인 뒤 사람이 지움)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    trash = A.root() / ".지운기록" / stamp
    moved = 0
    for p in rels:
        try:
            rel = p.relative_to(A.root())
        except ValueError:
            continue
        dst = trash / "archive" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(p), str(dst))
            moved += 1
        except OSError:
            pass
    fdir = cfg.frames_dir
    for rid in runs:
        d = fdir / f"run{rid}"
        if d.is_dir() and not conn.execute("SELECT 1 FROM runs WHERE id=?", (rid,)).fetchone():
            (trash / "frames").mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(d), str(trash / "frames" / d.name))
            except OSError:
                pass
    for v in vids:
        d = fdir / "clean" / f"v{v}"
        if d.is_dir():
            (trash / "frames" / "clean").mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(d), str(trash / "frames" / "clean" / d.name))
            except OSError:
                pass
    used = {r[0] for r in conn.execute("SELECT DISTINCT hash FROM video_thumbs")}
    for h in thumbs - used:
        if not h:
            continue
        f = fdir / "thumbs" / h[:2] / f"{h}.webp"
        if f.is_file():
            (trash / "frames" / "thumbs").mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(f), str(trash / "frames" / "thumbs" / f.name))
            except OSError:
                pass
    from .db import log
    log(conn, actor, "purge", "upload", None,
        f"{before} 전 업로드 {len(uids)}개 · 영상 {len(vids)}편 · 조사기록 {n.get('observations', 0)}행 지움(DB 사본 {backup.name})")
    return {"ok": True, "uploads": len(uids), "upload_ids": uids, "videos": len(vids),
            "observations": n.get("observations", 0), "deleted": n, "archive_moved": moved,
            "backup": str(backup), "trash": str(trash) if trash.exists() else None}


# ================================================================ 0928(사용자 01:48): 작업 › 최근 업로드에서 업로드 하나를 완전히 삭제
UPLOAD_BACKUPS_KEEP = 10


def _media_copies(conn, uid, vids) -> list:
    """이 업로드가 앱 저장소(work/media)에 둔 사본 — 원본 폴더(경로로 올린 원래 파일 · 복사하지 않고 올린 ref)는 절대 넣지 않는다"""
    from .uploads import copy_roots
    roots = copy_roots()
    paths = {r[0] for r in conn.execute("SELECT dest_path FROM upload_files WHERE upload_id=? AND dest_path IS NOT NULL", (uid,))}
    if vids:
        paths |= {r[0] for r in conn.execute(f"SELECT src_path FROM videos WHERE id IN ({_q(len(vids))}) AND src_path IS NOT NULL", vids)}
    out = []
    for s in paths:
        try:
            p = Path(s).resolve()
        except (OSError, ValueError):
            continue
        if any(root in p.parents for root in roots) and p.is_file():
            out.append(p)
    return out


def _still_used(conn, p: Path) -> bool:
    s = str(p)
    return bool(conn.execute("SELECT 1 FROM upload_files WHERE dest_path=? LIMIT 1", (s,)).fetchone() or
                conn.execute("SELECT 1 FROM videos WHERE src_path=? LIMIT 1", (s,)).fetchone())


def upload_plan(conn, uid) -> dict:
    """한 업로드 완전 삭제 미리보기 — 영상 · 조사기록(확정한 결과) · 보관소 · 이 PC 사본 크기"""
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise ValueError("업로드가 없습니다")
    vids = _video_ids(conn, [uid])
    n_obs = conn.execute(f"SELECT COUNT(*) FROM observations WHERE retracted_at IS NULL AND video_id IN ({_q(len(vids))})",
                         vids).fetchone()[0] if vids else 0
    n_conf = conn.execute(f"SELECT COUNT(*) FROM videos WHERE status='confirmed' AND id IN ({_q(len(vids))})",
                          vids).fetchone()[0] if vids else 0
    rels = _rels(conn, [uid])
    copies = _media_copies(conn, uid, vids)
    mb = (sum(_size(p) for p in rels) + sum(p.stat().st_size for p in copies if p.exists())) / 2**20
    return {"id": uid, "status": u["status"], "name": u["src_label"] or Path(u["src_root"] or "").name,
            "created_at": u["created_at"], "n_videos": u["n_videos"], "n_photos": u["n_photos"],
            "videos": len(vids), "confirmed": n_conf, "observations": n_obs, "mb": round(mb, 1)}


def _rotate_backups(tag):
    from .config import cfg
    fs = sorted((cfg.work_dir / "backups").glob(f"camtrap_*_{tag}.db"))
    for f in fs[:-UPLOAD_BACKUPS_KEEP]:
        try:
            f.unlink()
        except OSError:
            pass


def purge_upload(conn, uid, actor=None) -> dict:
    """업로드 하나를 완전히 지운다 — 그 업로드의 영상 · 박스 · 조사기록 · 보류 · 베스트 컷 · 변경 이력 · 판독 작업 · 설치 기록 ·
    업로드 기록 + 보관소 프레임 · 썸네일 · 이 PC 앱 저장소 사본(다른 업로드가 같은 것을 쓰면 남김). 사용자 원본 폴더는 그대로.
    끝난 업로드(완료 · 오류 · 중지)만 — 먼저 DB 사본(work/backups, 최근 10개)"""
    from .config import cfg
    from . import archive as A
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise ValueError("업로드가 없습니다")
    if u["status"] not in FINAL:
        raise ValueError("올리는 중 · 판독 중인 업로드는 지울 수 없습니다 — [판독 중지] 뒤 지우세요")
    from .uploads import _jobs, _jobs_lock
    with _jobs_lock:
        if uid in _jobs:
            raise ValueError("올리는 중인 업로드는 지울 수 없습니다")
    backup = _backup(str(cfg.db_path), "before_upload_delete")
    _rotate_backups("before_upload_delete")
    vids = _video_ids(conn, [uid])
    rels = _rels(conn, [uid])
    copies = _media_copies(conn, uid, vids)
    runs = ({u["run_id"]} if u["run_id"] else set()) | \
        ({r[0] for r in conn.execute(f"SELECT DISTINCT run_id FROM videos WHERE id IN ({_q(len(vids))}) AND run_id IS NOT NULL",
                                     vids)} if vids else set())
    thumbs = {r[0] for r in conn.execute(f"SELECT DISTINCT hash FROM video_thumbs WHERE video_id IN ({_q(len(vids))})", vids)} \
        if vids else set()
    n = {}
    try:
        if vids:
            vq = _q(len(vids))
            holds = [r[0] for r in conn.execute(f"SELECT id FROM hold_requests WHERE video_id IN ({vq})", vids)]
            if holds:
                conn.execute(f"DELETE FROM hold_replies WHERE hold_id IN ({_q(len(holds))})", holds)
            for t in ("observations", "detections", "video_thumbs", "hold_requests", "best_photos", "best_metrics",
                      "staged", "train_candidates", "change_log"):
                try:
                    n[t] = conn.execute(f"DELETE FROM {t} WHERE video_id IN ({vq})", vids).rowcount
                except sqlite3.OperationalError:
                    n[t] = 0
            conn.execute(f"UPDATE users SET last_video_id=NULL WHERE last_video_id IN ({vq})", vids)
            n["videos"] = conn.execute(f"DELETE FROM videos WHERE id IN ({vq})", vids).rowcount
        for t in ("infer_jobs", "camera_deployments", "upload_files", "upload_folders"):
            try:
                n[t] = conn.execute(f"DELETE FROM {t} WHERE upload_id=?", (uid,)).rowcount
            except sqlite3.OperationalError:
                n[t] = 0
        conn.execute("DELETE FROM notifications WHERE link=?", (f"#review?upload={uid}",))
        n["uploads"] = conn.execute("DELETE FROM uploads WHERE id=?", (uid,)).rowcount
        for rid in runs:
            if not conn.execute("SELECT 1 FROM videos WHERE run_id=? LIMIT 1", (rid,)).fetchone() and \
                    not conn.execute("SELECT 1 FROM uploads WHERE run_id=? LIMIT 1", (rid,)).fetchone():
                conn.execute("DELETE FROM runs WHERE id=?", (rid,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    freed = 0
    for p in rels:                                           # 보관소 프레임 폴더(이 업로드만 쓰는 것)
        freed += _size(p)
        shutil.rmtree(p, ignore_errors=True)
    fdir = cfg.frames_dir
    for rid in runs:
        d = fdir / f"run{rid}"
        if d.is_dir() and not conn.execute("SELECT 1 FROM runs WHERE id=?", (rid,)).fetchone():
            freed += _size(d)
            shutil.rmtree(d, ignore_errors=True)
    for v in vids:
        d = fdir / "clean" / f"v{v}"
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
    used = {r[0] for r in conn.execute("SELECT DISTINCT hash FROM video_thumbs")}
    for h in thumbs - used:
        f = fdir / "thumbs" / h[:2] / f"{h}.webp" if h else None
        if f and f.is_file():
            try:
                f.unlink()
            except OSError:
                pass
    freed += _drop_copies(conn, uid, copies, u)
    from .db import log
    log(conn, actor, "upload_purge", "upload", uid,
        f"업로드 {uid} 완전 삭제 · 영상 {len(vids)}편 · 조사기록 {n.get('observations', 0)}행 (DB 사본 {backup.name})")
    return {"ok": True, "deleted": uid, "videos": len(vids), "observations": n.get("observations", 0),
            "freed_mb": round(freed / 2**20, 1), "backup": backup.name}


def _drop_copies(conn, uid, copies, u) -> int:
    """앱 저장소 사본 지우기(다른 업로드 · 영상이 같은 파일을 쓰면 남김) + 이 업로드의 임시 칸(.incoming/u{id} · 끌어다 놓기 받은 칸)"""
    from .uploads import media_root, copy_roots
    freed = 0
    for p in copies:
        if _still_used(conn, p):
            continue
        try:
            freed += p.stat().st_size
            p.unlink()
        except OSError:
            pass
    roots = copy_roots()
    tmp = [media_root() / ".incoming" / f"u{uid}"]
    if (u["src_kind"] or "") == "drop" and u["src_root"]:
        tmp.append(Path(u["src_root"]))
    for d in tmp:
        try:
            rd = d.resolve()
        except (OSError, ValueError):
            continue
        if any(root in rd.parents for root in roots) and rd.is_dir():
            freed += _size(rd)
            shutil.rmtree(rd, ignore_errors=True)
    return freed


def purge_local_record(conn, uid, actor=None) -> dict:
    """프로그램(올리기 도구): 서버에서 지운 뒤 이 PC 업로드 기록 · 앱 저장소 사본을 지운다(이 PC 에는 영상 · 조사기록이 없음)"""
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise ValueError("업로드가 없습니다")
    copies = _media_copies(conn, uid, [])
    for t in ("camera_deployments", "upload_files", "upload_folders"):
        try:
            conn.execute(f"DELETE FROM {t} WHERE upload_id=?", (uid,))
        except sqlite3.OperationalError:
            pass
    conn.execute("DELETE FROM uploads WHERE id=?", (uid,))
    conn.commit()
    freed = _drop_copies(conn, uid, copies, u)
    from .db import log
    log(conn, actor, "upload_purge", "upload", uid, f"업로드 {uid} 이 PC 기록 삭제(서버 {u['server_upload_id'] or '없음'})")
    return {"ok": True, "deleted": uid, "freed_mb": round(freed / 2**20, 1)}
