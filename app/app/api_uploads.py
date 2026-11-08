"""S3: 업로드 흐름을 끝까지 시험하는 최소 API — 업로드 생성 · 폴더 확인 · 날짜 보정 · 시작/중지/이어서.

나머지(작업 목록 · 알림 · 설치 기간 · 변경 이력 조회 등)는 S4. 응답에 서버 경로를 내보내지 않는다 —
파일은 id 와 파일 이름만, 업로드는 올린 폴더의 이름만.
입력 경로 제한: 기본 꺼짐(2026-09-22 결정). config.yaml policy.upload_restrict_roots: true 면
0831 POST /api/runs 와 같이 [설정 → 시스템]의 입력 폴더 안만 허용한다.
"""
import io, json, re
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, File, Form, UploadFile
from pydantic import BaseModel

from .auth import current_user
from .config import cfg
from .db import connect
from . import codes as C
from . import uploads as U

router = APIRouter()


def _conn():
    return connect()


def _err(e):
    if isinstance(e, NotImplementedError):
        return HTTPException(400, "이 변경은 아직 되돌릴 수 없습니다(S4)")
    return HTTPException(409 if "진행 중" in str(e) else 400, str(e))


def _restricted() -> bool:
    v = (cfg.policy or {}).get("upload_restrict_roots")
    return C.UPLOAD_RESTRICT_ROOTS if v is None else bool(v)


# ---------------------------------------------------------------- 화면용 값
def _users(conn):
    return {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}


def _cam_names(conn):
    return {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}


def view_folder(conn, f, names=None, fnames=None):
    names = names or _cam_names(conn)
    cj = json.loads(f["check_json"] or "{}")
    if fnames is None:
        fnames = {r["id"]: r["filename"] for r in conn.execute(
            "SELECT id, filename FROM upload_files WHERE folder_id=?", (f["id"],))}
    issues = []
    for i in cj.get("issues") or []:
        issues.append({k: i[k] for k in ("code", "level", "n", "msg")} | {"suggest": i.get("suggest")} |
                      {"files": [{"id": x, "filename": fnames.get(x)} for x in (i.get("file_ids") or [])[:50]]})
    dep = cj.get("deploy") or {}
    m = cj.get("match") or {}
    return {"id": f["id"], "folder_name": f["folder_name"], "sources": cj.get("sources") or [],
            "rounds": cj.get("rounds") or [], "camera_id": f["camera_id"],
            "camera": names.get(f["camera_id"]), "match": m.get("how"),
            "suggestions": m.get("suggestions") or [], "name_fixed": bool(f["name_fixed"]),
            "n_videos": f["n_videos"], "n_photos": f["n_photos"],
            "shot_min": f["shot_min"], "shot_max": f["shot_max"], "daily": cj.get("daily") or {},
            "issues": issues, "level": cj.get("level"), "can_confirm": cj.get("can_confirm", True),
            "deploy": {"installed": dep.get("installed"), "retrieved": dep.get("retrieved"),
                       "auto": not dep.get("edited"), "confirmed": bool(dep.get("confirmed")),
                       "notes": [{k: n[k] for k in ("code", "n", "msg")} for n in dep.get("notes") or []]},
            "offset_sec": f["offset_sec"] or 0, "confirmed": bool(f["confirmed_at"]),
            "confirmed_at": f["confirmed_at"], "status": f["status"], "ends": _ends(conn, f)}


def _ends(conn, f):
    """S5b: 메타데이터상 가장 이른 · 늦은 영상 두 편(03-1 · 04 에서 첫 프레임을 보고 찍힌 시각을 입력).
    순서 = 원래 촬영 시각(shot_at0) → 파일 이름. shot_at 은 지금 보정을 반영한 값"""
    rows = U._ordered_files(conn, f["id"])
    if not rows:
        return None

    def one(r):
        d, src = U._eff(dict(r), f["offset_sec"])
        return {"id": r["id"], "filename": r["filename"], "media_kind": r["media_kind"],
                "shot_at": U._iso(d), "shot_at_original": r["shot_at0"], "shot_src": src}
    return {"first": one(rows[0]), "last": one(rows[-1]) if len(rows) > 1 else None}


def upload_progress(conn, uid) -> dict:
    """S5b: 업로드 진행 칸(W-20) — 전송 n/N · 용량, 판독 n/N, 판독 대기 순서.
    전송 대상 = 올리기 시작한 폴더(확인 대기 · 취소 폴더 제외)의 파일"""
    r = conn.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(uf.size),0) b,"
        " SUM(uf.status!='pending') nd, COALESCE(SUM(CASE WHEN uf.status!='pending' THEN uf.size END),0) bd,"
        " SUM(uf.status='done') inf, SUM((uf.status='copied' AND uf.stored_name IS NOT NULL AND uf.video_id IS NULL)"
        " OR uf.status IN ('received','extracting')) todo"          # 0928(12:11): 서버가 원본에서 프레임을 뽑는 중도 판독할 편
        " FROM upload_files uf JOIN upload_folders f ON f.id=uf.folder_id"
        " WHERE uf.upload_id=? AND f.status IN ('transferring','uploaded') AND uf.status!='canceled'",
        (uid,)).fetchone()
    u = conn.execute("SELECT status, src_kind, n_expected, ai_spv, wait_at FROM uploads WHERE id=?", (uid,)).fetchone()
    pos = None
    if u and u["status"] == "queued":
        pos = conn.execute("SELECT COUNT(*) c FROM uploads WHERE status='queued' AND id<=?", (uid,)).fetchone()["c"]
    wait_pos = None
    if u and u["status"] == "waiting":        # 0927b: 업로드 대기 차례(1 = 다음)
        wait_pos = conn.execute("SELECT COUNT(*) c FROM uploads WHERE status='waiting' AND (COALESCE(wait_at,'') < ?"
                                " OR (COALESCE(wait_at,'') = ? AND id <= ?))",
                                (u["wait_at"] or "", u["wait_at"] or "", uid)).fetchone()["c"]
    # 0928(사용자 #13): 영상 · 사진을 나눠서(업로드 진행 칸 「영상 n / N · 사진 n / N」)
    k = conn.execute(
        "SELECT COALESCE(uf.media_kind,'video')='photo' ph, COUNT(*) n, SUM(uf.status!='pending') nd, SUM(uf.status='done') inf,"
        " SUM((uf.status='copied' AND uf.stored_name IS NOT NULL AND uf.video_id IS NULL) OR uf.status IN ('received','extracting')) todo"
        " FROM upload_files uf JOIN upload_folders f ON f.id=uf.folder_id"
        " WHERE uf.upload_id=? AND f.status IN ('transferring','uploaded') AND uf.status!='canceled'"
        " GROUP BY COALESCE(uf.media_kind,'video')='photo'", (uid,)).fetchall()
    kinds = {("photo" if x["ph"] else "video"): x for x in k}
    split = {f"{m}_{w}": (kinds[m][c] or 0) if m in kinds else 0
             for m in ("video", "photo") for w, c in (("total", "n"), ("done", "nd"), ("inf", "inf"), ("todo", "todo"))}
    n_tx = r["n"] or 0
    if u and u["src_kind"] == "agent":      # C1: 올리기 도구 — 보내겠다고 한 수가 전체, 판독 대기는 판독 줄 순서
        n_tx = max(n_tx, u["n_expected"] or 0)
        from .worker import queue_pos
        pos = queue_pos(conn, uid)
    inf = r["inf"] or 0
    from .config import cfg
    from .timing import spv
    bd_live = 0
    if u and u["src_kind"] == "agent" and cfg.is_server:     # 0928(13:16): 원본을 받는 중인 편은 받은 만큼도(조각마다)
        for x in conn.execute("SELECT archive_rel, orig_name FROM upload_files WHERE upload_id=? AND status='pending'"
                              " AND orig_name IS NOT NULL", (uid,)).fetchall():
            try:
                bd_live += _orig_part_path(x).stat().st_size
            except (OSError, ValueError):
                pass
    # 0927 #2: 「AI 판독 예상」 = 편당 판독 초 × 남은 편수 — 서버(판독하는 곳)의 최근 판독 기록, 올리기 도구는 서버가 알려 준 값
    ai_spv = (u["ai_spv"] if u and u["ai_spv"] else None) if cfg.is_agent else spv(conn)
    return {"ai_spv": ai_spv or spv(conn),
            "tx_done": r["nd"] or 0, "tx_total": n_tx, "bytes_done": (r["bd"] or 0) + bd_live, "bytes_total": r["b"] or 0,
            "infer_done": inf, "infer_total": inf + (r["todo"] or 0), "queue_pos": pos, "wait_pos": wait_pos,
            "tx": {"videos": [split["video_done"], split["video_total"]], "photos": [split["photo_done"], split["photo_total"]]},
            "infer": {"videos": [split["video_inf"], split["video_inf"] + split["video_todo"]],
                      "photos": [split["photo_inf"], split["photo_inf"] + split["photo_todo"]]},
            "pending_folders": conn.execute("SELECT COUNT(*) c FROM upload_folders WHERE upload_id=?"
                                            " AND status IN ('pending_check','confirmed')", (uid,)).fetchone()["c"],
            "send": _send_progress(conn, uid, u) if cfg.is_agent else None}


def _orig_part_path(x):
    from . import archive as A
    return A.abs_dir(x["archive_rel"]) / (x["orig_name"] + ".part")


def _send_progress(conn, uid, u):
    """0928(사용자 13:16 「업로드 진행 현황 표시가 어긋남」): 프로그램(올리기 도구) — 서버로 보낸 편 · 바이트(보내는 중인 편은 받은 만큼).
    전에는 이 PC 에서 준비(해시 · 사본)가 끝나면 「전송」을 끝으로 보고, 서버로 보내는 몇 시간 동안 「AI 판독 중」으로 보였다"""
    if not u or u["status"] not in ("queued", "inferring", "stopped", "done", "error"):
        return None
    rows = conn.execute(
        "SELECT COALESCE(uf.media_kind,'video')='photo' ph, COUNT(*) n, COALESCE(SUM(uf.size),0) b,"
        " SUM(uf.sent_at IS NOT NULL OR uf.status IN ('dup','failed','done')) nd,"
        " COALESCE(SUM(CASE WHEN uf.sent_at IS NOT NULL OR uf.status IN ('dup','failed','done') THEN uf.size END),0) bd"
        " FROM upload_files uf JOIN upload_folders f ON f.id=uf.folder_id"
        " WHERE uf.upload_id=? AND f.status IN ('transferring','uploaded') AND uf.status!='canceled'"
        " GROUP BY COALESCE(uf.media_kind,'video')='photo'", (uid,)).fetchall()
    k = {("photo" if x["ph"] else "video"): x for x in rows}
    g = lambda m, c: (k[m][c] or 0) if m in k else 0
    live = 0
    try:
        from .agent import sender
        live = sender.live_bytes(uid)
    except Exception:
        pass
    tot = g("video", "n") + g("photo", "n")
    bt = g("video", "b") + g("photo", "b")
    return {"done": g("video", "nd") + g("photo", "nd"), "total": tot,
            "bytes_done": min(bt, g("video", "bd") + g("photo", "bd") + live), "bytes_total": bt,
            "videos": [g("video", "nd"), g("video", "n")], "photos": [g("photo", "nd"), g("photo", "n")]}


def view_upload(conn, uid, detail=True):
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise HTTPException(404, "업로드가 없습니다")
    names = _cam_names(conn)
    st = {r["status"]: r["c"] for r in conn.execute(
        "SELECT status, COUNT(*) c FROM upload_files WHERE upload_id=? GROUP BY status", (uid,))}
    tx_total = sum(v for k, v in st.items() if k not in ("canceled",))
    out = {"id": u["id"], "created_at": u["created_at"], "created_by": _users(conn).get(u["created_by"]),
           "name": u["src_label"] or Path(u["src_root"] or "").name, "status": u["status"],
           "source": u["src_kind"] if u["src_kind"] in ("drop", "agent") else "path",   # C1: agent = 올리기 도구
           "message": u["message"] if u["status"] in ("error", "stopped", "inferring") else None,   # 0928 #18: 판독 중 = 「다시 연결하는 중」
           "storage_mode": u["storage_mode"], "run_id": u["run_id"],
           "cameras": [names.get(c) for c in json.loads(u["cameras_json"] or "[]")],
           "n_videos": u["n_videos"], "n_photos": u["n_photos"], "n_done": u["n_done"],
           "n_failed": u["n_failed"], "n_dup": st.get("dup", 0),
           "files": {"total": tx_total, **st}, "finished_at": u["finished_at"],
           "started_at": u["started_at"], "uploaded_at": u["uploaded_at"],        # 0927 #3: 업로드 시작 · 업로드 완료
           "organize": bool(u["organize"]),                                         # 0927 #21: 원본 자동 정리
           # 0927b #12: 사용자 원본 폴더(모르면 null). 경로는 이 PC 프로그램(mode agent — 그 사람 PC 경로)에서만 내보낸다 —
           # 서버 · 한 PC 모드는 서버 경로라 결정 30(응답에 서버 경로 금지)에 따라 있다 · 없다(orig_known)만
           "orig_root": (u["orig_root"] if "orig_root" in u.keys() else None) if cfg.is_agent else None,
           "orig_known": bool(u["orig_root"]) if "orig_root" in u.keys() else False,
           # 0928(04:51): 폴더 여러 개를 한 업로드로 — 원본 정리 뿌리가 폴더마다(이 PC 프로그램에서만)
           "orig_roots": [r["org_root"] for r in conn.execute(
               "SELECT DISTINCT org_root FROM upload_files WHERE upload_id=? AND org_root IS NOT NULL ORDER BY org_root",
               (uid,))] if cfg.is_agent else [],
           "n_organized": conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND org_sig IS NOT NULL",
                                       (uid,)).fetchone()["c"] if u["organize"] else 0,
           "server_upload_id": u["server_upload_id"] if "server_upload_id" in u.keys() else None}   # C2: 올리기 도구
    if u["run_id"]:
        from . import rules
        out["review"] = rules.count(conn, "upload_id=?", (uid,))
    # S4: 최근 업로드 표(W-41) — 카메라 표기 「평두메4~6」
    from .ledger import cam_label
    out["camera_label"] = cam_label(out["cameras"])
    out["progress"] = upload_progress(conn, uid)        # S5b
    if detail:
        folders = conn.execute("SELECT * FROM upload_folders WHERE upload_id=? ORDER BY id", (uid,)).fetchall()
        out["folders"] = [view_folder(conn, f, names) for f in folders]
        out["confirmed"] = sum(1 for f in folders if f["confirmed_at"])
        out["deploy_confirmed"] = all(v["deploy"]["confirmed"] for v in out["folders"]
                                      if v["status"] in ("pending_check", "confirmed")) if out["folders"] else False
        out["failed"] = [{"id": r["id"], "filename": r["filename"], "error": r["error"]} for r in conn.execute(
            "SELECT id, filename, error FROM upload_files WHERE upload_id=? AND status='failed'", (uid,))]
    if u["src_kind"] == "drop" and u["status"] == "pending_check":
        # 0928(사용자 12:04): 날짜 확인을 먼저 한 끌어다 놓기 — 아직 받지 않은 파일 수 · 다 받은 뒤 확인했는가
        from . import drop
        p = drop.pending(conn, uid)
        if p is not None:
            out["drop_pending"], out["drop_filled"] = len(p["files"]), p["filled"]
    return out


# ---------------------------------------------------------------- 요청
class UploadNew(BaseModel):
    path: str = ""
    paths: List[str] = []              # 0928(사용자 04:51): 폴더 여러 개(같은 폴더 안에 나란히) → 한 업로드


@router.post("/api/uploads")
def create_upload(body: UploadNew, user=Depends(current_user)):
    ps = []
    for x in ([body.path] if body.path else []) + list(body.paths or []):
        x = (x or "").strip()
        if x and x not in ps:
            ps.append(x)
    if not ps or not all(Path(p).is_dir() for p in ps):
        raise HTTPException(400, "폴더가 없습니다")
    if _restricted():
        from .api import _root_of
        if not all(_root_of(p) for p in ps):
            raise HTTPException(403, "허용되지 않은 폴더입니다. [설정 → 시스템]에서 지정한 영상 폴더만 올릴 수 있습니다.")
    root, only = ps[0], None
    if len(ps) > 1:
        pp = sorted((Path(p) for p in ps), key=lambda x: x.name.lower())
        parents = {str(x.parent).rstrip("\\/").lower() for x in pp}
        if len(parents) != 1 or any(x.parent == x for x in pp):
            raise HTTPException(400, "같은 폴더 안에 나란히 있는 폴더만 한 번에 올릴 수 있습니다")
        root, only = str(pp[0].parent), [x.name for x in pp]
    conn = _conn()
    uid = U.create_upload(conn, root, user["id"], only=only)
    v = view_upload(conn, uid)
    if not v["folders"]:
        conn.execute("DELETE FROM uploads WHERE id=?", (uid,))
        conn.commit()
        raise HTTPException(400, "영상 · 사진 파일이 없습니다")
    return v


@router.get("/api/uploads/{uid}/dups")
def upload_dups(uid: int, user=Depends(current_user)):
    """0928(사용자 01:20): 올리기 전에 — 이미 올린 적이 있는 파일(이름 · 크기가 같음, 이 PC 기록 + 서버 기록)을 폴더마다"""
    conn = _conn()
    if not conn.execute("SELECT 1 FROM uploads WHERE id=?", (uid,)).fetchone():
        raise HTTPException(404, "업로드가 없습니다")
    return U.dup_report(conn, uid)


class OriginBody(BaseModel):
    path: str                          # 사람이 고른 원본 폴더(이 PC)


@router.post("/api/uploads/{uid}/origin")
def upload_origin(uid: int, body: OriginBody, user=Depends(current_user)):
    """0927b(사용자 17:54 #12): 끌어다 놓은 업로드의 원본 폴더 — 원본 정리가 그 폴더의 원본을 옮긴다.
    받은 파일과 상대 경로 · 크기가 같은 원본만. 반환 {matched, total, root}
    서버 모드는 없음(404) — 원본은 올린 PC 에 있고, 서버에서는 서버 폴더를 뒤지게 되므로(원본 폴더 고르기는 프로그램에서만)"""
    if cfg.is_server:
        raise HTTPException(404, "Not Found")
    try:
        return U.set_origin(_conn(), uid, body.path)
    except U.UploadError as e:
        raise _err(e)


@router.get("/api/uploads")
def list_uploads(limit: int = 20, active: int = 0, offset: int = 0, user=Depends(current_user)):
    """최근 업로드. active=1(0927b) = 끝나지 않은 업로드(확인 대기 · 업로드 대기 · 올리는 중 · 판독 중 · 0928 10:21 판독 중지)도
    모두 — 작업 화면 진행 칸 · 대기 중인 작업([이어서 판독]).
    0928(사용자 01:48): 최근 업로드 [더보기] = 모든 업로드 기록(limit 최대 1000 · offset)"""
    conn = _conn()
    limit = min(max(int(limit or 20), 1), 1000)
    ids = [r["id"] for r in conn.execute("SELECT id FROM uploads ORDER BY id DESC LIMIT ? OFFSET ?", (limit, max(int(offset or 0), 0)))]
    if active:
        more = [r["id"] for r in conn.execute("SELECT id FROM uploads WHERE status IN ('pending_check','waiting',"
                                              "'transferring','organizing','queued','inferring','stopped') ORDER BY id DESC")]
        ids = sorted(set(ids) | set(more), reverse=True)
    return [view_upload(conn, i, detail=False) for i in ids]


@router.get("/api/uploads/sites")
def upload_sites(request: Request, user=Depends(current_user)):
    """03-1 카메라 고르기 목록 — 이 PC 의 카메라(site_master). 올리기 도구는 서버 목록을 먼저 다시 받아 맞춘다
    (0927: /api/master/* 는 서버로 중계되므로, 업로드에 쓰는 이 PC 번호는 여기서)"""
    conn = _conn()
    if cfg.is_agent:
        from .agent import link
        tok = conn.execute("SELECT server_token FROM sessions WHERE token=?",
                           (request.cookies.get("token") or request.headers.get("X-Token"),)).fetchone()
        try:
            if tok and tok["server_token"]:
                link.sync_cameras(conn, tok["server_token"])
        except Exception:
            pass                                  # 서버에 못 닿으면 지난번 목록
    return [dict(r) for r in conn.execute("SELECT id, folder_name, site_code, site_type, is_active FROM site_master"
                                          " ORDER BY folder_name")]


@router.get("/api/uploads/{uid}")
def get_upload(uid: int, user=Depends(current_user)):
    return view_upload(_conn(), uid)


@router.get("/api/uploads/{uid}/result")
def upload_result(uid: int, user=Depends(current_user)):
    """S5a: 판독 완료 알림(N-11 · 04-1) 요약 — 종별 영상 수 · 빈영상/동물 · 자동 처리 가능"""
    from . import lists
    d = lists.upload_result(_conn(), uid)
    if d is None:
        raise HTTPException(404, "업로드가 없습니다")
    return d


def _folder(conn, uid, fid):
    f = conn.execute("SELECT * FROM upload_folders WHERE id=? AND upload_id=?", (fid, uid)).fetchone()
    if not f:
        raise HTTPException(404, "폴더가 없습니다")
    return f


@router.get("/api/uploads/{uid}/folders/{fid}/files")
def folder_files(uid: int, fid: int, user=Depends(current_user)):
    conn = _conn()
    f = _folder(conn, uid, fid)
    out = []
    for r in conn.execute("SELECT * FROM upload_files WHERE folder_id=? ORDER BY shot_at0, filename", (fid,)):
        d, src = U._eff(dict(r), f["offset_sec"])
        out.append({"id": r["id"], "filename": r["filename"], "media_kind": r["media_kind"],
                    "shot_at": U._iso(d), "shot_src": src, "shot_at_original": r["shot_at0"],
                    "offset_sec": (f["offset_sec"] or 0) + (r["shot_offset"] or 0),
                    "status": r["status"], "stored_name": r["stored_name"], "video_id": r["video_id"],
                    "error": r["error"]})
    return out


class FolderPatch(BaseModel):
    camera_id: Optional[int] = None
    confirm: Optional[bool] = None


@router.patch("/api/uploads/{uid}/folders/{fid}")
def patch_folder(uid: int, fid: int, body: FolderPatch, user=Depends(current_user)):
    conn = _conn()
    _folder(conn, uid, fid)
    try:
        nid = U.set_folder(conn, fid, user["id"], camera_id=body.camera_id, confirm=body.confirm)
    except U.UploadError as e:
        raise _err(e)
    return view_folder(conn, conn.execute("SELECT * FROM upload_folders WHERE id=?", (nid,)).fetchone())


class OffsetBody(BaseModel):
    true_at: Optional[str] = None      # 썸네일에 찍힌 시각 「2026-09-14T06:32:10」(제안 적용이면 비움)
    use_suggest: bool = False          # 점검 결과의 자동 보정 제안을 그대로 적용(issue 필요)
    file_id: Optional[int] = None      # 기준 파일(없으면 가장 이른 파일)
    file_ids: Optional[List[int]] = None   # 있으면 이 파일들만(일부만 튐)
    issue: Optional[str] = None        # 점검 결과 코드 — 그 묶음의 파일들만(예: order_break · clock_reset)


@router.post("/api/uploads/{uid}/folders/{fid}/offset")
def folder_offset(uid: int, fid: int, body: OffsetBody, user=Depends(current_user)):
    conn = _conn()
    _folder(conn, uid, fid)
    try:
        return U.apply_offset(conn, fid, user["id"], body.true_at, body.file_id, body.file_ids, body.issue,
                              body.use_suggest)
    except U.UploadError as e:
        raise _err(e)


class TwoPointBody(BaseModel):
    first_at: str                      # 첫 영상(메타데이터상 가장 이른) 첫 프레임에 찍힌 시각 「2026-08-01T06:12」
    last_at: Optional[str] = None      # 마지막 영상 — 한 편뿐이면 비움


@router.post("/api/uploads/{uid}/folders/{fid}/two-point")
def folder_two_point(uid: int, fid: int, body: TwoPointBody, user=Depends(current_user)):
    """S5b(W-35 · W-36): 첫 · 마지막 영상 두 시각으로 폴더 전체 보정 — 사이 영상은 메타데이터 간격 비율대로.
    응답은 …/offset 과 같은 형식. 되돌리기 = POST /api/changes/{change_id}/undo"""
    conn = _conn()
    _folder(conn, uid, fid)
    try:
        return U.apply_two_point(conn, fid, user["id"], body.first_at, body.last_at)
    except U.UploadError as e:
        raise _err(e)


class FitBody(BaseModel):
    folder_ids: Optional[List[int]] = None     # 없으면 모든 폴더


@router.post("/api/uploads/{uid}/fit-period")
def upload_fit_period(uid: int, body: FitBody, user=Depends(current_user)):
    """0928(사용자 05:08): 04(2 / 2) — 03-1(1 / 2)에서 넣은 설치 기간에 맞게 기간 밖 영상을 옮김(물어보고 [조정]일 때).
    되돌리기 = POST /api/changes/{change_id}/undo(폴더 여러 개 한 번에)"""
    conn = _conn()
    if not conn.execute("SELECT 1 FROM uploads WHERE id=?", (uid,)).fetchone():
        raise HTTPException(404, "업로드가 없습니다")
    try:
        return U.fit_period(conn, uid, user["id"], body.folder_ids)
    except U.UploadError as e:
        raise _err(e)


@router.get("/api/uploads/{uid}/folders/{fid}/odd")
def folder_odd(uid: int, fid: int, user=Depends(current_user)):
    """0928(사용자 05:08): 영상별 직접 입력 — 설치 기간 밖(이었던) 영상 목록. 고치기 = …/offset {true_at, file_id, file_ids:[id]}"""
    conn = _conn()
    _folder(conn, uid, fid)
    try:
        return U.odd_files(conn, fid)
    except U.UploadError as e:
        raise _err(e)


class DeployBody(BaseModel):
    installed_at: str                  # 달력에서 고른 설치일 「2026-08-01」
    retrieved_at: str                  # 수거일
    apply_all: bool = False            # N-15 「모든 폴더에 똑같이 적용할까요?」에 [예]
    read_first: Optional[str] = None   # S5b: 첫 영상 첫 프레임에 찍힌 시각(03-1) — [다음] 때 다르면 폴더 전체 보정
    read_last: Optional[str] = None    # S5b: 마지막 영상 첫 프레임에 찍힌 시각


@router.patch("/api/uploads/{uid}/folders/{fid}/deploy")
def set_deploy(uid: int, fid: int, body: DeployBody, user=Depends(current_user)):
    """설치 기간 확인 창(03-1)에서 한 폴더(또는 모든 폴더)의 설치 기간을 정한다(W-42)"""
    conn = _conn()
    _folder(conn, uid, fid)
    try:
        read = None
        if body.read_first is not None or body.read_last is not None:
            read = {"first": body.read_first, "last": body.read_last}
        U.set_deploy(conn, uid, fid, body.installed_at, body.retrieved_at, body.apply_all, read)
    except U.UploadError as e:
        raise _err(e)
    return view_upload(conn, uid)


@router.post("/api/uploads/{uid}/deploy")
def confirm_deploy(uid: int, user=Depends(current_user)):
    """03-1 [다음] — 모든 폴더의 설치 기간이 채워져 있어야 한다(W-44)"""
    conn = _conn()
    try:
        U.confirm_deploy(conn, uid, user["id"])
    except U.UploadError as e:
        raise _err(e)
    return view_upload(conn, uid)


class ShotBody(BaseModel):
    shot_at: str                       # 「2026-09-14T06:32:10」


@router.patch("/api/videos/{vid}/shot")
def video_shot(vid: int, body: ShotBody, user=Depends(current_user)):
    """판독 뒤 영상 한 편의 촬영일시 수정(개별 검수 05). 되돌리기 = POST /api/changes/{change_id}/undo"""
    try:
        return U.set_video_shot(_conn(), vid, user["id"], body.shot_at)
    except U.UploadError as e:
        raise _err(e)


@router.post("/api/changes/{cid}/undo")
def undo_change(cid: int, user=Depends(current_user)):
    """변경 이력 한 줄(= 그 동작 묶음) 되돌리기. S3 의 날짜 보정(shot)에 더해 S4 는
    검수 판정(video) · 사후 확인 · 보류 · 박스 · 베스트 컷까지(app/changes.py)"""
    from . import changes as CH
    try:
        return CH.undo_group(_conn(), cid, user)
    except CH.UndoError as e:
        raise HTTPException(e.status, {"message": str(e), **e.detail} if e.detail else str(e))


@router.get("/api/uploads/{uid}/files/{file_id}/thumb")
def file_thumb(uid: int, file_id: int, user=Depends(current_user)):
    """날짜를 보고 입력하기 위한 첫 프레임(원래 자리, 올린 뒤에는 앱 저장소 복사본)"""
    conn = _conn()
    r = conn.execute("SELECT uf.*, u.src_root FROM upload_files uf JOIN uploads u ON u.id=uf.upload_id"
                     " WHERE uf.id=? AND uf.upload_id=?", (file_id, uid)).fetchone()
    if not r:
        raise HTTPException(404, "파일이 없습니다")
    src = Path(r["dest_path"]) if r["dest_path"] and Path(r["dest_path"]).exists() \
        else Path(r["src_root"]) / r["rel_path"]
    from .thumbs import _grab
    try:
        bgr = _grab(src, 0, 1) if src.exists() else None
    except Exception:
        bgr = None
    if bgr is None:
        raise HTTPException(404, "이미지를 만들 수 없습니다")
    from PIL import Image
    im = Image.fromarray(bgr[:, :, ::-1])
    im.thumbnail((1280, 720))            # 화면에 찍힌 시각 글자를 읽을 수 있는 크기
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


class StartBody(BaseModel):
    cancel_rest: bool = False           # 확인 안 한 폴더를 취소(기본은 창에 남김)
    split_rest: bool = False            # S5b: 확인 안 한 폴더를 새 업로드(확인 대기)로 떼어 냄 → rest_upload_id
    organize: bool | None = None        # 0927 #21: 원본 자동 정리(올릴 때 물음). None = 바꾸지 않음
    no_copy: bool = False               # 0928 #18: 이 PC 공간이 모자랄 때 — 원본을 복사하지 않고 원본 폴더에서 바로 올림


@router.post("/api/uploads/{uid}/start")
def start_upload(uid: int, body: StartBody = StartBody(), user=Depends(current_user)):
    conn0 = _conn()
    if conn0.execute("SELECT 1 FROM uploads WHERE id=? AND src_kind='drop' AND status='pending_check'", (uid,)).fetchone():
        from . import drop
        p = drop.pending(conn0, uid)
        if p and p["files"]:                # 0928(12:04): 날짜 확인 뒤에 받을 파일이 남음 — 빈 자리 파일을 올리지 않는다
            raise HTTPException(409, {"code": "drop_pending", "n": len(p["files"]),
                                      "message": f"끌어다 놓은 파일을 아직 다 받지 않았습니다({len(p['files'])}개 남음)"})
    try:
        r = U.start(_conn(), uid, user["id"], cancel_rest=body.cancel_rest, split_rest=body.split_rest,
                    organize=body.organize, no_copy=body.no_copy)
    except U.SpaceError as e:              # 0928 #18: 공간 부족 — 화면이 「복사하지 않고 올리기」를 묻는다(409 detail)
        raise HTTPException(409, {"code": "space", "message": str(e), "need": e.need, "free": e.free, "can_ref": e.can_ref})
    except U.UploadError as e:
        raise _err(e)
    return {"status": "transferring", **r}          # 0927b: 다른 업로드를 올리는 중이면 status = waiting(업로드 대기)


class OpenOrig(BaseModel):
    video_id: Optional[int] = None         # 한 PC 모드 영상 번호(올리기 도구는 서버 번호라 쓰지 않음)
    file_hash: Optional[str] = None        # 영상 내용 해시(영상 상세 응답 file_hash) — 이 PC 업로드 기록에서 찾는다


@router.post("/api/uploads/open-original")
def open_original(body: OpenOrig, request: Request, user=Depends(current_user)):
    """0927b(사용자 17:54): 05 개별 검수 [원본 영상 보기] — 이 PC 에 있는 원본 영상 파일을 윈도우 기본 동영상 프로그램으로 연다.
    올리기 도구(프로그램)에서는 이 PC 경로(/api/uploads*). 서버(8010)에는 원본이 없다. 이 PC 에서 연 화면만(다른 PC 에 창이 뜨지 않게).
    응답 {ok, opened, name} — 경로는 내보내지 않는다(파일 이름만)"""
    if cfg.is_server:
        raise HTTPException(409, "원본 영상은 올린 PC 에만 있습니다 — 올린 PC 의 CamTrap 프로그램에서 여세요")
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(403, "원본 영상은 이 PC 에서만 열 수 있습니다")
    conn = _conn()
    p = U.original_path(conn, body.file_hash, body.video_id)
    where = "이 PC"
    if not p and cfg.is_agent and body.video_id:
        p = _server_original(conn, user, int(body.video_id))      # 0928(12:11): 서버 보관소 원본을 받아 연다
        where = "서버"
    if not p:
        raise HTTPException(404, "이 PC 에서 원본 영상을 찾지 못했습니다 — 다른 PC 에서 올렸거나 원본 파일을 옮기거나 지웠습니다")
    try:
        opened = U.open_file(p)
    except OSError as e:
        raise HTTPException(500, f"원본 영상을 열지 못했습니다: {e}")
    return {"ok": True, "opened": opened, "name": p.name if where == "이 PC" else p.name.split("_", 1)[-1], "where": where}


@router.get("/api/uploads/original-file/{vid}")
def original_file(vid: int, request: Request, h: str = "", user=Depends(current_user)):
    """0929(사용자 02:54 「베스트 컷은 원본 영상으로」): 프로그램 · 한 PC 모드 — 이 PC 의 원본(없으면 서버 원본을 받아 둔 것)을
    화면(<video>)으로 흘려 보냄(Range). 서버 모드는 GET /api/videos/{id}/original. 이 PC 에서 연 화면만. h = 영상 내용 해시"""
    if cfg.is_server:
        raise HTTPException(409, "서버 화면은 /api/videos/{id}/original 을 씁니다")
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(403, "원본 영상은 이 PC 에서만 열 수 있습니다")
    conn = _conn()
    p = U.original_path(conn, h or None, vid)
    if not p and cfg.is_agent:
        p = _server_original(conn, user, int(vid))
    if not p:
        raise HTTPException(404, "원본 영상을 찾지 못했습니다")
    from .api_ingest import range_response
    return range_response(p, p.name.split("_", 1)[-1] if p.parent.name == "orig_cache" else p.name, request)


ORIG_CACHE_DAYS = 3


def _server_original(conn, user, vid):
    """올리기 도구: 이 PC 에 원본이 없으면 서버 보관소 원본(0928 12:11 — 원본을 서버에 둔 뒤 올린 영상)을 받아 둔다
    (work/orig_cache/<영상 번호>_<파일 이름>, 사흘 지난 것은 지움). 서버에도 없으면 None"""
    import time as _t
    from .agent import link
    from .agent.client import ServerRejected
    from .inference.remote import ServerUnavailable
    tok = link.server_token(conn, user["id"])
    if not tok:
        return None
    c = link.client(tok)
    try:
        info = c.get(f"/api/videos/{vid}/original?check=1", retry=False)
    except ServerRejected:
        return None
    except ServerUnavailable as e:
        raise HTTPException(503, f"서버에 연결할 수 없어 원본 영상을 받지 못했습니다: {e}")
    d = cfg.work_dir / "orig_cache"
    d.mkdir(parents=True, exist_ok=True)
    for x in d.iterdir():
        try:
            if _t.time() - x.stat().st_mtime > ORIG_CACHE_DAYS * 86400:
                x.unlink()
        except OSError:
            pass
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(info.get("name") or "영상"))[:120]
    dst = d / f"{vid}_{name}"
    if dst.is_file() and dst.stat().st_size == info.get("size"):
        return dst
    try:
        c.download(f"/api/videos/{vid}/original", dst)
    except ServerRejected:
        return None
    except ServerUnavailable as e:
        raise HTTPException(503, f"서버에서 원본 영상을 받지 못했습니다: {e}")
    return dst


@router.post("/api/uploads/{uid}/cancel-wait")
def cancel_wait(uid: int, user=Depends(current_user)):
    """0927b: 업로드 대기 취소 — 올리기 전(확인 대기)으로 되돌린다. 올린 사람 또는 승인자 이상"""
    conn = _conn()
    u = conn.execute("SELECT created_by FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise HTTPException(404, "업로드가 없습니다")
    from .auth import ROLE_LEVEL
    if u["created_by"] != user["id"] and ROLE_LEVEL.get(user["role"], 0) < ROLE_LEVEL["approver"]:
        raise HTTPException(403, "다른 계정이 올린 업로드는 승인 권한이 있는 계정만 취소할 수 있습니다")
    try:
        return U.cancel_wait(conn, uid)
    except U.UploadError as e:
        raise _err(e)


@router.post("/api/uploads/{uid}/stop")
def stop_upload(uid: int, user=Depends(current_user)):
    try:
        return U.stop(_conn(), uid)
    except U.UploadError as e:
        raise _err(e)


@router.post("/api/uploads/{uid}/resume")
def resume_upload(uid: int, user=Depends(current_user)):
    try:
        return U.resume(_conn(), uid)
    except U.UploadError as e:
        raise _err(e)


@router.delete("/api/uploads/{uid}")
def delete_upload(uid: int, user=Depends(current_user)):
    """S5b: 확인 대기 업로드 지우기 — 올리기 전(pending_check)만. 올린 사람 또는 승인자 이상.
    끌어다 놓은 업로드는 앱이 받아 둔 파일도 지우고, 경로로 올린 원래 폴더는 그대로 둔다.
    응답 {ok, deleted, folders, files, removed_files}"""
    conn = _conn()
    u = conn.execute("SELECT created_by FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise HTTPException(404, "업로드가 없습니다")
    from .auth import ROLE_LEVEL
    if u["created_by"] != user["id"] and ROLE_LEVEL.get(user["role"], 0) < ROLE_LEVEL["approver"]:
        raise HTTPException(403, "다른 계정이 올린 업로드는 승인 권한이 있는 계정만 지울 수 있습니다")
    try:
        return U.discard(conn, uid, user["id"])
    except U.UploadError as e:
        raise _err(e)


# ---------------------------------------------------------------- 0928(사용자 01:48): 업로드 완전 삭제
def _purge_allowed(conn, uid, user):
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise HTTPException(404, "업로드가 없습니다")
    from .auth import ROLE_LEVEL
    if u["created_by"] != user["id"] and ROLE_LEVEL.get(user["role"], 0) < ROLE_LEVEL["approver"]:
        raise HTTPException(403, "다른 계정이 올린 업로드는 승인 권한이 있는 계정만 지울 수 있습니다")
    return u


def _agent_server(request, conn, u):
    """프로그램: 이 업로드의 서버 쪽(서버 업로드 번호 · 서버 연결) — 서버에 보낸 적이 없으면 (None, None)"""
    sid = u["server_upload_id"]
    if not sid:
        return None, None
    from .agent import proxy
    stok = proxy._server_token(request.cookies.get("token") or request.headers.get("X-Token"))
    if not stok:
        raise HTTPException(401, "서버 로그인이 필요합니다 — 다시 로그인하세요")
    from .agent import link
    return sid, link.client(stok)


@router.get("/api/uploads/{uid}/purge")
def purge_preview(uid: int, request: Request, user=Depends(current_user)):
    """업로드 완전 삭제 미리보기 — {videos, confirmed, observations, mb, …}. 프로그램은 서버 쪽 수를 받아 온다"""
    from . import purge as P
    conn = _conn()
    u = _purge_allowed(conn, uid, user)
    if cfg.is_agent:
        from .agent.client import ServerRejected
        out = {"id": uid, "status": u["status"], "name": u["src_label"] or Path(u["src_root"] or "").name,
               "created_at": u["created_at"], "n_videos": u["n_videos"], "n_photos": u["n_photos"],
               "videos": 0, "confirmed": 0, "observations": 0, "mb": 0, "server": None}
        sid, sc = _agent_server(request, conn, u)
        if sid:
            try:
                s = sc.get(f"/api/uploads/{sid}/purge", retry=False) or {}
                out.update({k: s.get(k, 0) for k in ("videos", "confirmed", "observations", "mb")}, server=sid, server_status=s.get("status"))
            except ServerRejected as e:
                if e.code != 404:
                    raise HTTPException(e.code, str(e))
                out["server"] = "gone"                     # 서버에서 이미 지움
            except Exception as e:
                raise HTTPException(502, f"서버에 연결할 수 없습니다: {e}")
        return out
    try:
        return P.upload_plan(conn, uid)
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.post("/api/uploads/{uid}/purge")
def purge_upload(uid: int, request: Request, user=Depends(current_user)):
    """업로드 하나를 완전히 지운다(app/purge.py purge_upload) — 확인 대기면 올리기 전 지우기(discard)와 같다.
    프로그램: 서버 업로드(영상 · 조사기록 · 보관소)를 먼저 지우고, 이 PC 기록 · 앱 저장소 사본을 지운다. 원본 폴더는 그대로"""
    from . import purge as P
    conn = _conn()
    u = _purge_allowed(conn, uid, user)
    if u["status"] == "pending_check" and not u["started_at"]:
        try:
            return U.discard(conn, uid, user["id"])
        except U.UploadError as e:
            raise _err(e)
    if u["status"] not in P.FINAL:
        raise HTTPException(409, "올리는 중 · 판독 중인 업로드는 지울 수 없습니다 — 끝나거나 [판독 중지] 한 뒤 지우세요")
    if cfg.is_agent:
        from .agent.client import ServerRejected
        sid, sc = _agent_server(request, conn, u)
        srv = None
        if sid:
            try:
                srv = sc.post(f"/api/uploads/{sid}/purge", {}, retry=False)
            except ServerRejected as e:
                if e.code != 404:                            # 404 = 서버에서 이미 지움 → 이 PC 기록만
                    raise HTTPException(e.code if e.code in (403, 409) else 502, str(e.detail if isinstance(e.detail, str) else e))
            except Exception as e:
                raise HTTPException(502, f"서버에 연결할 수 없습니다 — 이 PC 기록도 그대로 둡니다: {e}")
        r = P.purge_local_record(conn, uid, user["id"])
        if srv:
            r.update({k: srv.get(k) for k in ("videos", "observations")}, freed_mb=round((r.get("freed_mb") or 0) + (srv.get("freed_mb") or 0), 1))
        return r
    try:
        return P.purge_upload(conn, uid, user["id"])
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/api/uploads/{uid}/retry")
def retry_upload(uid: int, user=Depends(current_user)):
    """S5b(⚠ 오류 [다시 시도]): 실패한 파일만 다시 전송 · 판독 — 응답 {status, retried}"""
    try:
        return U.retry(_conn(), uid)
    except U.UploadError as e:
        raise _err(e)


class DismissBody(BaseModel):
    file_ids: List[int] = []               # 비우면 실패한 파일 모두


@router.post("/api/uploads/{uid}/failed/dismiss")
def dismiss_failed(uid: int, body: DismissBody = DismissBody(), user=Depends(current_user)):
    """0928(사용자 15:26): 실패한 파일을 없는 것으로(업로드에서 뺌) — 실패가 더 없으면 「오류」 → 「완료」. 올린 사람 또는 승인자 이상.
    응답 {dismissed, left, status}"""
    conn = _conn()
    u = conn.execute("SELECT created_by FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise HTTPException(404, "업로드가 없습니다")
    from .auth import ROLE_LEVEL
    if u["created_by"] != user["id"] and ROLE_LEVEL.get(user["role"], 0) < ROLE_LEVEL["approver"]:
        raise HTTPException(403, "다른 계정이 올린 업로드는 승인 권한이 있는 계정만 고칠 수 있습니다")
    try:
        return U.dismiss_failed(conn, uid, body.file_ids or None)
    except U.UploadError as e:
        raise _err(e)


# ---------------------------------------------------------------- S4: 끌어다 놓기(W-3)
class DropStart(BaseModel):
    bytes: Optional[int] = None          # 0928: 받을 파일 크기 합 — 이 PC 공간을 먼저 본다
    n: Optional[int] = None
    probe: bool = False                  # 0928(12:04): 날짜 확인 먼저 — 파일마다 몇 구간만 먼저(…/probe)


def _drop_space(e):
    return HTTPException(409, {"code": "space", "message": str(e), "need": e.need, "free": e.free})


@router.post("/api/uploads/drop")
def drop_start(body: Optional[DropStart] = None, user=Depends(current_user)):
    """끌어다 놓기 받기 시작 → token. 파일은 여러 번 나눠 …/files 로, 다 보내면 …/finish.
    0928: 본문 bytes 를 주면 공간이 모자랄 때 409 code=space(받기 전에)"""
    from . import drop
    try:
        return {"token": drop.start(user["id"], body.bytes if body else None, probe=bool(body and body.probe))}
    except drop.DropSpace as e:
        raise _drop_space(e)


@router.post("/api/uploads/drop/{token}/files")
def drop_files(token: str, files: List[UploadFile] = File(...), meta: str = Form("[]"),
               user=Depends(current_user)):
    """multipart — files(여러 개) + meta(JSON, 같은 순서 [{rel_path, last_modified}]).
    rel_path = 브라우저 webkitRelativePath(폴더째 놓으면 「평두메1/IMG_0001.MP4」), last_modified = ms"""
    from . import drop
    try:
        m = json.loads(meta or "[]")
        if not isinstance(m, list):
            raise ValueError
    except ValueError:
        raise HTTPException(400, "meta 형식이 잘못되었습니다")
    try:
        return drop.save(token, user["id"], files, m)
    except drop.DropSpace as e:
        raise _drop_space(e)
    except U.UploadError as e:
        raise _err(e)


def _meta_list(meta):
    try:
        m = json.loads(meta or "[]")
        if not isinstance(m, list):
            raise ValueError
    except ValueError:
        raise HTTPException(400, "meta 형식이 잘못되었습니다")
    return m


@router.post("/api/uploads/drop/{token}/probe")
def drop_probe(token: str, files: List[UploadFile] = File(...), meta: str = Form("[]"),
               user=Depends(current_user)):
    """0928(사용자 12:04 「업로드하기 전에 먼저 날짜 확인부터」): 파일마다 몇 구간만 — multipart files(구간들을 이어 붙인 내용) +
    meta(같은 순서 [{rel_path, last_modified, size, ranges:[[시작, 길이], …]}]). 다 보내면 …/finish(날짜 확인 창으로)"""
    from . import drop
    m = _meta_list(meta)
    try:
        return drop.save_probe(token, user["id"], files, m)
    except drop.DropSpace as e:
        raise _drop_space(e)
    except U.UploadError as e:
        raise _err(e)


@router.post("/api/uploads/drop/{token}/verify")
def drop_verify(token: str, files: List[UploadFile] = File(...), meta: str = Form("[]"),
                user=Depends(current_user)):
    """다시 고른 파일이 처음에 놓은 그 파일인지(…/probe 와 같은 형식) → {ok: [rel_path …]}"""
    from . import drop
    m = _meta_list(meta)
    try:
        return drop.verify(token, user["id"], files, m)
    except U.UploadError as e:
        raise _err(e)


@router.get("/api/uploads/{uid}/drop-pending")
def drop_pending(uid: int, user=Depends(current_user)):
    """날짜 확인 뒤에 받을 파일 {token, filled, files:[{id, path, size}]} — path 는 화면이 보낸 상대경로(화면이 가진 파일과 맞춤)"""
    from . import drop
    conn = _conn()
    u = conn.execute("SELECT created_by FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise HTTPException(404, "업로드가 없습니다")
    if u["created_by"] != user["id"]:
        raise HTTPException(403, "올린 사람만 볼 수 있습니다")
    return drop.pending(conn, uid) or {"token": None, "filled": True, "files": []}


class DropFilled(BaseModel):
    give_up: bool = False                # 받지 못한 파일은 빼고(취소) 2 / 2 로


@router.post("/api/uploads/drop/{token}/filled")
def drop_filled(token: str, body: DropFilled = DropFilled(), user=Depends(current_user)):
    """날짜 확인 뒤 파일 내용을 다 받음 → 크기 · 지문을 실제 파일로 확인하고 업로드 응답(2 / 2 로)"""
    from . import drop
    conn = _conn()
    try:
        uid = drop.filled(conn, token, user["id"], give_up=body.give_up)
    except U.UploadError as e:
        raise _err(e)
    return view_upload(conn, uid)


@router.post("/api/uploads/drop/{token}/finish")
def drop_finish(token: str, user=Depends(current_user)):
    """받은 파일로 업로드를 만든다 — 응답은 POST /api/uploads 와 같다(03-1 설치 기간 확인으로).
    probe 받기면 drop_need = 곧바로 받을 파일(폴더마다 첫 · 마지막 영상 — 03-1 에서 첫 프레임을 봄)"""
    from . import drop
    conn = _conn()
    try:
        uid = drop.finish(conn, token, user["id"])
    except U.UploadError as e:
        raise _err(e)
    v = view_upload(conn, uid)
    if not v["folders"]:
        conn.execute("DELETE FROM uploads WHERE id=?", (uid,))
        conn.commit()
        raise HTTPException(400, "영상 · 사진 파일이 없습니다")
    p = drop.pending(conn, uid)
    if p is not None:
        ends = {x["id"] for f in v["folders"] for x in ((f.get("ends") or {}).get("first"), (f.get("ends") or {}).get("last")) if x}
        v["drop_need"] = [x["path"] for x in p["files"] if x["id"] in ends]
    return v


@router.delete("/api/uploads/drop/{token}")
def drop_cancel(token: str, user=Depends(current_user)):
    from . import drop
    try:
        drop.cancel(token, user["id"])
    except U.UploadError as e:
        raise _err(e)
    return {"ok": True}


# ---------------------------------------------------------------- 0927 #21 원본 자동 정리
@router.get("/api/organize/results")
def organize_results(upload_id: int, after: int = 0, since: str | None = None, user=Depends(current_user)):
    """올린 PC(올리기 도구)가 확정 결과를 받아 원본 이름을 바꾸는 데 쓴다 — 올린 사람 · 관리자만"""
    from . import organize
    conn = _conn()
    u = conn.execute("SELECT created_by FROM uploads WHERE id=?", (upload_id,)).fetchone()
    if not u:
        raise HTTPException(404, "업로드가 없습니다")
    if u["created_by"] != user["id"] and user["role"] != "admin":
        raise HTTPException(403, "올린 사람만 볼 수 있습니다")
    return organize.results(conn, upload_id, after, since)


ORG_EXAMPLES = [
    ("IMG_0412.MP4", "평두메3", "2026-09-14T12:43:00", [("고라니", None, "포유류")]),
    ("IMG_1170.MP4", "평두메5", "2026-09-02T07:05:00", [("맹금류", "참매", "조류")]),
    ("IMG_0988.MP4", "평두메1", "2026-08-30T16:20:00", [("맹금류", None, "조류")]),
    ("IMG_2231.MP4", "평두메2", "2026-09-09T23:51:00", [("너구리", None, "포유류"), ("오소리", None, "포유류")]),
    ("IMG_1502.MP4", "평두메4", "2026-09-11T03:02:00", [("빈영상", None, None)]),
]


@router.get("/api/organize/preview")
def organize_preview(fmt: str | None = None, folder: str | None = None, region: str | None = None,
                     user=Depends(current_user)):
    """정리 형식 미리보기 — 값을 안 주면 내 계정 설정(올리기 도구는 서버 계정 설정)"""
    from . import organize, prefs
    conn = _conn()
    client = None
    if cfg.is_agent:
        from .agent import link
        tok = link.server_token(conn, user["id"])
        client = link.client(tok) if tok else None
    conf = organize.conf_for(conn, user["id"], client) or dict(organize.DEFAULT)
    draft = {k: v for k, v in (("fmt", fmt), ("folder", folder), ("region", region)) if v is not None}
    try:
        conf.update(organize.clean_conf(draft))
    except prefs.PrefError as e:
        raise HTTPException(400, str(e))
    ex = []
    for name, cam, shot, items in ORG_EXAMPLES:
        res = {"status": "confirmed", "camera": cam, "shot_at": shot,
               "items": [{"species": s, "sub_name": b, "field": f} for s, b, f in items]}
        dirs, nm = organize.render(res, name, conf)
        ex.append({"orig": name, "result": " · ".join(b or s for s, b, _ in items),
                   "dir": "\\".join(dirs), "name": nm + Path(name).suffix})
    return {"conf": conf, "tokens": list(organize.TOKENS), "folders": list(organize.FOLDERS), "examples": ex}
