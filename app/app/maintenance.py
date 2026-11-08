"""운영 관리: 디스크 사용량, 실행 삭제, 백업."""
import shutil, sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .config import cfg
from .db import connect, now, log


def _dir_size(p: Path) -> int:
    if not p or not p.exists():
        return 0
    total = 0
    for f in p.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except Exception:
            pass
    return total


def human(n: int) -> str:
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f}{u}" if u != "B" else f"{n}B"
        n /= 1024
    return f"{n:.1f}PB"


def disk_report() -> dict:
    conn = connect()
    frames_root = cfg.frames_dir
    runs = conn.execute(
        "SELECT r.id, r.folder_path, r.started_at, r.status,"
        " (SELECT COUNT(*) FROM videos v WHERE v.run_id=r.id) nv,"
        " (SELECT COUNT(*) FROM videos v WHERE v.run_id=r.id AND v.status='confirmed') nc"
        " FROM runs r ORDER BY r.id DESC").fetchall()
    items = []
    for r in runs:
        d = frames_root / f"run{r['id']}"
        sz = _dir_size(d)
        items.append({"run_id": r["id"], "folder": r["folder_path"],
                      "started_at": r["started_at"], "status": r["status"],
                      "videos": r["nv"], "confirmed": r["nc"],
                      "bytes": sz, "size": human(sz), "has_frames": d.exists()})
    total = sum(i["bytes"] for i in items)

    try:
        du = shutil.disk_usage(cfg.work_dir)
        free, cap = du.free, du.total
    except Exception:
        free = cap = 0

    db_size = cfg.db_path.stat().st_size if cfg.db_path.exists() else 0
    return {"runs": items, "total_bytes": total, "total": human(total),
            "db_size": human(db_size),
            "disk_free": human(free), "disk_total": human(cap),
            "disk_free_pct": round(free / cap * 100) if cap else 0,
            "work_dir": str(cfg.work_dir)}


def staged_at_risk(conn, run_ids: list) -> int:
    """아직 모델에 반영되지 않은 벡터 후보 중, 해당 실행의 프레임을 참조하는 개수.

    프레임을 지우면 이 후보들은 임베딩할 원본이 사라져 영영 반영할 수 없다.
    """
    if not run_ids:
        return 0
    q = ("SELECT COUNT(*) c FROM staged s JOIN videos v ON v.id=s.video_id"
         " WHERE s.status IN ('pending','approved') AND v.run_id IN (%s)"
         % ",".join("?" * len(run_ids)))
    try:
        return conn.execute(q, list(run_ids)).fetchone()["c"]
    except Exception:
        return 0


def delete_run(run_id: int, user_id: int, keep_db=False, force=False) -> dict:
    """실행 결과 삭제 (프레임 이미지 포함)"""
    conn = connect()
    r = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if not r:
        return {"ok": False, "error": "없는 실행"}
    risk = staged_at_risk(conn, [run_id])
    if risk and not force:
        return {"ok": False, "needs_confirm": True, "staged": risk,
                "error": f"이 실행의 프레임을 쓰는 벡터 후보 {risk}건이 아직 모델에 "
                         f"반영되지 않았습니다. 지우면 반영할 수 없게 됩니다."}
    d = cfg.frames_dir / f"run{run_id}"
    freed = _dir_size(d)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    n_v = conn.execute("SELECT COUNT(*) c FROM videos WHERE run_id=?", (run_id,)).fetchone()["c"]
    if not keep_db:
        conn.execute("DELETE FROM videos WHERE run_id=?", (run_id,))
        conn.execute("DELETE FROM runs WHERE id=?", (run_id,))
    conn.commit()
    log(conn, user_id, "run_delete", "run", run_id,
        f"{r['folder_path']} | 영상 {n_v} | 확보 {human(freed)}")
    return {"ok": True, "freed": human(freed), "videos": n_v}


def cleanup_old(days: int, user_id: int, only_frames=True, force=False) -> dict:
    """오래된 실행의 프레임 이미지 정리"""
    conn = connect()
    cut = (datetime.now() - timedelta(days=days)).isoformat()
    rows = conn.execute("SELECT id, started_at FROM runs WHERE started_at < ?", (cut,)).fetchall()
    risk = staged_at_risk(conn, [r["id"] for r in rows])
    if risk and not force:
        return {"ok": False, "needs_confirm": True, "staged": risk,
                "error": f"정리 대상에 아직 반영되지 않은 벡터 후보 {risk}건이 걸려 있습니다."}
    freed, n = 0, 0
    for r in rows:
        d = cfg.frames_dir / f"run{r['id']}"
        if d.exists():
            freed += _dir_size(d)
            shutil.rmtree(d, ignore_errors=True)
            n += 1
        if not only_frames:
            conn.execute("DELETE FROM videos WHERE run_id=?", (r["id"],))
            conn.execute("DELETE FROM runs WHERE id=?", (r["id"],))
    conn.commit()
    log(conn, user_id, "cleanup", None, None,
        f"{days}일 경과 {n}건 | 확보 {human(freed)}")
    return {"ok": True, "runs": n, "freed": human(freed)}


def backup(user_id: int) -> dict:
    """DB 백업 파일 생성"""
    bdir = cfg.work_dir / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    name = f"camtrap_{datetime.now():%Y%m%d_%H%M%S}.db"
    dst = bdir / name
    src = sqlite3.connect(cfg.db_path)
    try:
        tgt = sqlite3.connect(dst)
        src.backup(tgt)      # WAL 상태에서도 안전
        tgt.close()
    finally:
        src.close()
    conn = connect()
    log(conn, user_id, "backup", None, None, str(dst))
    return {"ok": True, "path": str(dst), "size": human(dst.stat().st_size)}


def list_backups() -> list:
    bdir = cfg.work_dir / "backups"
    if not bdir.exists():
        return []
    out = []
    for f in sorted(bdir.glob("*.db"), reverse=True):
        st = f.stat()
        out.append({"name": f.name, "path": str(f), "size": human(st.st_size),
                    "created": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")})
    return out


def delete_backup(name: str, user_id: int) -> dict:
    p = cfg.work_dir / "backups" / name
    if not p.exists() or p.suffix != ".db":
        return {"ok": False, "error": "없는 백업"}
    p.unlink()
    log(connect(), user_id, "backup_delete", None, None, name)
    return {"ok": True}
