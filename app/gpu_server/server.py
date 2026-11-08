"""S7 GPU 추론 서버 (FastAPI).

키 두 종류(설정 keys): client = 고객 PC 앱(판독 · 유사 비교 · 동기화), admin = 개발자(학습 · 적용 · 코드 업데이트).
admin 키는 client 일도 할 수 있다. /v1/health 만 키 없이.
"""
import base64, hmac, io, json, os, sys, threading, time, zipfile
from collections import Counter
from pathlib import Path
from typing import List, Optional

import numpy as np
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from . import SERVER_VERSION
from . import settings
from .engine import VersionStore, make_engine
from .jobs import Canceled, JobQueue

CONF = settings.load()
DATA = Path(CONF["data_dir"])
DATA.mkdir(parents=True, exist_ok=True)
ROOT = Path(os.environ.get("CAMTRAP_GPU_ROOT") or DATA.parent)
STARTED = time.time()

router = APIRouter()                      # /v1/* — 판독 · 학습 · 운영(키). C1 서버 모드에서는 웹 앱에 붙는다
STORE = VersionStore(DATA)
JOBS = JobQueue(CONF["limits"]["job_keep_min"])
STATE = {"engine": None, "error": None, "active": None, "loading": True}
ENGINE_LOCK = threading.Lock()


def _boot():
    try:
        m = CONF["models"]
        if not STORE.names():
            STORE.ensure_initial(m["initial_db"], m["initial_version"])
        act = STORE.active()
        STATE["engine"] = make_engine(CONF, STORE.dir(act))
        STATE["active"] = act
    except Exception as e:
        import traceback; traceback.print_exc()
        STATE["error"] = f"{type(e).__name__}: {e}"
    finally:
        STATE["loading"] = False
        print(f"[gpu] ready engine={CONF['engine']} active={STATE['active']} error={STATE['error']}",
              flush=True)


threading.Thread(target=_boot, daemon=True).start()


# ------------------------------------------------------------------
# 인증 · 공통
# ------------------------------------------------------------------
def _role(key):
    if not key:
        return None
    for role in ("admin", "client"):
        for k in CONF["keys"].get(role) or []:
            if k and hmac.compare_digest(str(k), key):
                return role
    return None


def client_key(x_api_key: Optional[str] = Header(None)):
    r = _role(x_api_key)
    if not r:
        raise HTTPException(401, "API 키가 맞지 않습니다")
    return r


def admin_key(x_api_key: Optional[str] = Header(None)):
    if _role(x_api_key) != "admin":
        raise HTTPException(403, "관리자 키가 필요합니다")
    return "admin"


def engine():
    if STATE["loading"]:
        raise HTTPException(503, "모델을 불러오는 중입니다(수 분)")
    if STATE["engine"] is None:
        raise HTTPException(503, f"모델을 불러오지 못했습니다: {STATE['error']}")
    return STATE["engine"]


def _b64(s):
    return base64.b64decode(s.split(",", 1)[-1])


def _bgr(b):
    import cv2
    f = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
    if f is None:
        raise HTTPException(400, "이미지를 열 수 없습니다")
    return f


def _rgb(b):
    from PIL import Image
    return Image.open(io.BytesIO(b)).convert("RGB")


def _model_info(name=None):
    e = STATE["engine"]
    name = name or STATE["active"]
    i = STORE.info(name) if name else {}
    return {"version": name, "classes": e.classes if (e and name == STATE["active"]) else i.get("classes"),
            "n_total": i.get("n_total"), "per_class": i.get("per_class"), "digest": i.get("digest"),
            "created_at": i.get("created_at"), "status": i.get("status")}


# ------------------------------------------------------------------
# 상태
# ------------------------------------------------------------------
@router.get("/v1/health")
def health():
    e = STATE["engine"]
    return {"ok": e is not None, "loading": STATE["loading"], "error": STATE["error"],
            "server": SERVER_VERSION, "engine": CONF["engine"], "gpu": e.gpu() if e else None,
            "version": STATE["active"], "queue": JOBS.waiting(), "busy": JOBS.running is not None,
            "hours": CONF["hours"], "uptime_s": int(time.time() - STARTED)}


@router.get("/v1/model")
def model(role=Depends(client_key)):
    engine()
    return _model_info()


# ------------------------------------------------------------------
# 판독 — 프레임 묶음 → 프레임별 박스 · 신뢰도 · kNN 표
# ------------------------------------------------------------------
class InferBody(BaseModel):
    frames: List[str]                      # JPEG base64
    ref: Optional[str] = None              # PC 쪽 참조(파일 id 등) — 그대로 돌려줌


@router.post("/v1/jobs")
def submit_infer(body: InferBody, role=Depends(client_key)):
    engine()
    if not body.frames:
        raise HTTPException(400, "프레임이 없습니다")
    if len(body.frames) > CONF["limits"]["max_frames_per_job"]:
        raise HTTPException(413, f"한 번에 {CONF['limits']['max_frames_per_job']}장까지")
    frames = [_bgr(_b64(s)) for s in body.frames]
    H, W = frames[0].shape[:2]

    def run(job):
        with ENGINE_LOCK:
            e = STATE["engine"]
            job["total"] = len(frames)
            if job["cancel"]:
                raise Canceled()
            res = e.stage1(frames, W, H)
            job["progress"] = len(frames)
            return {"version": STATE["active"], "classes": e.classes, "W": W, "H": H,
                    "frames": res, "ref": body.ref}

    job = JOBS.submit("infer", run, prio=0, meta={"ref": body.ref, "n": len(frames)})
    return {"job_id": job["id"], "queue": JOBS.waiting()}


@router.get("/v1/jobs/{jid}")
def get_job(jid: str, role=Depends(client_key)):
    j = JOBS.get(jid)
    if not j:
        raise HTTPException(404, "작업이 없습니다(서버가 다시 켜졌으면 다시 보내세요)")
    return JOBS.public(j)


@router.delete("/v1/jobs/{jid}")
def cancel_job(jid: str, role=Depends(client_key)):
    j = JOBS.cancel(jid)
    if not j:
        raise HTTPException(404, "작업이 없습니다")
    return JOBS.public(j, with_result=False)


# ------------------------------------------------------------------
# 유사 비교 — 학습 후보 카드(가장 비슷한 학습 장면) · 97% 중복 거르기
# ------------------------------------------------------------------
class CropsBody(BaseModel):
    crops: List[str]
    k: int = 5


@router.post("/v1/neighbors")
def neighbors(body: CropsBody, role=Depends(client_key)):
    engine()
    crops = [_rgb(_b64(s)) for s in body.crops[:256]]

    def run(job):
        with ENGINE_LOCK:
            e = STATE["engine"]
            emb = e.embed(crops)
            idx, sim = e.search(emb, max(1, min(body.k, 50)))
            ver = STATE["active"]
            vdir = STORE.dir(ver)
            out = []
            for r in range(len(crops)):
                top = [{"ref": int(i), "label": e.classes[int(e.labels[int(i)])], "sim": round(float(s), 4),
                        "img": (f"/v1/refs/{ver}/{int(i)}.jpg" if (vdir / "added" / f"{int(i)}.jpg").exists()
                                else None)}
                       for i, s in zip(idx[r], sim[r])]
                out.append({"max_sim": top[0]["sim"] if top else 0.0, "top": top})
            return {"version": ver, "items": out}

    return JOBS.run_sync("neighbors", run)


@router.get("/v1/refs/{ver}/{name}")
def ref_image(ver: str, name: str, role=Depends(client_key)):
    try:
        p = STORE.dir(ver) / "added" / Path(name).name
    except KeyError:
        raise HTTPException(404, "버전이 없습니다")
    if not p.exists():
        raise HTTPException(404, "이미지가 없습니다")
    return FileResponse(p, media_type="image/jpeg")


# ------------------------------------------------------------------
# 학습 · 검증 · 적용 (관리자)
# ------------------------------------------------------------------
class Item(BaseModel):
    label: str                              # 영문 클래스(gorani · background …)
    crop: str                               # JPEG base64


class TrainBody(BaseModel):
    base: Optional[str] = None              # 비우면 사용 중인 버전
    items: List[Item]
    note: str = ""


class EvalBody(BaseModel):
    versions: List[str]                     # 비교할 버전들(보통 [현재, 후보])
    items: List[Item]
    k: Optional[int] = None


def _embed_items(e, items, job, base_progress=0):
    B = 64
    out = []
    for i in range(0, len(items), B):
        if job["cancel"]:
            raise Canceled()
        out.append(e.embed([_rgb(_b64(it.crop)) for it in items[i:i + B]]))
        job["progress"] = base_progress + min(len(items), i + B)
    return np.concatenate(out, 0) if out else None


@router.get("/v1/versions")
def versions(role=Depends(client_key)):
    return {"active": STATE["active"], "items": [STORE.info(n) for n in STORE.names()]}


@router.post("/v1/versions")
def train(body: TrainBody, role=Depends(admin_key)):
    engine()
    if not body.items:
        raise HTTPException(400, "학습할 장면이 없습니다")
    if len(body.items) > CONF["limits"]["max_items_per_job"]:
        raise HTTPException(413, "한 번에 너무 많습니다")
    base = body.base or STATE["active"]
    STORE.dir(base)

    def run(job):
        job["total"] = len(body.items)
        with ENGINE_LOCK:
            emb = _embed_items(STATE["engine"], body.items, job)
        name, info = STORE.create(base, emb, [it.label for it in body.items],
                                  per_old=int(CONF["train"]["replace_new_per_old"]), note=body.note,
                                  crops=[_b64(it.crop) for it in body.items])
        return info

    job = JOBS.submit("train", run, prio=1)
    return {"job_id": job["id"]}


def _knn_votes(e, emb, db_emb, db_lab, classes, k):
    try:
        import torch
        dev = getattr(getattr(e, "rp", None), "device", "cpu")
        a = torch.from_numpy(emb).to(dev); b = torch.from_numpy(db_emb.astype("float32")).to(dev)
        idx = torch.topk(a @ b.T, min(k, b.shape[0]), dim=1).indices.cpu().numpy()
    except ImportError:
        sims = emb @ db_emb.T
        idx = np.argsort(-sims, axis=1)[:, :k]
    out = []
    for row in idx:
        c = Counter(int(db_lab[j]) for j in row).most_common(1)[0][0]
        out.append(classes[c])
    return out


def _evaluate_core(emb, truth, versions, k, on_version=None, save=True):
    """특징값 · 정답 → 버전별 정답률 · 종별(per_class). S6: 웹 앱(AI 관리 18)도 같은 계산을 쓴다"""
    res = {}
    with ENGINE_LOCK:
        e = STATE["engine"]
        for vi, v in enumerate(versions):
            db_emb, db_lab, meta = STORE.load(v)
            pred = _knn_votes(e, emb, db_emb, db_lab, meta["classes"], k)
            per = {}
            for t, p in zip(truth, pred):
                d = per.setdefault(t, {"n": 0, "correct": 0, "wrong_as": Counter()})
                d["n"] += 1
                if t == p:
                    d["correct"] += 1
                else:
                    d["wrong_as"][p] += 1
            for d in per.values():
                d["acc"] = round(100 * d["correct"] / d["n"], 1) if d["n"] else None
                d["wrong_as"] = dict(d["wrong_as"].most_common(3))
            ok = sum(d["correct"] for d in per.values())
            res[v] = {"acc": round(100 * ok / len(truth), 1) if truth else None, "per_class": per}
            if on_version:
                on_version(vi)
    if save:
        for v, r in res.items():            # 버전 기록에 검증 결과 남김(AI 성장 기록)
            i = STORE.info(v); i["eval"] = {"acc": r["acc"], "n": len(truth), "at": time.strftime("%Y-%m-%d %H:%M")}
            STORE.save_info(v, i)
    return res


@router.post("/v1/evaluate")
def evaluate(body: EvalBody, role=Depends(admin_key)):
    engine()
    for v in body.versions:
        STORE.dir(v)
    k = body.k or int(CONF["pipeline"].get("knn_k", 10))

    def run(job):
        job["total"] = len(body.items) * (1 + len(body.versions))
        with ENGINE_LOCK:
            emb = _embed_items(STATE["engine"], body.items, job)
        res = _evaluate_core(emb, [it.label for it in body.items], body.versions, k,
                             lambda vi: job.__setitem__("progress", len(body.items) * (vi + 2)))
        return {"n": len(body.items), "versions": res}

    job = JOBS.submit("evaluate", run, prio=1)
    return {"job_id": job["id"]}


@router.post("/v1/versions/{name}/activate")
def activate(name: str, role=Depends(admin_key)):
    engine()
    try:
        d = STORE.dir(name)
    except KeyError:
        raise HTTPException(404, "버전이 없습니다")
    with ENGINE_LOCK:                       # 판독 중이면 그 영상이 끝난 뒤 바뀐다
        STATE["engine"].set_db(d)
        prev = STORE.set_active(name)
        STATE["active"] = name
    return {"active": name, "previous": prev, "model": _model_info()}


@router.delete("/v1/versions/{name}")
def delete_version(name: str, role=Depends(admin_key)):
    try:
        STORE.delete(name)
    except KeyError:
        raise HTTPException(404, "버전이 없습니다")
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


# ------------------------------------------------------------------
# S6: 같은 프로세스의 웹 앱(AI 관리 17 · 18)이 키 없이 부르는 함수(서버 모드에서 attach_ops)
# ------------------------------------------------------------------
class Ops:
    def status(self):
        return {"ready": STATE["engine"] is not None and not STATE["loading"], "loading": STATE["loading"],
                "error": STATE["error"], "active": STATE["active"], "engine": CONF["engine"],
                "busy": JOBS.running is not None, "per_old": int(CONF["train"]["replace_new_per_old"]),
                "knn_k": int(CONF["pipeline"].get("knn_k", 10))}

    def versions(self):
        return {"active": STATE["active"], "items": [STORE.info(n) for n in STORE.names()]}

    def info(self, name):
        return STORE.info(name)

    def update_info(self, name, patch):
        i = STORE.info(name); i.update(patch); STORE.save_info(name, i)
        return i

    def classes(self):
        return list(engine().classes)

    def embed(self, crops, on_progress=None, batch=32):
        """PIL RGB 목록 → 특징값(엔진 잠금 안에서 batch 장씩 — 판독과 번갈아)"""
        engine()
        out = []
        for i in range(0, len(crops), batch):
            with ENGINE_LOCK:
                out.append(STATE["engine"].embed(crops[i:i + batch]))
            if on_progress:
                on_progress(min(len(crops), i + batch))
        return np.concatenate(out, 0) if out else None

    def neighbors(self, crops, k=5):
        engine()
        with ENGINE_LOCK:
            e = STATE["engine"]
            emb = e.embed(crops)
            idx, sim = e.search(emb, max(1, min(k, 50)))
            ver = STATE["active"]
            vdir = STORE.dir(ver)
            out = []
            for r in range(len(crops)):
                out.append([{"ref": int(i), "label": e.classes[int(e.labels[int(i)])], "sim": round(float(sv), 4),
                             "img": (vdir / "added" / f"{int(i)}.jpg").exists()}
                            for i, sv in zip(idx[r], sim[r])])
            return {"version": ver, "items": out}

    def ref_path(self, ver, name):
        try:
            p = STORE.dir(ver) / "added" / Path(name).name
        except KeyError:
            return None
        return p if p.exists() else None

    def create(self, base, emb, labels, per_old, note="", crops=None):
        return STORE.create(base, emb, labels, per_old=per_old, note=note, crops=crops)

    def evaluate(self, emb, truth, versions, k=None):
        return _evaluate_core(emb, truth, versions, k or int(CONF["pipeline"].get("knn_k", 10)))

    def activate(self, name):
        engine()
        d = STORE.dir(name)
        with ENGINE_LOCK:                   # 판독 중이면 그 영상이 끝난 뒤 바뀐다
            STATE["engine"].set_db(d)
            prev = STORE.set_active(name)
            STATE["active"] = name
        return prev

    def delete(self, name):
        STORE.delete(name)


OPS = Ops()


# ------------------------------------------------------------------
# 운영(관리자) — 코드 업데이트 · 되돌리기 · 로그 · 다시 시작. 방문 없이 서버를 고치는 길
# ------------------------------------------------------------------
def _exit_soon(code=3, delay=1.0):
    def f():
        time.sleep(delay); os._exit(code)
    threading.Thread(target=f, daemon=True).start()


@router.post("/v1/admin/update")
async def admin_update(request: Request, role=Depends(admin_key)):
    """본문 = zip(최상위에 gpu_server/ · app/). releases/<시각>/ 에 풀고 launcher 가 바꿔 켠다.
    새 코드가 60초 안에 죽으면 launcher 가 이전 코드로 되돌린다."""
    data = await request.body()
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise HTTPException(400, "zip 이 아닙니다")
    names = z.namelist()
    if "gpu_server/server.py" not in names or "app/pipeline.py" not in names:
        raise HTTPException(400, "gpu_server/server.py · app/pipeline.py 가 들어 있어야 합니다")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dst = ROOT / "releases" / stamp
    dst.mkdir(parents=True, exist_ok=True)
    for n in names:
        if n.startswith("/") or ".." in Path(n).parts:
            raise HTTPException(400, "잘못된 경로")
    z.extractall(dst)
    (ROOT / "pending.txt").write_text(stamp, encoding="utf-8")
    _exit_soon(3)
    return {"ok": True, "release": stamp, "message": "1초 뒤 새 코드로 다시 켭니다"}


@router.post("/v1/admin/app-release")
async def admin_app_release(request: Request, version: str, note: Optional[str] = None, role=Depends(admin_key)):
    """0928(사용자 #27): 조사원 PC 프로그램 새 판 — 본문 = 설치 파일(CamTrap_설치.exe). 서버에 받아 두면 프로그램이
    로그인할 때 알리고 [업데이트]로 받아 설치한다(app/apprelease.py). 관리자 도구 「프로그램_배포.bat」"""
    if WEB is None:
        raise HTTPException(409, "서버 모드(mode: server)에서만")
    data = await request.body()
    from app import apprelease
    try:
        return {"ok": True, **apprelease.save(data, version, note)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/v1/admin/app-release/part")
async def admin_app_release_part(request: Request, upload: str, index: int, role=Depends(admin_key)):
    """0928(사용자 03:51): 설치 파일을 8MB 조각으로(관리자 도구 app_release.ps1) — 끝나면 …/commit"""
    if WEB is None:
        raise HTTPException(409, "서버 모드(mode: server)에서만")
    from app import apprelease
    try:
        return apprelease.save_part(upload, index, await request.body())
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/v1/admin/app-release/commit")
def admin_app_release_commit(upload: str, count: int, sha256: str, version: str, note: Optional[str] = None,
                             role=Depends(admin_key)):
    if WEB is None:
        raise HTTPException(409, "서버 모드(mode: server)에서만")
    from app import apprelease
    try:
        return {"ok": True, **apprelease.commit_parts(upload, count, sha256, version, note)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/v1/admin/app-release")
def admin_app_release_info(role=Depends(admin_key)):
    if WEB is None:
        raise HTTPException(409, "서버 모드(mode: server)에서만")
    from app import apprelease
    return apprelease.info()


@router.post("/v1/admin/rollback")
def admin_rollback(role=Depends(admin_key)):
    def _lines(n):
        p = ROOT / n
        return [l for l in (p.read_text(encoding="utf-8").split() if p.exists() else []) if l]
    cur = (_lines("current.txt") or [None])[0]
    bad = set(_lines("broken.txt"))
    target = next((l for l in reversed(_lines("releases.txt"))
                   if l != cur and l not in bad and (ROOT / "releases" / l).exists()), None)
    if not target:
        raise HTTPException(409, "되돌릴 이전 코드가 없습니다")
    (ROOT / "pending.txt").write_text(target, encoding="utf-8")
    _exit_soon(3)
    return {"ok": True, "release": target, "from": cur}


@router.post("/v1/admin/restart")
def admin_restart(role=Depends(admin_key)):
    _exit_soon(3)
    return {"ok": True}


@router.get("/v1/admin/logs", response_class=PlainTextResponse)
def admin_logs(n: int = 300, role=Depends(admin_key)):
    p = DATA / "logs" / "server.log"
    if not p.exists():
        return "(로그 없음)"
    with open(p, "rb") as f:
        f.seek(0, 2); size = f.tell(); f.seek(max(0, size - 400_000))
        lines = f.read().decode("utf-8", "replace").splitlines()
    return "\n".join(lines[-max(1, min(n, 5000)):])


class PurgeBody(BaseModel):
    before: str                          # 이 날짜(YYYY-MM-DD) 00:00 전에 만든 업로드
    keep: List[int] = []                 # 남길 업로드 번호
    dry_run: bool = True                 # 미리보기만
    confirm: Optional[str] = None        # 실제로 지울 때 「지우기」
    expect: Optional[List[int]] = None   # 미리보기에서 본 업로드 번호 — 그 사이 바뀌었으면 지우지 않음


@router.post("/v1/admin/purge")
def admin_purge(body: PurgeBody, role=Depends(admin_key)):
    """0927b(사용자 17:54 #10): 시험으로 올린 업로드의 조사기록 · 영상을 서버에서 지운다(app/purge.py).
    끝난 업로드만(올리는 중 · 판독 중 · 확인 대기 · 업로드 대기는 그대로). DB 사본을 먼저 뜨고, 보관소 폴더는 보관소 안
    「.지운기록/<시각>」으로 옮긴다. dry_run=false 는 confirm=「지우기」 · expect(미리보기의 업로드 번호)가 맞아야"""
    if WEB is None:
        raise HTTPException(409, "서버 모드(mode: server)에서만")
    import re as _re
    if not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", body.before or ""):
        raise HTTPException(400, "before 는 YYYY-MM-DD")
    from app import purge as P
    from app.db import connect
    c = connect()
    try:
        if body.dry_run:
            return P.plan(c, body.before, body.keep)
        if (body.confirm or "").strip() != "지우기":
            raise HTTPException(400, "확인 문구가 맞지 않습니다(지우기)")
        now_ids = [r["id"] for r in P.targets(c, body.before, body.keep)]
        if body.expect is None or sorted(body.expect) != sorted(now_ids):
            raise HTTPException(409, {"message": "미리보기 뒤 대상이 바뀌었습니다 — 다시 미리보기 하세요", "now": now_ids})
        return P.run(c, body.before, body.keep)
    finally:
        c.close()


@router.get("/v1/admin/eval")
def admin_eval(role=Depends(admin_key)):
    """임시(0928 사용자 22:22): AI 성능 · 처리 시간 평가(app/evalstat.py) — 관리자 도구 「서버_AI평가.bat」. 배포 전에 뺀다"""
    if WEB is None:
        raise HTTPException(409, "서버 모드(mode: server)에서만")
    from app import evalstat
    from app.db import connect
    c = connect()
    try:
        return evalstat.report(c)
    finally:
        c.close()


class EvalResetBody(BaseModel):
    dry_run: bool = True
    confirm: Optional[str] = None        # 실제로 할 때 「되돌리기」
    expect: Optional[int] = None         # 미리보기에서 본 영상 수 — 그 사이 바뀌었으면 하지 않음


@router.post("/v1/admin/eval/reset")
def admin_eval_reset(body: EvalResetBody, role=Depends(admin_key)):
    """임시(0928 사용자 22:32): 검수 기록을 처음으로(확정 · 보류 → 미검수, 박스 수정 되돌림) — 관리자 도구 「서버_검수초기화.bat」.
    먼저 DB 사본. dry_run=false 는 confirm=「되돌리기」 · expect(미리보기 영상 수)가 맞아야. 배포 전에 뺀다"""
    if WEB is None:
        raise HTTPException(409, "서버 모드(mode: server)에서만")
    from app import evalstat
    from app.db import connect
    c = connect()
    try:
        p = evalstat.reset_plan(c)
        if body.dry_run:
            return p
        if (body.confirm or "").strip() != "되돌리기":
            raise HTTPException(400, "확인 문구가 맞지 않습니다(되돌리기)")
        if body.expect is None or body.expect != p["videos"]:
            raise HTTPException(409, {"message": "미리보기 뒤 대상이 바뀌었습니다 — 다시 미리보기 하세요", "now": p["videos"]})
        return evalstat.reset_reviews(c, WEB.cfg.db_path)
    finally:
        c.close()


@router.get("/v1/admin/info")
def admin_info(role=Depends(admin_key)):
    cur = (ROOT / "current.txt").read_text(encoding="utf-8").strip() if (ROOT / "current.txt").exists() else None
    import platform, shutil as _sh
    du = _sh.disk_usage(str(DATA))
    out = {"release": cur, "server": SERVER_VERSION, "mode": CONF.get("mode"), "python": sys.version.split()[0],
           "platform": platform.platform(), "data_dir": str(DATA), "config": CONF["_path"],
           "overrides": CONF.get("_overrides") or [], "disk_free_gb": round(du.free / 2**30, 1),
           "sam_imgsz": (CONF.get("pipeline") or {}).get("sam_imgsz"), "drives": _drives()}
    if WEB is not None:                     # C1: 보관소 · DB · 판독 줄 · 아직 첫 비밀번호 그대로인 계정
        from app import archive as A, worker as W
        from app.db import connect, initial_accounts
        c = connect()
        try:
            out["archive"] = A.storage_report(c, admin=True)
            out["db"] = str(WEB.cfg.db_path)
            out["queue"] = {r["status"]: r["c"] for r in c.execute(
                "SELECT status, COUNT(*) c FROM infer_jobs GROUP BY status")}
            out["worker"] = W.status()
            out["initial_accounts"] = initial_accounts(c)
            from app.timing import summary as _timing
            out["timing"] = _timing(c)          # 0927 #4: 최근 업로드 처리 시간(배포 안내용 측정)
        finally:
            c.close()
    out["jobs"] = [JOBS.public(j, with_result=False) for j in list(JOBS.jobs.values())[-50:]]   # 긴 목록은 끝에
    return out


def _drives():
    """드라이브별 전체 · 남은 공간(보관소 위치를 정하려고 — C: 만이 아니라 D: 도)"""
    try:
        if WEB is not None:
            from app import archive as A
            return A.drives()
        import shutil as _sh
        du = _sh.disk_usage(str(DATA))
        return [{"drive": DATA.anchor or str(DATA), "total_gb": round(du.total / 2**30, 1),
                 "free_gb": round(du.free / 2**30, 1), "used_gb": round((du.total - du.free) / 2**30, 1)}]
    except Exception as e:
        return [{"error": str(e)[:200]}]


# ------------------------------------------------------------------
# C1: 서버 모드 — 웹 · DB · 로그인 · 보관소 · 판독 작업자까지 한 프로세스, 한 포트(8010)
# ------------------------------------------------------------------
WEB = None


def _engine_provider():
    from app.inference.remote import ServerUnavailable
    if STATE["loading"]:
        raise ServerUnavailable("모델을 불러오는 중입니다")
    e = STATE["engine"]
    if e is None:
        raise ServerUnavailable(f"모델을 불러오지 못했습니다: {STATE['error']}")

    def stage1(frames, W, H):
        with ENGINE_LOCK:                   # 원격 PC 판독(/v1/jobs) · 학습과 GPU 를 한 번에 하나씩
            e2 = STATE["engine"]
            return {"version": STATE["active"], "classes": e2.classes, "frames": e2.stage1(frames, W, H)}
    return {"stage1": stage1, "classes": e.classes, "version": STATE["active"], "gpu": (e.gpu() or {}).get("name")}


def _build():
    global WEB
    if CONF.get("mode") != "server":
        a = FastAPI(title="CamTrap GPU", version=SERVER_VERSION)
        a.include_router(router)
        return a
    os.environ["CAMTRAP_SERVER_CONF"] = json.dumps(settings.app_config(CONF), ensure_ascii=False)
    os.environ["CAMTRAP_CONFIG"] = CONF["_path"]
    os.environ.setdefault("CAMTRAP_GPU_ROOT", str(ROOT))
    from app.inference.engine import attach, attach_ops
    attach(_engine_provider)
    attach_ops(OPS)                         # S6: AI 관리(학습 후보 · 학습 · 검증 · 적용)
    from app import api as web
    WEB = web
    web.app.include_router(router)
    print(f"[gpu] mode=server — 웹 · DB · 보관소 · 판독 작업자 (archive={web.cfg.archive_root})", flush=True)
    return web.app


app = _build()


def main():
    import uvicorn
    L = CONF["listen"]
    uvicorn.run(app, host=L["host"], port=int(L["port"]), log_level="info",
                timeout_keep_alive=30)


if __name__ == "__main__":
    main()
