"""C1: 서버 수신 API — 올리기 도구(mode: agent, C2)가 사용자 계정으로 로그인해 프레임을 보낸다.

흐름: POST /api/ingest/uploads(업로드 · 폴더 · 카메라 · 설치 기간 · 점검 결과)
   → 파일마다 POST /api/ingest/videos(해시 · 이름 · 촬영일시 · 길이 · W · H · 프레임 수 → 받기 번호, 같은 해시면 중복)
   → PUT /api/ingest/videos/{id}/frames(JPEG 여러 장, 이어 보내기 가능) → POST …/{id}/done(판독 작업 줄에)
   → GET /api/ingest/uploads/{id}(전송 · 판독 진행).
0928(사용자 12:11 「서버에 영상 원본까지 저장」): 서버가 응답에 orig=true 를 주면 올리기 도구는 프레임 대신 원본을 보낸다 —
   POST …/videos(orig=true, size) → PUT …/videos/{id}/orig?offset=N(원본 조각, 이어 보내기) → POST …/done(크기 · 해시 확인)
   → 서버가 원본에서 프레임을 뽑아(app/extract.py — 올리기 도구와 같은 뽑기 · JPEG q95) 보관소에 두고 판독 줄에.
   전송과 뽑기 · 판독이 겹쳐 돈다(보내는 동안 앞 편을 뽑고 판독). 옛 올리기 도구의 프레임 보내기도 그대로 받는다.
{id} = 받기 번호(upload_files.id). 판독 전에는 videos 행을 만들지 않는다(S3 규칙 — 0831 화면이
dominant=NULL 을 빈영상으로 센다). 판독이 끝나면 응답의 video_id 가 채워진다.
프레임은 받은 JPEG(q95) 그대로 보관소에 둔다. 응답에 서버 경로를 내보내지 않는다.

같은 프로세스에 보관소 프레임 · 공간 API 도 있다: GET /api/videos/{id}/frames/{i}.jpg · GET /api/admin/storage.
"""
import json, os, re
from datetime import datetime
from typing import List, Optional, Union

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .auth import current_user, require, ROLE_LEVEL
from .config import cfg
from .db import connect, now, log
from . import archive as A
from . import worker as WK

router = APIRouter()          # 서버 모드에서만 붙인다(수신)
common = APIRouter()          # 모든 모드(프레임 · 공간)

MAX_FILES_PER_PUT = 64


def _conn():
    return connect()


def _iso(s, field):
    if s in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "")).isoformat(timespec="seconds")
    except ValueError:
        raise HTTPException(400, f"{field} 형식이 잘못되었습니다(ISO 날짜 시각)")


def _day(s, field):
    if s in (None, ""):
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(s)[:10]):
        raise HTTPException(400, f"{field} 형식이 잘못되었습니다(YYYY-MM-DD)")
    return str(s)[:10]


def _own_upload(conn, uid, user):
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u or u["src_kind"] != "agent":
        raise HTTPException(404, "받는 중인 업로드가 없습니다")
    if u["created_by"] != user["id"] and ROLE_LEVEL.get(user["role"], 0) < ROLE_LEVEL["approver"]:
        raise HTTPException(403, "올린 사람만 보낼 수 있습니다")
    return u


def _file(conn, fid, user):
    f = conn.execute("SELECT * FROM upload_files WHERE id=?", (fid,)).fetchone()
    if not f:
        raise HTTPException(404, "받기 번호가 없습니다")
    u = _own_upload(conn, f["upload_id"], user)
    return f, u


def _room(conn):
    try:
        return A.ensure_room(conn)
    except A.ArchiveFull as e:
        raise HTTPException(507, str(e))


# ---------------------------------------------------------------- ① 업로드 등록
class IngestFolder(BaseModel):
    key: Optional[str] = None             # 올리기 도구 쪽 폴더 구분(응답에 그대로)
    folder_name: str                      # 올린 폴더 이름
    camera_id: Optional[int] = None       # 서버 카메라 번호(site_master) — 없으면 camera 이름으로 찾는다
    camera: Optional[str] = None
    installed_at: Optional[str] = None    # 03-1 에서 확인한 설치 기간
    retrieved_at: Optional[str] = None
    deploy_edited: bool = False           # 사람이 고친 기간인지(자동 추정 · 사람이 고침)
    offset_sec: int = 0                   # 04 에서 폴더 전체에 준 보정(촬영일시는 보정 반영 값으로 보냄 — 기록용)
    check: Optional[dict] = None          # 04 점검 결과 요약(그대로 보관 · 화면 표시)


class IngestUploadBody(BaseModel):
    label: str                            # 화면 이름(수거 폴더 이름 등)
    pc: Optional[str] = None              # 올린 PC 이름
    n_files: int                          # 보낼 파일 수(다 들어오고 판독이 끝나면 완료)
    folders: List[IngestFolder]
    started_at: Optional[str] = None      # 0927: 올리기 도구에서 올리기를 시작한 시각(03 「업로드 시작」)


def _camera(conn, fo: IngestFolder):
    if fo.camera_id is not None:
        r = conn.execute("SELECT id, folder_name FROM site_master WHERE id=?", (fo.camera_id,)).fetchone()
        if not r:
            raise HTTPException(400, {"msg": f"서버에 없는 카메라 번호입니다: {fo.camera_id}", "folder": fo.key or fo.folder_name})
        return r["id"]
    from .uploads import match_camera
    m = match_camera(conn, fo.camera or fo.folder_name)
    if m["camera_id"] and m["how"] in ("exact", "alias", "fixed"):
        return m["camera_id"]
    raise HTTPException(400, {"msg": f"카메라를 고르세요: {fo.camera or fo.folder_name}",
                              "folder": fo.key or fo.folder_name, "suggestions": m["suggestions"]})


@router.post("/api/ingest/uploads")
def create_upload(body: IngestUploadBody, user=Depends(require("worker"))):
    """W-3 · W-44 뒤 전송 시작 — 확인을 마친 폴더만 보낸다(확인 대기 폴더는 올리기 도구에 남는다)"""
    if not body.folders:
        raise HTTPException(400, "폴더가 없습니다")
    if body.n_files < 1 or body.n_files > 100000:
        raise HTTPException(400, "파일 수가 잘못되었습니다")
    conn = _conn()
    _room(conn)
    cams = [_camera(conn, fo) for fo in body.folders]
    for fo in body.folders:
        a, b = _day(fo.installed_at, "installed_at"), _day(fo.retrieved_at, "retrieved_at")
        if a and b and a > b:
            raise HTTPException(400, f"설치일이 수거일보다 늦습니다: {fo.folder_name}")
    at = now()
    cur = conn.execute(
        "INSERT INTO uploads(created_by, created_at, status, storage_mode, src_root, message, src_label, src_kind,"
        " n_expected, src_pc, cameras_json, started_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (user["id"], at, "transferring", "archive", None, None, body.label[:200], "agent", body.n_files,
         (body.pc or "")[:100] or None, json.dumps(sorted(set(cams))), _iso(body.started_at, "started_at") or at))
    uid = cur.lastrowid
    out = []
    for fo, cam in zip(body.folders, cams):
        a, b = _day(fo.installed_at, "installed_at"), _day(fo.retrieved_at, "retrieved_at")
        cj = {"sources": [fo.folder_name], "agent_check": fo.check or {},
              "deploy": {"installed": a, "retrieved": b, "edited": fo.deploy_edited, "confirmed": True,
                         "confirmed_by": user["id"], "confirmed_at": at}}
        fc = conn.execute(
            "INSERT INTO upload_folders(upload_id, folder_name, camera_id, name_fixed, check_json, offset_sec,"
            " confirmed_by, confirmed_at, status) VALUES(?,?,?,0,?,0,?,?,'transferring')",
            (uid, fo.folder_name[:200], cam, json.dumps(cj, ensure_ascii=False), user["id"], at))
        if a or b:            # 설치 기간 → 카메라 설치 기록(일평균 분모 · 다음 회차 점검) — S3 organize 와 같은 규칙
            conn.execute("INSERT INTO camera_deployments(camera_id, installed_at, retrieved_at, upload_id, note,"
                         " created_by, created_at) VALUES(?,?,?,?,?,?,?)",
                         (cam, a, b, uid, "사람이 고침" if fo.deploy_edited else "자동 추정", user["id"], at))
        out.append({"id": fc.lastrowid, "key": fo.key or fo.folder_name, "camera_id": cam})
    conn.commit()
    log(conn, user["id"], "ingest_upload", "upload", uid, f"{body.label} ({body.n_files}개 · {body.pc or ''})")
    names = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}
    for o in out:
        o["camera"] = names.get(o["camera_id"])
    return {"upload_id": uid, "folders": out, "orig": True}


# ---------------------------------------------------------------- ② 파일 등록
class IngestVideoBody(BaseModel):
    upload_id: int
    folder_id: int
    file_hash: str                        # 원본 파일 내용 해시(blake2b-160 16진수 — 올리기 도구 저장소와 같은 값)
    filename: str
    rel_path: Optional[str] = None        # 올린 폴더 안 상대경로(서버 경로 아님)
    size: Optional[int] = None
    mtime: Optional[Union[float, str]] = None   # 수정 시각(ISO 또는 초)
    media_kind: str = "video"             # video | photo
    shot_at: Optional[str] = None         # 보정 반영 촬영일시
    shot_at0: Optional[str] = None        # 메타데이터 원래 값(보정했으면)
    shot_raw: Optional[str] = None
    shot_src: Optional[str] = None
    duration_sec: Optional[float] = None
    W: int
    H: int
    n_frames: int
    sat_pre: Optional[float] = None
    error: Optional[str] = None           # C2: 올리기 도구가 원본을 못 읽음 — 실패로 등록(프레임 없음, 서버가 완료를 셀 수 있게)
    fp: Optional[str] = None              # 0928(12:11): 빠른 지문 — 다음 업로드의 올리기 전 같은 파일 경고
    orig: bool = False                    # 0928(12:11): 원본을 보냄(…/orig) — 프레임 수 · W · H 는 서버가 원본에서 뽑은 뒤 채운다


ORIG_MAX = 64 * 2**30              # 원본 한 편 최대(바이트)
ORIG_PUT_MAX = 256 * 2**20         # 한 번에 받는 조각 최대


def _orig_part(f):
    return A.abs_dir(f["archive_rel"]) / (f["orig_name"] + ".part")


def _pub_file(f, **extra):
    out = {"id": f["id"], "filename": f["filename"], "status": f["status"], "video_id": f["video_id"],
           "n_frames": f["n_frames"], "mode": "orig" if f["orig_name"] else "frames", **extra}
    if f["orig_name"] and f["status"] == "pending" and f["archive_rel"]:
        try:
            out["have_bytes"] = _orig_part(f).stat().st_size
        except OSError:
            out["have_bytes"] = 0
    return out


@router.post("/api/ingest/videos")
def add_video(body: IngestVideoBody, user=Depends(require("worker"))):
    conn = _conn()
    u = _own_upload(conn, body.upload_id, user)
    if u["status"] in ("done", "error"):
        raise HTTPException(409, "끝난 업로드입니다")
    fo = conn.execute("SELECT * FROM upload_folders WHERE id=? AND upload_id=?", (body.folder_id, body.upload_id)).fetchone()
    if not fo:
        raise HTTPException(400, "폴더 번호가 이 업로드에 없습니다")
    h = re.sub(r"[^0-9a-f]", "", body.file_hash.lower())
    if len(h) < 16:
        raise HTTPException(400, "파일 해시가 잘못되었습니다")
    if body.orig and not body.error:
        if not body.size or not (0 < body.size <= ORIG_MAX):
            raise HTTPException(400, "원본 크기가 잘못되었습니다")
    elif not body.error and (not (1 <= body.n_frames <= 3600) or body.W <= 0 or body.H <= 0):
        raise HTTPException(400, "프레임 수 · 크기가 잘못되었습니다")
    if body.media_kind not in ("video", "photo"):
        raise HTTPException(400, "media_kind 는 video · photo")
    # 같은 업로드에 이미 등록(이어 보내기) — 받은 프레임 번호를 돌려준다
    same = conn.execute("SELECT * FROM upload_files WHERE upload_id=? AND file_hash=?", (body.upload_id, h)).fetchone()
    if same:
        have = [i for i, _p in A.frames(same["archive_rel"])] if same["archive_rel"] else []
        state = "resume" if same["status"] == "pending" else ("dup" if same["status"] == "dup" else "done")   # received · extracting = 다 받음
        return _pub_file(same, state=state, have=have)
    dup = conn.execute("SELECT id, filename, upload_id FROM videos WHERE file_hash=? LIMIT 1", (h,)).fetchone()
    dup_f = None if dup else conn.execute(
        "SELECT id, filename, upload_id, video_id FROM upload_files WHERE file_hash=? AND status IN ('copied','done')"
        " LIMIT 1", (h,)).fetchone()
    shot_at, shot_at0 = _iso(body.shot_at, "shot_at"), _iso(body.shot_at0, "shot_at0")
    off = 0
    if shot_at and shot_at0 and shot_at != shot_at0:
        off = int((datetime.fromisoformat(shot_at) - datetime.fromisoformat(shot_at0)).total_seconds())
    base0 = shot_at0 or shot_at
    cam = conn.execute("SELECT folder_name FROM site_master WHERE id=?", (fo["camera_id"],)).fetchone()
    rel = A.rel_dir(cam["folder_name"] if cam else fo["folder_name"], shot_at, h)
    st = "dup" if (dup or dup_f) else ("failed" if body.error else "pending")
    cur = conn.execute(
        "INSERT INTO upload_files(upload_id, folder_id, rel_path, filename, size, mtime, media_kind, shot_raw, shot_src,"
        " shot_at0, shot_offset, duration_sec, file_hash, sat_pre, status, dup_of, n_frames, frame_w, frame_h, archive_rel, fp)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (body.upload_id, body.folder_id, (body.rel_path or body.filename)[:500], body.filename[:255], body.size,
         body.mtime, body.media_kind, body.shot_raw, body.shot_src or ("manual" if off else None), base0, off,
         body.duration_sec, h, body.sat_pre, st,
         (dup["id"] if dup else (dup_f["id"] if dup_f else None)), body.n_frames, body.W, body.H,
         None if st in ("dup", "failed") else rel, (re.sub(r"[^0-9a-f]", "", (body.fp or "").lower())[:64] or None)))
    fid = cur.lastrowid
    if body.orig and st == "pending":
        conn.execute("UPDATE upload_files SET orig_name=?, n_frames=0 WHERE id=?", (A.orig_name(body.filename), fid))
    if st == "failed":
        conn.execute("UPDATE upload_files SET error=? WHERE id=?", (body.error[:200], fid))
    from .uploads import _refresh_counts
    _refresh_counts(conn, body.upload_id)
    conn.commit()
    f = conn.execute("SELECT * FROM upload_files WHERE id=?", (fid,)).fetchone()
    if st == "failed":
        WK.maybe_finish(conn, body.upload_id)
        return _pub_file(f, state="failed", have=[])
    if st == "dup":
        d = {"video_id": dup["id"], "filename": dup["filename"], "upload_id": dup["upload_id"]} if dup else \
            {"video_id": dup_f["video_id"], "filename": dup_f["filename"], "upload_id": dup_f["upload_id"]}
        WK.maybe_finish(conn, body.upload_id)
        return _pub_file(f, state="dup", have=[], dup=d)
    return _pub_file(f, state="new", have=[])


# ---------------------------------------------------------------- ③ 프레임
@router.put("/api/ingest/videos/{fid}/frames")
async def put_frames(fid: int, files: List[UploadFile] = File(...), start: Optional[int] = Form(None),
                     user=Depends(require("worker"))):
    """JPEG 여러 장(multipart files). 번호 = 파일 이름 f000.jpg(없으면 start 부터 차례로). 같은 번호는 덮어씀"""
    conn = _conn()
    f, _u = _file(conn, fid, user)
    if f["status"] != "pending":
        raise HTTPException(409, "이미 다 받은 파일입니다" if f["status"] in ("copied", "done") else "받을 수 없는 상태입니다")
    if len(files) > MAX_FILES_PER_PUT:
        raise HTTPException(413, f"한 번에 {MAX_FILES_PER_PUT}장까지")
    _room(conn)
    items = []
    for k, uf in enumerate(files):
        i = A.frame_index(uf.filename)
        if i < 0:
            if start is None:
                raise HTTPException(400, "프레임 이름은 f000.jpg 모양이거나 start 를 주세요")
            i = start + k
        if i >= f["n_frames"]:
            raise HTTPException(400, f"프레임 번호가 프레임 수({f['n_frames']})를 넘습니다: {i}")
        items.append((i, await uf.read()))
    try:
        A.put_frames(f["archive_rel"], items)
    except A.ArchiveError as e:
        raise HTTPException(400, str(e))
    have = [i for i, _p in A.frames(f["archive_rel"])]
    return {"id": fid, "stored": len(items), "have": len(have), "n_frames": f["n_frames"]}


# ---------------------------------------------------------------- ③-2 원본(0928 12:11)
import asyncio
_orig_locks = {}


@router.put("/api/ingest/videos/{fid}/orig")
async def put_orig(fid: int, request: Request, offset: int = 0, user=Depends(require("worker"))):
    """원본 한 조각(본문 그대로, application/octet-stream) — offset = 지금까지 받은 크기(다르면 409 code=offset · have).
    끊겨도 받은 만큼은 남는다(POST …/videos 가 have_bytes 로 알려 줌). 응답 {have_bytes}"""
    conn = _conn()
    f, _u = _file(conn, fid, user)
    if not f["orig_name"]:
        raise HTTPException(409, "원본을 받는 편이 아닙니다(프레임으로 보내는 편)")
    if f["status"] != "pending":
        raise HTTPException(409, "이미 다 받은 파일입니다" if f["status"] in ("received", "extracting", "copied", "done") else "받을 수 없는 상태입니다")
    _room(conn)
    lock = _orig_locks.setdefault(fid, asyncio.Lock())
    async with lock:                             # 같은 편을 두 요청이 동시에 쓰지 않게(끊겨 다시 보낸 요청)
        part = _orig_part(f)
        part.parent.mkdir(parents=True, exist_ok=True)
        have = part.stat().st_size if part.exists() else 0
        if offset != have:
            raise HTTPException(409, {"code": "offset", "have": have, "msg": f"받은 크기({have})와 보낸 자리({offset})가 다릅니다"})
        n = 0
        try:
            with open(part, "ab") as out:
                async for chunk in request.stream():
                    if not chunk:
                        continue
                    n += len(chunk)
                    if n > ORIG_PUT_MAX or have + n > (f["size"] or 0):
                        raise HTTPException(400, "원본 크기보다 많이 보냈습니다")
                    out.write(chunk)
        except HTTPException:
            with open(part, "r+b") as out:        # 이번 조각은 버린다(offset 그대로)
                out.truncate(have)
            raise
        except OSError as e:
            try:
                with open(part, "r+b") as out:
                    out.truncate(have)
            except OSError:
                pass
            raise HTTPException(507 if "space" in str(e).lower() or getattr(e, "errno", 0) == 28 else 500, f"원본을 저장하지 못했습니다: {e}")
        return {"id": fid, "have_bytes": have + n, "size": f["size"]}


def _complete(conn, f, u, by):
    """프레임이 다 있는 편 → meta.json · 판독 줄(프레임을 받았거나 서버가 원본에서 뽑은 뒤)"""
    fo = conn.execute("SELECT f.folder_name, s.folder_name cam FROM upload_folders f LEFT JOIN site_master s"
                      " ON s.id=f.camera_id WHERE f.id=?", (f["folder_id"],)).fetchone()
    shot = None
    if f["shot_at0"]:
        from datetime import timedelta
        shot = (datetime.fromisoformat(f["shot_at0"]) + timedelta(seconds=f["shot_offset"] or 0)).isoformat(timespec="seconds")
    op = A.orig_path(f["archive_rel"], f["orig_name"]) if f["orig_name"] else None
    A.write_json(f["archive_rel"], "meta.json", {
        "filename": f["filename"], "rel_path": f["rel_path"], "file_hash": f["file_hash"], "size": f["size"],
        "media_kind": f["media_kind"], "shot_at": shot, "shot_at_original": f["shot_at0"], "shot_raw": f["shot_raw"],
        "shot_src": f["shot_src"], "duration_sec": f["duration_sec"], "W": f["frame_w"], "H": f["frame_h"],
        "n_frames": f["n_frames"], "original": f["orig_name"] if op else None,
        "jpeg": "서버가 원본에서 뽑음(q95)" if op else "올리기 도구가 보낸 그대로(q95)", "camera": fo["cam"] if fo else None,
        "folder": fo["folder_name"] if fo else None, "uploaded_by": by,
        "pc": u["src_pc"], "upload_id": f["upload_id"], "received_at": now()})
    nbytes = A.dir_bytes(f["archive_rel"]) + (op.stat().st_size if op else 0)
    conn.execute("UPDATE upload_files SET status='copied', stored_name=?, archive_bytes=? WHERE id=?",
                 (f["filename"], nbytes, f["id"]))
    WK.enqueue(conn, f["upload_id"], f["id"])
    conn.commit()
    A.check_space(conn)
    WK.maybe_finish(conn, f["upload_id"])


def _blake(p):
    import hashlib
    h = hashlib.blake2b(digest_size=20)
    with open(p, "rb") as fh:
        while True:
            b = fh.read(8 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _finish_orig(conn, f):
    """원본을 다 받음 → 크기 · 내용 해시 확인 → orig.<확장자> 로 두고 뽑기 줄에(status received)"""
    part = _orig_part(f)
    have = part.stat().st_size if part.exists() else 0
    if have != (f["size"] or 0):
        raise HTTPException(409, {"code": "size", "have": have, "msg": f"원본을 덜 받았습니다({have} / {f['size']})"})
    if _blake(part) != f["file_hash"]:
        try:
            part.unlink()                        # 받는 동안 깨짐 — 처음부터 다시
        except OSError:
            pass
        raise HTTPException(409, {"code": "hash", "have": 0, "msg": "받은 원본의 내용 해시가 다릅니다 — 처음부터 다시 보냅니다"})
    os.replace(part, part.with_name(f["orig_name"]))
    conn.execute("UPDATE upload_files SET status='received' WHERE id=? AND status='pending'", (f["id"],))
    conn.commit()
    from . import extract
    extract.wake()
    return {"id": f["id"], "status": "received", "queue_pos": WK.queue_pos(conn, f["upload_id"])}


# ---------------------------------------------------------------- ④ 다 보냄 → 판독 줄
@router.post("/api/ingest/videos/{fid}/done")
def finish(fid: int, user=Depends(require("worker"))):
    conn = _conn()
    f, u = _file(conn, fid, user)
    if f["status"] in ("copied", "done", "received", "extracting"):
        return {"id": fid, "status": f["status"], "queue_pos": WK.queue_pos(conn, f["upload_id"])}
    if f["status"] != "pending":
        raise HTTPException(409, "받을 수 없는 상태입니다")
    if f["orig_name"]:
        return _finish_orig(conn, f)
    have = {i for i, _p in A.frames(f["archive_rel"])}
    missing = [i for i in range(f["n_frames"]) if i not in have]
    if missing:
        raise HTTPException(409, {"msg": f"프레임이 {len(missing)}장 모자랍니다", "missing": missing[:200]})
    extra = sorted(i for i in have if i >= f["n_frames"])
    for i in extra:                        # 선언보다 많은 번호는 버린다(판독 · 재생이 같은 장수를 보게)
        try:
            A.frame_path(f["archive_rel"], i).unlink()
        except OSError:
            pass
    _complete(conn, f, u, user.get("display_name") or user["username"])
    return {"id": fid, "status": "copied", "queue_pos": WK.queue_pos(conn, f["upload_id"])}


# ---------------------------------------------------------------- ⑤ 진행
class DupFile(BaseModel):
    name: str
    size: Optional[int] = None
    shot: Optional[str] = None            # 메타데이터 촬영 시각 원문(shot_raw) — 회차마다 같은 이름을 다시 쓰는 카메라 구분
    fp: Optional[str] = None              # 0928(12:11): 빠른 지문(uploads.quick_fp) — 있으면 이것으로


class DupBody(BaseModel):
    files: List[DupFile]


@router.post("/api/ingest/dupcheck")
def dupcheck(body: DupBody, user=Depends(require("worker"))):
    """0928(사용자 01:20 「똑같은 파일을 여러 번 업로드하면 감지하고 경고」): 올리기 전에 — 이름 · 크기가 같은 파일을
    이 서버에 이미 올린 적이 있는지(어느 PC · 누가 · 언제). 반환 {hits: [{i, at, by, pc, label}]} (i = 보낸 목록 번호)"""
    from .uploads import dup_hits
    return {"hits": dup_hits(_conn(), [(f.name, f.size, f.shot, f.fp) for f in body.files[:20000]])}


@router.get("/api/ingest/uploads/{uid}")
def ingest_status(uid: int, user=Depends(require("worker"))):
    """W-20 진행 칸 — 0831 이후 업로드 보기(view_upload) + 받기 · 판독 줄(보기는 로그인한 누구나)"""
    conn = _conn()
    r = conn.execute("SELECT src_kind FROM uploads WHERE id=?", (uid,)).fetchone()
    if not r or r["src_kind"] != "agent":
        raise HTTPException(404, "받는 중인 업로드가 없습니다")
    from .api_uploads import view_upload
    out = view_upload(conn, uid)
    st = out["files"]
    jc = WK.counts(conn, uid)
    u = conn.execute("SELECT n_expected FROM uploads WHERE id=?", (uid,)).fetchone()
    out["orig"] = True                            # 0928(12:11): 이 서버는 원본을 받는다(올리기 도구가 보고 원본을 보냄)
    out["ingest"] = {"expected": u["n_expected"], "registered": st.get("total", 0),
                     "receiving": st.get("pending", 0), "extracting": st.get("received", 0) + st.get("extracting", 0),
                     "received": sum(st.get(k, 0) for k in ("copied", "done")),
                     "dup": st.get("dup", 0), "queued": jc.get("queued", 0), "running": jc.get("running", 0),
                     "held": jc.get("held", 0), "infer_done": jc.get("done", 0), "failed": st.get("failed", 0),
                     "queue_pos": WK.queue_pos(conn, uid)}
    out["items"] = [{"id": r["id"], "filename": r["filename"], "status": r["status"], "video_id": r["video_id"]}
                    for r in conn.execute("SELECT id, filename, status, video_id FROM upload_files WHERE upload_id=?"
                                          " ORDER BY id", (uid,))]
    return out


# ---------------------------------------------------------------- ⑥ 보관소 프레임
@common.get("/api/videos/{vid}/frames/{name}")
def frame(vid: int, name: str, user=Depends(current_user)):
    """검수 · 영상 상세 · 조사기록 · 베스트 컷 재생 — 보관소 프레임(바뀌지 않으므로 오래 캐시).
    보관소가 없는 옛 영상은 깨끗한 프레임(work/frames …_C.jpg)으로"""
    m = re.fullmatch(r"(\d{1,5})\.jpg", name)
    if not m:
        raise HTTPException(404, "프레임 이름은 0.jpg · 1.jpg …")
    i = int(m.group(1))
    conn = _conn()
    v = conn.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
    if not v:
        raise HTTPException(404, "영상이 없습니다")
    if v["archive_rel"]:
        p = A.frame_path(v["archive_rel"], i)
        if p.is_file():
            return FileResponse(p, media_type="image/jpeg",
                                headers={"Cache-Control": "private, max-age=31536000, immutable"})
        raise HTTPException(404, "프레임이 없습니다")
    if i >= (v["n_frames"] or 0):
        raise HTTPException(404, "프레임이 없습니다")
    from .thumbs import clean_frame
    c = clean_frame(conn, v, i)
    if not c:
        raise HTTPException(404, "프레임이 없습니다")
    return FileResponse(c[2], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


# ---------------------------------------------------------------- ⑥-2 원본 영상(0928 12:11)
def orig_of(conn, vid):
    """서버 보관소의 그 영상 원본 — (경로, 원래 파일 이름) 또는 None(원본을 받기 전에 올린 편 · 한 PC 모드)"""
    for r in conn.execute("SELECT archive_rel, orig_name, filename FROM upload_files WHERE video_id=? AND orig_name IS NOT NULL"
                          " ORDER BY id DESC", (vid,)).fetchall():
        p = A.orig_path(r["archive_rel"], r["orig_name"])
        if p:
            return p, r["filename"]
    return None


@common.get("/api/videos/{vid}/original")
def original(vid: int, request: Request, check: int = 0, user=Depends(current_user)):
    """[원본 영상 보기] — 서버 보관소의 원본(브라우저에서 재생 · 받기, Range 로 앞뒤로 옮겨 봄).
    check=1 이면 {ok, name, size} 만(없으면 404 — 원본을 받기 전에 올린 영상은 올린 PC 에만)"""
    conn = _conn()
    if not conn.execute("SELECT 1 FROM videos WHERE id=?", (vid,)).fetchone():
        raise HTTPException(404, "영상이 없습니다")
    o = orig_of(conn, vid)
    if not o:
        raise HTTPException(404, "서버에 원본 영상이 없습니다 — 원본을 서버에 두기 전에 올린 영상은 올린 PC 의 CamTrap 프로그램에서 여세요")
    p, name = o
    size = p.stat().st_size
    if check:
        return {"ok": True, "name": name, "size": size}
    return range_response(p, name, request)


def range_response(p, name, request, size=None):
    """파일을 브라우저로(재생 · 받기) — Range 로 앞뒤로 옮겨 봄. 0929: 베스트 컷 원본 재생(이 PC)도 같이 씀"""
    import mimetypes
    from urllib.parse import quote
    from fastapi.responses import StreamingResponse
    size = p.stat().st_size if size is None else size
    mt = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if p.suffix.lower() == ".mov":
        mt = "video/mp4"                         # 브라우저가 MOV(H.264)도 재생하게
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600",
               "Content-Disposition": "inline; filename*=UTF-8''" + quote(name)}
    start, end, code = 0, size - 1, 200
    m = re.fullmatch(r"\s*bytes=(\d*)-(\d*)\s*", request.headers.get("range") or "")
    if m and (m.group(1) or m.group(2)):
        if m.group(1):
            start = int(m.group(1))
            end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
        else:
            start = max(0, size - int(m.group(2)))
        if start > end or start >= size:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        code = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    headers["Content-Length"] = str(end - start + 1)

    def gen():
        with open(p, "rb") as fh:
            fh.seek(start)
            left = end - start + 1
            while left > 0:
                b = fh.read(min(1 << 20, left))
                if not b:
                    break
                left -= len(b)
                yield b
    return StreamingResponse(gen(), status_code=code, media_type=mt, headers=headers)


# ---------------------------------------------------------------- ⑦ 공간(관리자)
@common.get("/api/admin/storage")
def storage(user=Depends(require("admin"))):
    """설정 · 관리 — 보관소 크기 · 편수 · 드라이브별 전체 · 남은 공간 · 20GB 알림 기준"""
    conn = _conn()
    out = A.storage_report(conn, admin=True)
    out["worker"] = WK.status()
    out["queue"] = {r["status"]: r["c"] for r in conn.execute(
        "SELECT status, COUNT(*) c FROM infer_jobs GROUP BY status")}
    return out
