"""벡터 DB 후보(크롭) 제출 -> 승인 -> 모델 반영 (능동학습 루프).

흐름
  1. 검토 담당이 프레임의 박스를 클릭해 "벡터 후보" 로 제출  (staged.pending)
  2. 승인 담당이 크롭을 보고 승인/반려                        (approved/rejected)
  3. 승인분을 모아 기존 모델에 추가한 "새 버전" 생성           (merged)
크롭 이미지는 제출 시 저장하지 않고 프레임 원본 + 좌표만 기록한다
(모의 환경에는 PIL 이 없을 수 있고, 임베딩은 어차피 반영 시점에 하므로).
"""
import json, re
from pathlib import Path
from fastapi import HTTPException

from .config import cfg
from .db import connect, now, log
# species.merge 는 아래 모델 반영 함수 def merge() 와 이름이 겹치므로 별칭으로 가져온다
from .species import kor, KOR, selectable, stageable, STAGE_ONLY
from .species import merge as sp_merge
from . import pipeline as P
from .modelstore import inspect
from . import vectordb

_SAFE = re.compile(r'[\\/:*?"<>|\s]+')


def _frame_of(conn, video_id: int, frame_idx: int):
    """영상 1개의 특정 프레임 메타를 꺼낸다 (제출 경로 두 곳이 함께 쓴다)"""
    v = conn.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    if not v:
        raise HTTPException(404, "없는 영상")
    try:
        meta = json.loads(v["anomaly_json"] or "{}")
    except Exception:
        meta = {}
    fr = next((f for f in meta.get("frames", []) if f.get("idx") == frame_idx), None)
    if not fr:
        raise HTTPException(400, "프레임 정보가 없습니다")
    return v, meta, fr


# ------------------------------------------------------------------
# 사람이 직접 그린 박스 제출 (_revised0807 추가 기능)
#   AI 가 아예 못 잡은 개체를 사람이 끌어서 표시하고 종을 지정한다.
#   저장 형식은 기존 제출과 같아서 [벡터 승인]·모델 반영이 그대로 동작한다.
# ------------------------------------------------------------------
def submit_manual(user_id: int, video_id: int, frame_idx: int, box: dict,
                  species: str, note: str = "") -> dict:
    species = sp_merge((species or "").strip())
    if not species:
        raise HTTPException(400, "종을 선택하세요")
    if not stageable(species):
        raise HTTPException(400, f"'{kor(species)}' 은(는) 모델 내부 클래스라 제출할 수 없습니다")
    conn = connect()
    v, meta, fr = _frame_of(conn, video_id, frame_idx)

    W, H = fr.get("W"), fr.get("H")
    try:
        x, y, w, h = (int(round(float(box[k]))) for k in ("x", "y", "w", "h"))
    except Exception:
        raise HTTPException(400, "박스 좌표가 올바르지 않습니다")
    # 화면에서 끌어 그린 좌표라 프레임 밖으로 삐져나갈 수 있다. 잘라서 담는다.
    if W and H:
        x = max(0, min(x, W - 1)); y = max(0, min(y, H - 1))
        w = max(1, min(w, W - x)); h = max(1, min(h, H - y))
    if w < 8 or h < 8:
        raise HTTPException(400, "박스가 너무 작습니다 (가로·세로 8픽셀 이상)")

    sub = meta.get("sub", "")
    bbox = {"x": x, "y": y, "w": w, "h": h, "W": W, "H": H,
            "img": f"{sub}/{fr.get('R') or fr.get('L')}",
            "img_clean": (f"{sub}/{fr['C']}" if fr.get("C") else None),
            "cls": None, "cls_conf": None,
            "manual": True}          # 사람이 직접 그린 박스라는 표시
    bbox_s = json.dumps(bbox, ensure_ascii=False)

    dup = conn.execute(
        "SELECT id,status FROM staged WHERE video_id=? AND frame_idx=? AND bbox_json=?"
        " AND status IN ('pending','approved','merged')",
        (video_id, frame_idx, bbox_s)).fetchone()
    if dup:
        raise HTTPException(400, "같은 박스가 이미 제출되어 있습니다")

    cur = conn.execute(
        "INSERT INTO staged(video_id,video_name,frame_idx,bbox_json,proposed_species,"
        "note,status,submitted_by,submitted_at) VALUES(?,?,?,?,?,?,'pending',?,?)",
        (video_id, v["filename"], frame_idx, bbox_s, species,
         (note or "").strip() or "직접 그림", user_id, now()))
    log(conn, user_id, "stage_submit_manual", "staged", cur.lastrowid,
        f"{v['filename']} f{frame_idx} 직접 그림 → {kor(species)}")
    return {"id": cur.lastrowid, "species_ko": kor(species), "box": bbox}


def list_manual(video_id: int, frame_idx: int) -> list:
    """그 프레임에 사람이 그려 제출한 박스들 (화면에 다시 그려주기 위해)"""
    conn = connect()
    rows = conn.execute(
        "SELECT id,bbox_json,proposed_species,status FROM staged"
        " WHERE video_id=? AND frame_idx=? AND status IN ('pending','approved','merged')",
        (video_id, frame_idx)).fetchall()
    out = []
    for r in rows:
        try:
            b = json.loads(r["bbox_json"] or "{}")
        except Exception:
            continue
        if not b.get("manual"):
            continue
        out.append({"staged_id": r["id"], "status": r["status"],
                    "species": r["proposed_species"],
                    "species_ko": kor(r["proposed_species"]),
                    "x": b.get("x"), "y": b.get("y"),
                    "w": b.get("w"), "h": b.get("h")})
    return out


# ------------------------------------------------------------------
# 제출 (검토 담당)
# ------------------------------------------------------------------
def submit(user_id: int, video_id: int, frame_idx: int, box_idx: int,
           species: str, note: str = "") -> dict:
    species = sp_merge((species or "").strip())
    if not species:
        raise HTTPException(400, "종을 선택하세요")
    if not stageable(species):
        raise HTTPException(400, f"'{kor(species)}' 은(는) 모델 내부 클래스라 제출할 수 없습니다")
    conn = connect()
    v = conn.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    if not v:
        raise HTTPException(404, "없는 영상")
    try:
        meta = json.loads(v["anomaly_json"] or "{}")
    except Exception:
        meta = {}
    fr = next((f for f in meta.get("frames", []) if f.get("idx") == frame_idx), None)
    if not fr:
        raise HTTPException(400, "프레임 정보가 없습니다")
    boxes = fr.get("boxes", [])
    if not (0 <= box_idx < len(boxes)):
        raise HTTPException(400, "박스 정보가 없습니다")
    b = boxes[box_idx]

    sub = meta.get("sub", "")
    bbox = {"x": b["x"], "y": b["y"], "w": b["w"], "h": b["h"],
            "W": fr.get("W"), "H": fr.get("H"),
            # img       : 화면에 보여줄 이미지 (박스가 그려져 있음)
            # img_clean : 임베딩용 원본 프레임 (아무것도 안 그려짐)
            "img": f"{sub}/{fr.get('R') or fr.get('L')}",
            "img_clean": (f"{sub}/{fr['C']}" if fr.get("C") else None),
            "cls": b.get("cls"), "cls_conf": b.get("cls_conf")}
    bbox_s = json.dumps(bbox, ensure_ascii=False)

    dup = conn.execute(
        "SELECT id,status FROM staged WHERE video_id=? AND frame_idx=? AND bbox_json=?"
        " AND status IN ('pending','approved','merged')",
        (video_id, frame_idx, bbox_s)).fetchone()
    if dup:
        st = {"pending": "승인 대기 중", "approved": "이미 승인됨", "merged": "이미 모델에 반영됨"}
        raise HTTPException(400, f"이미 제출된 박스입니다 ({st.get(dup['status'], dup['status'])})")

    cur = conn.execute(
        "INSERT INTO staged(video_id,video_name,frame_idx,bbox_json,proposed_species,"
        "note,status,submitted_by,submitted_at) VALUES(?,?,?,?,?,?,'pending',?,?)",
        (video_id, v["filename"], frame_idx, bbox_s, species, note or None, user_id, now()))
    log(conn, user_id, "stage_submit", "staged", cur.lastrowid,
        f"{v['filename']} f{frame_idx} → {kor(species)}")
    return {"id": cur.lastrowid, "species_ko": kor(species)}


# ------------------------------------------------------------------
# 조회
# ------------------------------------------------------------------
def _row_out(r, users):
    d = dict(r)
    try:
        d["bbox"] = json.loads(d.pop("bbox_json") or "{}")
    except Exception:
        d["bbox"] = {}
    d["img_url"] = "/frames/" + d["bbox"].get("img", "") if d["bbox"].get("img") else None
    d["species_ko"] = kor(d["proposed_species"])
    d["ai_ko"] = kor(d["bbox"].get("cls")) if d["bbox"].get("cls") else None
    d["submitter"] = users.get(d.get("submitted_by"))
    d["reviewer"] = users.get(d.get("reviewed_by"))
    return d


def list_staged(status: str = "") -> list:
    conn = connect()
    users = {u["id"]: u["display_name"]
             for u in conn.execute("SELECT id,display_name FROM users")}
    q = "SELECT * FROM staged"
    args = []
    if status:
        q += " WHERE status=?"; args.append(status)
    q += " ORDER BY id DESC LIMIT 500"
    return [_row_out(r, users) for r in conn.execute(q, args).fetchall()]


def summary() -> dict:
    conn = connect()
    st = {"pending": 0, "approved": 0, "rejected": 0, "merged": 0}
    for r in conn.execute("SELECT status, COUNT(*) c FROM staged GROUP BY status"):
        if r["status"] in st:
            st[r["status"]] = r["c"]
    by_sp = [{"species": r["proposed_species"], "species_ko": kor(r["proposed_species"]),
              "count": r["c"]}
             for r in conn.execute(
                 "SELECT proposed_species, COUNT(*) c FROM staged"
                 " WHERE status='approved' GROUP BY proposed_species ORDER BY c DESC")]
    return {**st, "approved_by_species": by_sp}


# ------------------------------------------------------------------
# 승인 / 반려 / 취소 (승인 담당)
# ------------------------------------------------------------------
def decide(user_id: int, staged_id: int, action: str,
           species: str = None, note: str = "") -> dict:
    to = {"approve": "approved", "reject": "rejected", "reset": "pending"}.get(action)
    if not to:
        raise HTTPException(400, "알 수 없는 동작")
    conn = connect()
    r = conn.execute("SELECT * FROM staged WHERE id=?", (staged_id,)).fetchone()
    if not r:
        raise HTTPException(404, "없는 항목")
    if r["status"] == "merged":
        raise HTTPException(400, "이미 모델에 반영된 항목은 바꿀 수 없습니다")
    sp = (species or "").strip() or r["proposed_species"]
    conn.execute(
        "UPDATE staged SET status=?, proposed_species=?, reviewed_by=?, reviewed_at=?,"
        " review_note=? WHERE id=?",
        (to, sp, user_id if to != "pending" else None,
         now() if to != "pending" else None, note or None, staged_id))
    log(conn, user_id, f"stage_{action}", "staged", staged_id,
        f"{r['video_name']} f{r['frame_idx']} {kor(sp)}")
    return {"id": staged_id, "status": to, "species_ko": kor(sp)}


def remove(user: dict, staged_id: int) -> dict:
    conn = connect()
    r = conn.execute("SELECT * FROM staged WHERE id=?", (staged_id,)).fetchone()
    if not r:
        raise HTTPException(404, "없는 항목")
    if r["status"] != "pending":
        raise HTTPException(400, "승인 대기 상태만 취소할 수 있습니다")
    if r["submitted_by"] != user["id"] and user["role"] != "admin":
        raise HTTPException(403, "본인이 제출한 항목만 취소할 수 있습니다")
    conn.execute("DELETE FROM staged WHERE id=?", (staged_id,))
    log(conn, user["id"], "stage_delete", "staged", staged_id,
        f"{r['video_name']} f{r['frame_idx']}")
    return {"ok": True}


# ------------------------------------------------------------------
# 모델 반영 (새 버전 생성)
# ------------------------------------------------------------------
def _frame_abs_path(conn, bbox: dict, key: str = "img"):
    """bbox[key] = "{sub}/{영상명}/fNNN_R.jpg" → 실제 파일 경로"""
    img = bbox.get(key) or ""
    sub, _, rel = img.partition("/")
    if not rel:
        return None
    if sub.startswith("ext"):                     # 가져온 결과: 원본 폴더 참조
        try:
            rid = int(sub[3:])
        except ValueError:
            return None
        r = conn.execute("SELECT import_path FROM runs WHERE id=?", (rid,)).fetchone()
        if not r or not r["import_path"]:
            return None
        return cfg.import_root(r["import_path"]) / "frames" / rel
    p = cfg.frames_dir / sub / rel
    if not p.exists():
        from .archive import virtual_frame        # C3: 서버 판독 프레임은 보관소에
        p = virtual_frame(rel) or p
    return p


def _embed_env() -> dict:
    """실제 임베딩 가능 여부와 사유"""
    deps = P.check_deps()
    dino_ok = bool(cfg.dino_model_dir and Path(cfg.dino_model_dir).exists())
    missing = [k for k in ("numpy", "pillow", "torch", "transformers") if not deps.get(k)]
    can_real = deps.get("torch") and deps.get("transformers") \
        and deps.get("pillow") and deps.get("numpy") and dino_ok
    reason = ""
    if missing:
        reason = "미설치: " + ", ".join(missing)
    elif not dino_ok:
        reason = "DINOv3 폴더가 없습니다 (설정에서 지정)"
    return {"can_real": bool(can_real), "reason": reason,
            "has_numpy": bool(deps.get("numpy")), "mock_allowed": cfg.mock_pipeline}


def _next_version(cur: str) -> str:
    m = re.fullmatch(r"[vV](\d+)", (cur or "").strip())
    return f"v{int(m.group(1)) + 1}" if m else (cur or "v1") + "-2"


def merge_preview(model_id: int) -> dict:
    conn = connect()
    m = conn.execute("SELECT * FROM models WHERE id=?", (model_id,)).fetchone()
    if not m:
        raise HTTPException(404, "없는 모델")
    info = inspect(m["path"])
    classes = set(info["classes"])
    rows = conn.execute(
        "SELECT proposed_species, COUNT(*) c FROM staged"
        " WHERE status='approved' GROUP BY proposed_species ORDER BY c DESC").fetchall()
    thr = int(cfg.policy.get("new_class_threshold", 300) or 300)
    per = [{"species": r["proposed_species"], "species_ko": kor(r["proposed_species"]),
            "count": r["c"], "is_new": r["proposed_species"] not in classes,
            "new_candidate": r["proposed_species"] not in classes and r["c"] >= thr}
           for r in rows]
    env = _embed_env()
    return {"model": {"id": m["id"], "name": m["name"], "version": m["version"],
                      "ok": info["ok"], "n_vectors": info["n_vectors"]},
            "approved": sum(p["count"] for p in per), "per_species": per,
            "new_classes": [p for p in per if p["is_new"]],
            "new_class_threshold": thr,
            "suggest_version": _next_version(m["version"]),
            "replace_new_per_old": int(cfg.policy.get("replace_new_per_old", 0) or 0),
            **env}


def merge(user_id: int, model_id: int, version: str, note: str = "") -> dict:
    version = (version or "").strip()
    if not version:
        raise HTTPException(400, "새 버전 이름을 입력하세요")
    conn = connect()
    m = conn.execute("SELECT * FROM models WHERE id=?", (model_id,)).fetchone()
    if not m:
        raise HTTPException(404, "없는 모델")
    info = inspect(m["path"])
    if not info["ok"]:
        raise HTTPException(400, f"기준 모델에 문제가 있습니다: {info.get('error') or ', '.join(info['missing'])}")
    if conn.execute("SELECT id FROM models WHERE name=? AND version=?",
                    (m["name"], version)).fetchone():
        raise HTTPException(400, f"{m['name']} {version} 은 이미 있습니다. 다른 버전 이름을 쓰세요")

    approved = conn.execute("SELECT * FROM staged WHERE status='approved' ORDER BY id").fetchall()
    if not approved:
        raise HTTPException(400, "승인된 후보가 없습니다")

    env = _embed_env()
    if not env["can_real"] and not env["mock_allowed"]:
        raise HTTPException(400, f"실서버(GPU)에서만 반영할 수 있습니다 ({env['reason']})")
    if not env["has_numpy"]:
        raise HTTPException(400, "numpy 가 필요합니다:  pip install numpy")
    embed_real = env["can_real"]

    # 프레임 이미지 확인 (실제 임베딩 시 필수, 모의는 좌표만 사용)
    items, skipped, dirty = [], [], 0
    for r in approved:
        try:
            bbox = json.loads(r["bbox_json"] or "{}")
        except Exception:
            bbox = {}
        # 임베딩은 반드시 '아무것도 그려지지 않은' 프레임에서 잘라야 한다.
        img = _frame_abs_path(conn, bbox, "img_clean")
        clean = bool(img and img.exists())
        if not clean:                      # 예전 실행에는 깨끗한 프레임이 없다
            img = _frame_abs_path(conn, bbox, "img")
            dirty += 1
        if embed_real and not (img and img.exists()):
            skipped.append(r["id"])
            continue
        items.append({"row_id": r["id"], "species": r["proposed_species"],
                      "image": str(img) if img else None, "bbox": bbox,
                      "clean": clean})
    if not items:
        raise HTTPException(400, "프레임 이미지를 찾을 수 없어 반영할 항목이 없습니다"
                                 " (프레임 폴더가 삭제되었을 수 있습니다)")

    out_dir = cfg.models_dir / _SAFE.sub("_", f"{m['name']}_{version}")
    if out_dir.exists() and any(out_dir.iterdir()):
        raise HTTPException(400, f"폴더가 이미 있습니다: {out_dir}")

    try:
        res = vectordb.merge_into_new_version(
            m["path"], items, out_dir, cfg.policy,
            embed_real=embed_real, dino_dir=cfg.dino_model_dir)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"반영 실패: {e}")

    auto_note = (f"승인 크롭 {res['added']}개 반영 (기준 {m['version']}"
                 f"{', 과거 ' + str(res['removed']) + '개 교체' if res['removed'] else ''})"
                 + (f" [주의: {dirty}개는 박스가 그려진 프레임에서 잘랐습니다]" if dirty else "")
                 + (" [모의 벡터 - 테스트용]" if res["mock"] else ""))
    cur = conn.execute(
        "INSERT INTO models(name,version,path,classes_json,n_vectors,note,"
        "created_by,created_at,is_active) VALUES(?,?,?,?,?,?,?,?,1)",
        (m["name"], version, str(out_dir),
         json.dumps(res["classes"], ensure_ascii=False), res["n_vectors"],
         (note + " · " if note else "") + auto_note, user_id, now()))
    new_id = cur.lastrowid
    conn.executemany(
        "UPDATE staged SET status='merged', merged_model_id=? WHERE id=?",
        [(new_id, it["row_id"]) for it in items])
    conn.commit()
    log(conn, user_id, "model_merge", "model", new_id,
        f"{m['name']} {version} · +{res['added']}"
        f"{' · 신규클래스 ' + ','.join(kor(c) for c in res['new_classes']) if res['new_classes'] else ''}"
        + (" · 모의" if res["mock"] else ""))
    return {"model_id": new_id, "name": m["name"], "version": version,
            "path": str(out_dir), "skipped": len(skipped), **res}


def species_options(model_id: int = None) -> list:
    """제출/승인 화면의 종 선택 목록: 모델 클래스 + 알려진 전체 클래스"""
    in_model = set()
    if model_id:
        conn = connect()
        m = conn.execute("SELECT path FROM models WHERE id=?", (model_id,)).fetchone()
        if m:
            in_model = set(inspect(m["path"])["classes"])
    # 내부 전용 클래스(배경 / 물그림자 / 야간오리)는 사람이 고를 수 없다.
    # 야간오리는 오리와 같은 종이라 목록에 두 번 나오면 안 된다.
    codes = sorted({sp_merge(c) for c in (set(KOR) | in_model) if selectable(c)})
    out = [{"code": c, "ko": kor(c), "in_model": c in in_model, "negative": False}
           for c in codes]
    out.sort(key=lambda o: (not o["in_model"], o["ko"]))
    # 오탐 교정용(나뭇가지·물결 등을 배경으로 되돌리기)은 종 목록과 섞이면
    # 실수로 고르기 쉬우므로 맨 끝에 따로 둔다.
    out += [{"code": c, "ko": f"{kor(c)}(동물 아님)", "in_model": c in in_model,
             "negative": True} for c in sorted(STAGE_ONLY)]
    return out
