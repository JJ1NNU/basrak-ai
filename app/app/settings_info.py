"""S5e: 19 설정의 읽기 전용 칸(모든 계정) — 판독 서버 · 프레임 추출 · 일괄 처리 기준 · 저장 · 촬영일시 규칙 ·
백업 · 사용자 · 프로그램 정보. 서버 경로는 관리자만 전체, 그 밖에는 마지막 이름(결정 29).
"""
from pathlib import Path

from . import __version__ as APP_VERSION
from . import codes as C
from .config import cfg

ROLE_LABEL = {"worker": "작업자", "approver": "작업자 (승인)", "admin": "관리자"}


def _name(p, admin):
    if not p:
        return None
    return str(p) if admin else Path(str(p)).name


def _timing(conn):
    """0927 #4: 최근 판독 처리 시간 — 편당 · 장당 평균(기록이 없으면 None)"""
    from .timing import summary
    s = summary(conn, 10)
    return {"n_videos": s["n_videos"], "sec_per_video": s["sec_per_video"], "sec_per_frame": s["sec_per_frame"],
            "last": [{k: x.get(k) for k in ("n_videos", "n_frames", "receive_sec", "infer_sec", "total_sec",
                                              "finished_at")} for x in s["uploads"][:3]]}


def info(conn, user) -> dict:
    admin = user["role"] == "admin"
    pipe = cfg.pipeline or {}
    # 판독 서버
    q = {r["status"]: r["c"] for r in conn.execute("SELECT status, COUNT(*) c FROM infer_jobs GROUP BY status")}
    try:
        from . import worker as WK
        wk = WK.status()
        workers = len(wk.get("workers") or {})
    except Exception:
        workers = 0
    ver = conn.execute("SELECT ai_version v FROM videos WHERE ai_version IS NOT NULL AND ai_version != ''"
                       " ORDER BY id DESC LIMIT 1").fetchone()
    # 저장
    n_arch = conn.execute("SELECT COUNT(*) c FROM videos WHERE archive_rel IS NOT NULL").fetchone()["c"]
    # 백업
    bdir = cfg.work_dir / "backups"
    backs = sorted(bdir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True) if bdir.exists() else []
    last_b = None
    if backs:
        from datetime import datetime
        last_b = {"at": datetime.fromtimestamp(backs[0].stat().st_mtime).isoformat(timespec="seconds"),
                  "name": _name(backs[0], admin), "count": len(backs)}
    users = [{"name": r["display_name"], "username": r["username"], "role": r["role"],
              "role_label": ROLE_LABEL.get(r["role"], r["role"]), "last_login": r["last_login"],
              "active": bool(r["is_active"])}
             for r in conn.execute("SELECT display_name, username, role, last_login, is_active FROM users"
                                   " ORDER BY CASE role WHEN 'admin' THEN 9 ELSE 0 END, id")]
    ksl = conn.execute("SELECT value FROM ksl_meta WHERE key='ver'").fetchone() \
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='ksl_meta'").fetchone() else None
    return {
        "server": {"mode": cfg.mode, "workers": workers, "queue": q,
                   "ai_version": ver["v"] if ver else "v1.0",
                   "hours": "서버가 운영 시간을 막지 않음", "timing": _timing(conn)},
        "frames": {"fps_sample": pipe.get("fps_sample", 1), "photo": "1프레임 영상처럼 판독",
                   "night_sat": C.NIGHT_SAT_THRESHOLD, "jpeg_q": 95},
        "batchrule": {"min_conf": C.AUTO_MIN_CONF, "include_empty": C.AUTO_INCLUDE_EMPTY,
                      "include_mammal": C.AUTO_INCLUDE_MAMMAL, "protected": "항상 제외"},
        "storage": {"archive": _name(cfg.archive_root, admin), "archived_videos": n_arch,
                    "originals": "올린 PC 에만(서버에는 프레임 · 판독 결과 · 검수 변경)"},
        "shotrule": ["MP4 · MOV 촬영 시각(creation_time)", "AVI IDIT", "사진 EXIF",
                     "없으면 파일 수정 시각 − 영상 길이"],
        "backup": last_b,
        "users": users,
        "about": {"name": "CamTrap Review", "version": APP_VERSION, "mode": cfg.mode,
                  "ui": "0924 2차 개선 통합목업", "ksl": ksl["value"] if ksl else None},
    }
