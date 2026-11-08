"""S6: AI 관리(관리자) — 17 학습 후보 · 18 학습 실행 · 모델 버전 · 판독 기록.

학습 후보는 확정하는 순간 `train.collect`가 모은다(사유 wrong · unsure · newsp · fp · miss). 여기서는
  - 목록 · 사유별 · 상태별 수 · 선정 / 제외 / 대기로 · 종 수정(영상 확정 결과 · 조사기록에도)
  - 참조 DB(학습 데이터) 중복 거르기: 대기 후보를 GPU 서버 `neighbors`로 재서 97% 이상 비슷하면 자동 제외(결정 28)
  - 학습 = 선정 후보 크롭(판독과 같은 여백 6%)의 특징값을 기반 버전에 더한 **후보 버전**(교체 규칙: 같은 종 새 N장당
    가장 오래된 1장 제거) → 검증 = 학습에 안 쓴 확정 개체(기본 1,200장)로 현재 버전 · 후보 버전 종별 정답률
  - 적용 = 후보 버전을 사용 중으로(다음 판독부터, 판독 영상 `ai_version` → 16 AI 성장 기록) · 쓴 후보는 「학습 완료」
  - 적용 안 함 = 후보 버전을 지운다(선정 상태 유지) · 되돌리기 = 예전 버전을 다시 사용 중으로(어떤 버전도 안 지움)
GPU 작업은 서버 모드(gpu_server 같은 프로세스)에서만 — `app.inference.engine.ops()`.
"""
import io, json, logging, random, threading, time, uuid
from pathlib import Path

from . import codes as C
from .db import connect, now
from .species import display, EMPTY_SP, KOR

log = logging.getLogger("camtrap.aimgr")

REASON_LABEL = {"wrong": "AI가 틀린 장면", "unsure": "AI가 헷갈린 장면", "newsp": "신규 종",
                "fp": "오검출 (배경)", "miss": "미검출 보완"}
STATUS_LABEL = {"pending": "대기", "selected": "선정", "excluded": "제외", "trained": "학습 완료"}
DUP_SIM = 0.97               # 참조 DB와 이만큼 비슷하면 중복(결정 28)
CROP_PAD = 0.06              # 판독 크롭 여백과 같게(RealPipeline crop_pad)
EVAL_N = 1200                # 검증 자료 기본 장수
NEW_MIN = 20                 # 신규 종은 이만큼 모인 뒤 학습 권장
DROP_WARN = -1.0             # 검증에서 이보다 많이 떨어진 종이 있으면 경고(%p, 가안)
SWEEP_N = 48                 # 목록을 열 때 한 번에 중복 검사하는 대기 후보 수


def conf(key, default):
    """설정 ai: {dup_sim · eval_n · drop_warn · new_min} — 서버는 server_config.yaml 의 app: ai: 로 바꾼다"""
    from .config import cfg
    v = ((cfg.raw or {}).get("ai") or {}).get(key)
    return default if v is None else type(default)(v)


class AiError(ValueError):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def ops(required=True):
    from .inference.engine import ops as _ops
    o = _ops()
    if o is None and required:
        raise AiError("AI 학습 · 적용은 GPU 서버 화면(서버 모드)에서만 할 수 있습니다", 409)
    if o is not None and required and not o.status()["ready"]:
        raise AiError("GPU 서버가 모델을 불러오는 중입니다 — 잠시 뒤 다시", 503)
    return o


# ---------------------------------------------------------------- 종 이름 ↔ 클래스
def _code_map(conn):
    m = {r["name_ko"]: r["code"] for r in conn.execute("SELECT name_ko, code FROM species_master WHERE code IS NOT NULL"
                                                       " AND code != ''")}
    m[KOR.get("background", "배경")] = "background"
    m["background"] = "background"
    return m


def code_of(conn, label, cmap=None):
    """후보 정답(한국어 · background) → 참조 DB 클래스. 종 목록에 코드가 없으면(신규 종) 이름 그대로 새 클래스"""
    cmap = cmap or _code_map(conn)
    return cmap.get(label, label)


def label_ko(code):
    return "배경 (오검출)" if code == "background" else display(code, None) or code


# ---------------------------------------------------------------- 후보 그림
def _img_path(img_path):
    from .thumbs import _disk
    if not img_path or "/" not in img_path:
        return None
    sub, rel = img_path.split("/", 1)
    p = _disk(sub, rel)
    return p if p and Path(p).exists() else None


def _read(p):
    import cv2, numpy as np
    return cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)


def crop_bgr(img, bbox, pad=CROP_PAD):
    H, W = img.shape[:2]
    x, y, w, h = bbox["x"], bbox["y"], bbox["w"], bbox["h"]
    sx, sy = W / (bbox.get("W") or W), H / (bbox.get("H") or H)        # 판독 크기와 프레임 크기가 다르면 맞춤
    x, y, w, h = x * sx, y * sy, w * sx, h * sy
    px, py = w * pad, h * pad
    x0, y0 = max(0, int(x - px)), max(0, int(y - py))
    x1, y1 = min(W, int(x + w + px)), min(H, int(y + h + py))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return img[y0:y1, x0:x1]


def jpeg(bgr, q=90):
    import cv2
    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, q])
    return buf.tobytes() if ok else None


def to_pil(bgr):
    from PIL import Image
    return Image.fromarray(bgr[:, :, ::-1].copy())


def cand_image(conn, cid, crop=False):
    r = conn.execute("SELECT img_path, bbox FROM train_candidates WHERE id=?", (cid,)).fetchone()
    if not r:
        raise AiError("후보가 없습니다", 404)
    p = _img_path(r["img_path"])
    if not p:
        raise AiError("그림이 없습니다", 404)
    if not crop:
        return Path(p).read_bytes()
    img = _read(p)
    c = crop_bgr(img, json.loads(r["bbox"] or "{}")) if img is not None else None
    if c is None:
        raise AiError("그림이 없습니다", 404)
    return jpeg(c, 85)


# ---------------------------------------------------------------- 17 학습 후보
def _where(p):
    w, a = ["1=1"], []
    if p.get("status") in STATUS_LABEL:
        w.append("t.status=?"); a.append(p["status"])
    if p.get("reason") in REASON_LABEL:
        w.append("t.reason=?"); a.append(p["reason"])
    if p.get("species"):
        w.append("t.label=?"); a.append(p["species"])
    if p.get("from"):
        w.append("substr(t.created_at,1,10) >= ?"); a.append(p["from"])
    return " AND ".join(w), a


def candidates(conn, p: dict, limit=12, offset=0) -> dict:
    sweep(conn)
    base = dict(p); base.pop("reason", None)
    w0, a0 = _where({k: v for k, v in p.items() if k not in ("status", "reason")})
    by = {}
    for r in conn.execute(f"SELECT t.status, t.reason, COUNT(*) c FROM train_candidates t WHERE {w0}"
                          " GROUP BY t.status, t.reason", a0):
        by.setdefault(r["status"], {})[r["reason"]] = r["c"]
    w, a = _where(p)
    total = conn.execute(f"SELECT COUNT(*) c FROM train_candidates t WHERE {w}", a).fetchone()["c"]
    rows = conn.execute(
        "SELECT t.*, v.filename, v.camera_id, v.shot_at, v.is_night, v.reviewed_by, v.reviewed_at, s.folder_name cam"
        " FROM train_candidates t LEFT JOIN videos v ON v.id=t.video_id LEFT JOIN site_master s ON s.id=v.camera_id"
        f" WHERE {w} ORDER BY t.score DESC, t.id DESC LIMIT ? OFFSET ?", (*a, int(limit), int(offset))).fetchall()
    users = {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}
    items = [_item(r, users) for r in rows]
    species = [r["label"] for r in conn.execute("SELECT label, COUNT(*) c FROM train_candidates GROUP BY label"
                                                " ORDER BY c DESC")]
    dup = conn.execute("SELECT COUNT(*) c FROM train_candidates WHERE status='excluded' AND ref_sim >= ?",
                       (conf("dup_sim", DUP_SIM),)).fetchone()["c"]
    sel = conn.execute("SELECT COUNT(*) c FROM train_candidates WHERE status='selected'").fetchone()["c"]
    return {"total": total, "items": items, "counts": {st: {"all": sum(v.values()), **v} for st, v in by.items()},
            "reasons": REASON_LABEL, "statuses": STATUS_LABEL, "species": species, "dup_excluded": dup,
            "selected": sel, "dup_sim": conf("dup_sim", DUP_SIM)}


def _item(r, users):
    b = json.loads(r["bbox"] or "{}")
    return {"id": r["id"], "video_id": r["video_id"], "filename": r["filename"], "camera": r["cam"],
            "shot_at": r["shot_at"], "is_night": r["is_night"], "frame_idx": r["frame_idx"], "bbox": b,
            "reason": r["reason"], "reason_label": REASON_LABEL.get(r["reason"]), "ai_species": r["ai_species"],
            "ai_conf": r["ai_conf"], "label": r["label"], "label_ko": label_ko(r["label"]) if r["label"] == "background"
            else r["label"], "status": r["status"], "status_label": STATUS_LABEL.get(r["status"]), "note": r["note"],
            "score": r["score"], "dup_sim": r["dup_sim"], "ref_sim": r["ref_sim"], "model_version": r["model_version"],
            "detection_id": r["detection_id"], "created_at": r["created_at"],
            "confirmed_by": users.get(r["reviewed_by"]), "confirmed_at": r["reviewed_at"],
            "decided_by": users.get(r["decided_by"]), "decided_at": r["decided_at"]}


def decide(conn, ids, status, actor, note=None) -> dict:
    if status not in ("selected", "excluded", "pending"):
        raise AiError("상태는 selected · excluded · pending")
    ids = [int(i) for i in ids or []][:2000]
    if not ids:
        raise AiError("고른 후보가 없습니다")
    q = ",".join("?" * len(ids))
    prev = [{"id": r["id"], "status": r["status"]} for r in
            conn.execute(f"SELECT id, status FROM train_candidates WHERE id IN ({q}) AND status != 'trained'", ids)]
    ok = [p["id"] for p in prev]
    if ok:
        q2 = ",".join("?" * len(ok))
        conn.execute(f"UPDATE train_candidates SET status=?, decided_by=?, decided_at=?,"
                     f" note=CASE WHEN ? IS NULL THEN note ELSE ? END WHERE id IN ({q2})",
                     (status, actor, now(), note, note, *ok))
        conn.commit()
    return {"changed": len(ok), "skipped": len(ids) - len(ok), "prev": prev}


def relabel(conn, cid, species, actor) -> dict:
    """[종 수정] — 확정 종이 틀렸을 때. 그 영상의 확정 결과(조사기록)에서 옛 종을 새 종으로 바꾸고(apply_review,
    되돌리기 가능) 박스 종도 바꾼다. 대기 후보는 다시 모이고, 선정된 후보는 정답만 고친다"""
    from . import reviewing, boxes
    species = (species or "").strip()
    if not species:
        raise AiError("종을 고르세요")
    c = conn.execute("SELECT * FROM train_candidates WHERE id=?", (cid,)).fetchone()
    if not c:
        raise AiError("후보가 없습니다", 404)
    if c["status"] == "trained":
        raise AiError("이미 학습에 쓴 후보는 고칠 수 없습니다", 409)
    old = c["label"]
    if species == old:
        return {"changed": False}
    undo_id = None
    if old != "background" and species != "background":
        obs = conn.execute("SELECT species, count, sub_ktsn FROM observations WHERE video_id=? AND retracted_at IS NULL"
                           " ORDER BY id", (c["video_id"],)).fetchall()
        if any(o["species"] == old for o in obs):
            items = [{"species": species if o["species"] == old else o["species"], "count": o["count"],
                      **({"sub": o["sub_ktsn"]} if o["sub_ktsn"] and o["species"] != old else {})} for o in obs]
            merged = {}                     # 0927: 한 줄 = (종, 세부 종) — 다른 종의 세부 종 줄(참매 · 새매)은 따로 둔다
            for it in items:
                m = merged.setdefault((it["species"], it.get("sub") or ""), dict(it))
                m["count"] = max(m["count"] or 0, it["count"] or 0)
            v = conn.execute("SELECT * FROM videos WHERE id=?", (c["video_id"],)).fetchone()
            r = reviewing.apply_review(conn, v, actor, status="confirmed", items=list(merged.values()),
                                       source="manual")
            undo_id = (r or {}).get("undo_id")
    if c["detection_id"]:
        try:
            boxes.set_species(conn, c["detection_id"], species, actor)
        except Exception:
            log.exception("후보 종 수정 — 박스 종 바꾸기 실패 cand=%s", cid)
    conn.execute("UPDATE train_candidates SET label=?, note=COALESCE(note||' · ','')||?, decided_by=?, decided_at=?"
                 " WHERE id=? AND status IN ('selected','excluded')", (species, f"종 수정 {old} → {species}",
                                                                       actor, now(), cid))
    from . import train
    train.on_change(conn, c["video_id"])
    conn.commit()
    return {"changed": True, "from": old, "to": species, "undo_id": undo_id}


def neighbors(conn, cid, k=5) -> dict:
    o = ops()
    b = cand_image(conn, cid, crop=True)
    from PIL import Image
    r = o.neighbors([Image.open(io.BytesIO(b)).convert("RGB")], k)
    top = r["items"][0] if r["items"] else []
    ver = r["version"]
    out = [{"ref": t["ref"], "label": t["label"], "label_ko": label_ko(t["label"]), "sim": t["sim"],
            "img": f"/api/ai/refs/{ver}/{t['ref']}.jpg" if t["img"] else None} for t in top]
    if top:
        conn.execute("UPDATE train_candidates SET ref_sim=?, ref_ver=? WHERE id=?", (top[0]["sim"], ver, cid))
        conn.commit()
    return {"version": ver, "items": out}


def sweep(conn, n=SWEEP_N) -> int:
    """대기 후보 중 아직 참조 DB와 안 잰 것을 재서 97% 이상이면 자동 제외(결정 28). GPU 서버가 없으면 건너뜀"""
    o = ops(required=False)
    if o is None or not o.status()["ready"]:
        return 0
    ver = o.status()["active"]
    rows = conn.execute("SELECT id FROM train_candidates WHERE status='pending' AND (ref_ver IS NULL OR ref_ver != ?)"
                        " ORDER BY score DESC LIMIT ?", (ver, n)).fetchall()
    if not rows:
        return 0
    from PIL import Image
    ids, crops = [], []
    for r in rows:
        try:
            crops.append(Image.open(io.BytesIO(cand_image(conn, r["id"], crop=True))).convert("RGB")); ids.append(r["id"])
        except AiError:
            conn.execute("UPDATE train_candidates SET ref_ver=? WHERE id=?", (ver, r["id"]))
    n_ex = 0
    if crops:
        try:
            res = o.neighbors(crops, 1)
        except Exception:
            log.exception("학습 후보 중복 검사 실패")
            return 0
        for cid, top in zip(ids, res["items"]):
            sim = top[0]["sim"] if top else None
            conn.execute("UPDATE train_candidates SET ref_sim=?, ref_ver=? WHERE id=?", (sim, res["version"], cid))
            if sim is not None and sim >= conf("dup_sim", DUP_SIM):
                conn.execute("UPDATE train_candidates SET status='excluded', note=?, decided_at=? WHERE id=?",
                             (f"학습 데이터와 {round(sim * 100)}% 비슷(자동)", now(), cid))
                n_ex += 1
    conn.commit()
    return n_ex


# ---------------------------------------------------------------- 18 학습 실행
def overview(conn) -> dict:
    o = ops(required=False)
    st = o.status() if o else {"ready": False, "loading": False, "error": "서버 모드가 아님", "active": None}
    out = {"available": o is not None, "status": st, "versions": [], "active": st.get("active")}
    if o is not None:
        try:
            v = o.versions()
            out["active"] = v["active"]
            out["versions"] = [_ver(i) for i in v["items"]]
        except Exception as e:
            out["status"]["error"] = str(e)
    act = next((x for x in out["versions"] if x["name"] == out["active"]), None)
    out["classes"] = len([c for c in (act or {}).get("classes", []) if c != "background"])
    out["n_total"] = (act or {}).get("n_total")
    out["selected"] = conn.execute("SELECT COUNT(*) c FROM train_candidates WHERE status='selected'").fetchone()["c"]
    out["pending"] = conn.execute("SELECT COUNT(*) c FROM train_candidates WHERE status='pending'").fetchone()["c"]
    out["task"] = task_public(TASK["cur"]) if TASK["cur"] else None
    out["per_old"] = st.get("per_old", 2)
    out["drop_warn"] = conf("drop_warn", DROP_WARN)
    out["eval_n"] = conf("eval_n", EVAL_N)
    out["new_min"] = conf("new_min", NEW_MIN)
    return out


def _ver(i):
    return {"name": i.get("name"), "created_at": i.get("created_at"), "base": i.get("base"), "note": i.get("note"),
            "added": i.get("added"), "removed": i.get("removed"), "n_total": i.get("n_total"),
            "classes": i.get("classes") or [], "per_class": i.get("per_class") or {}, "status": i.get("status"),
            "eval": i.get("eval"), "new_classes": i.get("new_classes") or [], "changes": i.get("changes") or [],
            "report": i.get("report"), "candidate_ids": i.get("candidate_ids") or [],
            "activated_at": i.get("activated_at"), "applied_by": i.get("applied_by")}


def plan(conn, base=None, per_old=None) -> dict:
    """① 학습 구성 — 종마다 현재 · 추가(선정 후보) · 제거(교체 규칙) · 학습 후"""
    o = ops()
    st = o.status()
    base = base or st["active"]
    per_old = int(per_old or st["per_old"])
    try:
        info = o.info(base)
    except KeyError:
        raise AiError("기반 버전이 없습니다", 404)
    cmap = _code_map(conn)
    add = {}
    for r in conn.execute("SELECT label, COUNT(*) c FROM train_candidates WHERE status='selected' GROUP BY label"):
        code = code_of(conn, r["label"], cmap)
        add[code] = add.get(code, 0) + r["c"]
    per = info.get("per_class") or {}
    rows = []
    for code in list(per) + [c for c in add if c not in per]:
        cur, a = per.get(code, 0), add.get(code, 0)
        new = code not in per
        rm = 0 if new or per_old <= 0 else min(a // per_old, max(0, cur - 1))
        if not a and not rm:
            continue
        rows.append({"code": code, "name": label_ko(code), "current": cur, "added": a, "removed": rm,
                     "after": cur + a - rm, "new": new, "few": new and a < conf("new_min", NEW_MIN)})
    rows.sort(key=lambda r: (r["code"] == "background", -r["added"], r["name"]))
    return {"base": base, "per_old": per_old, "rows": rows, "selected": sum(add.values()),
            "base_total": info.get("n_total"), "new_min": conf("new_min", NEW_MIN)}


def _selected(conn):
    return conn.execute("SELECT * FROM train_candidates WHERE status='selected' ORDER BY id").fetchall()


def eval_set(conn, classes, n=EVAL_N, exclude_videos=(), seed=0):
    """검증 자료 — 학습에 안 쓴 확정 개체(사람이 본 확정 영상의 AI 박스, 정답 = 박스 최종 종 또는 영상 한 종).
    클래스(참조 DB가 아는 종)만, 짧은 변 32px 이상. [(code, bgr crop)]"""
    from . import boxes, best
    cmap = _code_map(conn)
    cls = set(classes)
    obs = {}
    for o in conn.execute("SELECT video_id, species, source, verified_at FROM observations WHERE retracted_at IS NULL"):
        obs.setdefault(o["video_id"], []).append(o)
    vids = [v for v, os_ in obs.items() if v not in exclude_videos
            and not all(o["source"] == "batch" and not o["verified_at"] for o in os_)]
    pool = []
    for vid in vids:
        labels = {o["species"] for o in obs[vid] if o["species"] != EMPTY_SP}
        for d in conn.execute("SELECT * FROM detections WHERE video_id=? AND deleted_at IS NULL AND added_by IS NULL"
                              " AND w >= ? AND h >= ?", (vid, C.TRAIN_MIN_PX, C.TRAIN_MIN_PX)):
            lab = boxes.label(d) if d["final_cls"] else (next(iter(labels)) if len(labels) == 1 else None)
            if not lab:
                continue
            code = code_of(conn, lab, cmap)
            if code in cls:
                pool.append((vid, d["frame_idx"], code, d["x"], d["y"], d["w"], d["h"]))
    rnd = random.Random(seed)
    rnd.shuffle(pool)
    out, frames = [], {}
    for vid, fi, code, x, y, w, h in pool:
        if len(out) >= n:
            break
        key = (vid, fi)
        if key not in frames:
            v = conn.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
            p = best.frame_file(conn, v, fi) if v else None
            frames[key] = _read(p) if p else None
            if len(frames) > 64:
                frames.pop(next(iter(frames)))
        img = frames.get(key)
        if img is None:
            continue
        c = crop_bgr(img, {"x": x, "y": y, "w": w, "h": h})
        if c is not None:
            out.append((code, c))
    return out


# ---------------------------------------------------------------- 작업(학습 · 검증) — 한 번에 하나, 서버 메모리
TASK = {"cur": None, "lock": threading.Lock()}


def task_public(t):
    if not t:
        return None
    return {k: t[k] for k in ("id", "kind", "stage", "stage_label", "progress", "total", "error", "result",
                             "started_at", "finished_at", "done", "base", "version")}


def start_train(base=None, per_old=None, note="", actor=None, eval_n=None) -> dict:
    eval_n = eval_n or conf("eval_n", EVAL_N)
    conn = connect()
    o = ops()
    with TASK["lock"]:
        if TASK["cur"] and not TASK["cur"]["done"]:
            raise AiError("학습 · 검증이 이미 돌고 있습니다", 409)
        pl = plan(conn, base, per_old)
        if not pl["selected"]:
            raise AiError("선정한 후보가 없습니다 — 17 학습 후보에서 먼저 선정하세요")
        t = {"id": uuid.uuid4().hex[:12], "kind": "train", "stage": "queued", "stage_label": "대기", "progress": 0,
             "total": 0, "error": None, "result": None, "started_at": now(), "finished_at": None, "done": False,
             "base": pl["base"], "version": None}
        TASK["cur"] = t
    th = threading.Thread(target=_run_train, args=(t, pl, note, actor, eval_n), daemon=True)
    th.start()
    return task_public(t)


def _stage(t, key, label, total=0):
    t.update({"stage": key, "stage_label": label, "progress": 0, "total": total})


def _run_train(t, pl, note, actor, eval_n):
    conn = connect()
    o = ops()
    try:
        cmap = _code_map(conn)
        rows = _selected(conn)
        _stage(t, "crops", "선정 장면 준비", len(rows))
        crops, labels, jpgs, used, vids = [], [], [], [], set()
        for i, r in enumerate(rows):
            p = _img_path(r["img_path"])
            img = _read(p) if p else None
            c = crop_bgr(img, json.loads(r["bbox"] or "{}")) if img is not None else None
            t["progress"] = i + 1
            if c is None:
                continue
            crops.append(to_pil(c)); labels.append(code_of(conn, r["label"], cmap)); jpgs.append(jpeg(c, 90))
            used.append(r["id"]); vids.add(r["video_id"])
        if not crops:
            raise AiError("선정 후보의 그림을 읽지 못했습니다")
        _stage(t, "embed", "특징값 계산", len(crops))
        emb = o.embed(crops, lambda n: t.__setitem__("progress", n))
        _stage(t, "create", "후보 버전 만들기", 1)
        name, info = o.create(pl["base"], emb, labels, pl["per_old"], note=note or f"선정 {len(crops)}장", crops=jpgs)
        o.update_info(name, {"candidate_ids": used, "created_by": actor})
        t["version"] = name
        # 검증 — 학습에 쓴 영상은 뺀다
        _stage(t, "evalset", "검증 자료 준비", eval_n)
        ev = eval_set(conn, set(o.info(pl["base"])["classes"]), eval_n, exclude_videos=vids)
        t["progress"] = len(ev)
        report = None
        if ev:
            _stage(t, "eval", "검증", len(ev))
            ev_emb = o.embed([to_pil(c) for _, c in ev], lambda n: t.__setitem__("progress", n))
            truth = [code for code, _ in ev]
            res = o.evaluate(ev_emb, truth, [pl["base"], name])
            report = _report(res, pl["base"], name, len(ev))
            o.update_info(name, {"report": report})
        t["result"] = {"version": name, "base": pl["base"], "added": info.get("added"), "removed": info.get("removed"),
                       "n_total": info.get("n_total"), "report": report, "used": len(used)}
        _stage(t, "done", "끝", 1); t["progress"] = 1
    except Exception as e:
        log.exception("학습 · 검증 실패")
        t["error"] = str(e)
        t["stage_label"] = "실패"
    finally:
        t["done"] = True
        t["finished_at"] = now()


def _report(res, base, cand, n):
    a, b = res.get(base) or {}, res.get(cand) or {}
    names = sorted(set(a.get("per_class", {})) | set(b.get("per_class", {})),
                   key=lambda c: (c == "background", -((b.get("per_class", {}).get(c) or {}).get("n") or 0)))
    rows = []
    for c in names:
        pa, pb = (a.get("per_class") or {}).get(c) or {}, (b.get("per_class") or {}).get(c) or {}
        d = round(pb["acc"] - pa["acc"], 1) if pa.get("acc") is not None and pb.get("acc") is not None else None
        rows.append({"code": c, "name": label_ko(c), "n": pb.get("n") or pa.get("n"), "base": pa.get("acc"),
                     "cand": pb.get("acc"), "diff": d})
    warn = conf("drop_warn", DROP_WARN)
    drops = [r for r in rows if r["diff"] is not None and r["diff"] < warn]
    worst = min((r for r in rows if r["diff"] is not None), key=lambda r: r["diff"], default=None)
    return {"n": n, "base": base, "cand": cand, "acc_base": a.get("acc"), "acc_cand": b.get("acc"),
            "acc_diff": round(b["acc"] - a["acc"], 1) if a.get("acc") is not None and b.get("acc") is not None else None,
            "rows": rows, "drops": [r["name"] for r in drops], "worst": worst, "warn": warn}


def apply(conn, name, actor) -> dict:
    """[v1.x 적용] — 후보 버전을 사용 중으로. 쓴 후보는 학습 완료"""
    o = ops()
    try:
        info = o.info(name)
    except KeyError:
        raise AiError("버전이 없습니다", 404)
    prev = o.activate(name)
    o.update_info(name, {"applied_by": actor})
    ids = info.get("candidate_ids") or []
    if info.get("status") == "candidate" and ids:
        q = ",".join("?" * len(ids))
        conn.execute(f"UPDATE train_candidates SET status='trained', model_version=?, decided_at=? WHERE id IN ({q})"
                     " AND status='selected'", (name, now(), *ids))
        conn.commit()
    return {"active": name, "previous": prev, "trained": len(ids)}


def discard(conn, name) -> dict:
    """[적용 안 함] — 후보 버전을 지운다(선정 상태 유지)"""
    o = ops()
    try:
        info = o.info(name)
    except KeyError:
        raise AiError("버전이 없습니다", 404)
    if info.get("status") != "candidate":
        raise AiError("적용하지 않은 후보 버전만 지울 수 있습니다", 409)
    o.delete(name)
    if TASK["cur"] and TASK["cur"].get("version") == name:
        TASK["cur"] = None
    return {"deleted": name}


def revert(conn, name, actor) -> dict:
    """[이 버전으로 되돌리기] — 예전 버전을 다시 사용 중으로(어떤 버전도 지우지 않음)"""
    o = ops()
    try:
        info = o.info(name)
    except KeyError:
        raise AiError("버전이 없습니다", 404)
    if info.get("status") == "candidate":
        raise AiError("후보 버전은 [적용]으로", 409)
    prev = o.activate(name)
    return {"active": name, "previous": prev}


def species_of(name=None) -> dict:
    """[학습한 종 보기] — 버전의 종별 학습 장면 수"""
    o = ops()
    name = name or o.status()["active"]
    i = o.info(name)
    per = i.get("per_class") or {}
    rows = sorted(({"code": c, "name": label_ko(c), "n": n} for c, n in per.items()),
                  key=lambda r: (r["code"] == "background", -r["n"]))
    return {"version": name, "rows": rows, "n_total": i.get("n_total")}


def runs(conn, limit=200) -> list:
    """판독 기록 — 업로드 하나 = 판독 한 번. 모델 = 그 업로드 영상의 ai_version"""
    out = []
    cams = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}
    for u in conn.execute("SELECT * FROM uploads ORDER BY id DESC LIMIT ?", (limit,)):
        v = conn.execute("SELECT COUNT(*) n, MIN(substr(shot_at,1,10)) a, MAX(substr(shot_at,1,10)) b,"
                         " GROUP_CONCAT(DISTINCT COALESCE(NULLIF(ai_version,''),'v1.0')) vers,"
                         " GROUP_CONCAT(DISTINCT camera_id) cams FROM videos WHERE upload_id=?", (u["id"],)).fetchone()
        cn = sorted({cams.get(int(c)) for c in (v["cams"] or "").split(",") if c and c.isdigit() and cams.get(int(c))})
        out.append({"id": u["id"], "created_at": u["created_at"], "cameras": cn, "n": v["n"] or u["n_videos"] or 0,
                    "from": v["a"], "to": v["b"], "versions": sorted((v["vers"] or "").split(",")) if v["n"] else [],
                    "status": u["status"]})
    return out
