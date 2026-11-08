"""S4: 학습 후보 자동 수집 — 확정하는 순간 AI 가 틀렸거나 헷갈린 장면을 정답과 함께 모은다(16 화면 재료).

「학습」 = 참조 DB(종 이름이 붙은 특징값 모음)에 새 예시를 더한 새 버전(S6). 그 재료를 여기서 모은다.
사유 5종(UI 기획안):
  wrong  틀린 장면 — AI 종 ≠ 확정 종
  newsp  신규 종 — 확정 종이 이 모델이 아는 종이 아님(「기타(직접 입력)」 포함)
  unsure 헷갈린 장면 — 같은 종으로 확정됐지만 AI 확신 < 70%
  fp     오검출 — 작업자가 박스를 삭제했거나 빈영상으로 확정(정답 = background)
  miss   미검출 보완 — 작업자가 직접 그린 박스
트랙(한 개체)마다 위치 · 크기 · 시점이 서로 가장 다른 프레임 최대 3장.
제외: 보류 중 · 사람이 안 본 일괄 확정분(결과 일람 [확인] 뒤에는 포함) · 32px 미만 · 이미 모은 것과 거의 같은 장면.
「거의 같은 장면」(2026-09-24 결정): PC 에는 DINOv3 가 없으므로 박스 영역의 이미지 지문(dHash 64비트)으로
명백한 중복만 거른다(차이 3비트 이하). 참조 DB 전체와의 97% 유사 비교는 GPU 서버(S7)가 한다.
정렬(score): 틀림 > 신규 > 헷갈림 > 오검출 > 미검출, 같은 사유 안에서는 확신이 낮을수록 앞.

수집은 영상 단위로 다시 계산한다 — 확정 · 수정 · 박스 수정 · 되돌리기 때마다 그 영상의 대기(pending) 후보를
지우고 새로 모은다. 관리자가 이미 선정(selected)했거나 학습(trained)한 후보는 건드리지 않는다.
"""
import json
import logging
from pathlib import Path

from . import codes as C
from .db import now
from .species import display, kor, merge, EMPTY_SP, EXCLUDE_FROM_COUNT, KOR

log = logging.getLogger("camtrap.train")
BACKGROUND = "background"
_SKIP_AI = {KOR[c] for c in EXCLUDE_FROM_COUNT}


def _known(conn, run_id):
    """이 판독 모델이 아는 종(한국어) · 모델 버전 이름"""
    r = conn.execute("SELECT m.name, m.version, m.classes_json FROM runs r LEFT JOIN models m ON m.id=r.model_id"
                     " WHERE r.id=?", (run_id,)).fetchone()
    codes = []
    try:
        codes = json.loads(r["classes_json"] or "[]") if r else []
    except Exception:
        pass
    if not codes:
        codes = [x["code"] for x in conn.execute("SELECT code FROM species_master WHERE code IS NOT NULL")]
    ver = f"{r['name']} {r['version']}" if r and r["name"] else None
    return {kor(merge(c)) for c in codes}, ver


def _dhash(path, box):
    """박스 영역의 64비트 지문(16진수). 실패하면 None"""
    try:
        import cv2
        import numpy as np
        img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return None
        x, y, w, h = [int(round(v)) for v in box]
        crop = img[max(0, y):y + h, max(0, x):x + w]
        if crop.size == 0:
            return None
        s = cv2.resize(crop, (9, 8), interpolation=cv2.INTER_AREA)
        bits = (s[:, 1:] > s[:, :-1]).flatten()
        return "%016x" % int("".join("1" if b else "0" for b in bits), 2)
    except Exception:
        return None


def _ham(a, b):
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def _diverse(samples, k):
    """서로 가장 다른 표본 k 개 — 확신 가장 높은 것에서 시작해 (시점, 중심, 크기)가 먼 것을 차례로"""
    if len(samples) <= k:
        return samples
    n = max(s["f"] for s in samples) or 1

    def vec(s):
        x, y, w, h = s["box"]
        return (s["f"] / n, x + w / 2, y + h / 2, w, h)
    first = max(samples, key=lambda s: s.get("conf") or 0)
    pick = [first]
    while len(pick) < k:
        best = max((s for s in samples if s not in pick),
                   key=lambda s: min(sum((a - b) ** 2 for a, b in zip(vec(s), vec(p))) for p in pick))
        pick.append(best)
    return pick


def _clear(conn, vid):
    conn.execute("DELETE FROM train_candidates WHERE video_id=? AND status='pending'", (vid,))


def collect(conn, vid, grp=None) -> int:
    """영상 한 편의 학습 후보를 (다시) 모은다. 커밋은 부르는 쪽. 반환 = 새로 넣은 수"""
    from . import tracks, boxes
    from .thumbs import clean_frame
    v = conn.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
    if not v:
        return 0
    _clear(conn, vid)
    if (v["status"] or "pending") != "confirmed":           # 미검수 · 보류 중 · 확정 취소
        return 0
    obs = conn.execute("SELECT species, source, verified_at FROM observations WHERE video_id=?"
                       " AND retracted_at IS NULL", (vid,)).fetchall()
    if not obs or all(o["source"] == "batch" and not o["verified_at"] for o in obs):
        return 0                                             # 사람이 안 본 일괄 확정분
    labels = {o["species"] for o in obs if o["species"] != EMPTY_SP}
    empty_confirmed = not labels
    known, ver = _known(conn, v["run_id"])
    try:
        meta = json.loads(v["anomaly_json"] or "{}")
    except Exception:
        meta = {}
    frames = {f.get("idx"): f for f in meta.get("frames") or []}
    dmap, added = boxes.det_map(conn, vid)
    tr = tracks.build(meta)["tracks"]
    plan = []                                                # (reason, label, ai_sp, ai_conf, track_id, samples)
    for t in tr:
        ss = []
        for s in t["samples"]:
            fr = frames.get(s["f"]) or {}
            W, H = fr.get("W") or 1920, fr.get("H") or 1080
            bx = s["box"]
            det = dmap.get((s["f"], s.get("bi")))
            ss.append({"f": s["f"], "conf": s.get("conf"), "box": (bx[0] * W, bx[1] * H, bx[2] * W, bx[3] * H),
                       "det": det, "W": W, "H": H})
        ai_sp = display(merge(t["sp"]), None) if t.get("sp") else None
        if not ai_sp or ai_sp in _SKIP_AI:
            continue
        dets = [s["det"] for s in ss if s["det"] is not None]
        finals = [boxes.label(d) for d in dets if d["final_cls"] and not d["deleted_at"]]
        deleted_all = bool(dets) and all(d["deleted_at"] for d in dets)
        conf = t.get("conf_mean")
        if deleted_all or empty_confirmed:
            plan.append(("fp", BACKGROUND, ai_sp, conf, t["id"], ss))
            continue
        ss = [s for s in ss if not (s["det"] is not None and s["det"]["deleted_at"])]
        if finals:
            label = max(set(finals), key=finals.count)
        elif len(labels) == 1:
            label = next(iter(labels))
        elif ai_sp in labels:
            label = ai_sp
        else:
            continue                                         # 여러 종 영상에서 이 개체의 정답을 모름
        if label not in known:
            reason = "newsp"
        elif label != ai_sp:
            reason = "wrong"
        elif conf is not None and conf < C.TRAIN_UNSURE_CONF:
            reason = "unsure"
        else:
            continue
        plan.append((reason, label, ai_sp, conf, t["id"], ss))
    for d in added:                                          # 사람이 그린 박스
        if d["deleted_at"]:
            continue
        fr = frames.get(d["frame_idx"]) or {}
        plan.append(("miss", boxes.label(d), None, None, -d["id"],
                     [{"f": d["frame_idx"], "conf": None, "box": (d["x"], d["y"], d["w"], d["h"]), "det": d,
                       "W": fr.get("W") or 1920, "H": fr.get("H") or 1080}]))
    if not plan:
        return 0
    have = {}
    for r in conn.execute("SELECT label, phash FROM train_candidates WHERE phash IS NOT NULL"
                          " AND status IN ('pending','selected','trained')"):
        have.setdefault(r["label"], []).append(r["phash"])
    n, t0 = 0, now()
    for reason, label, ai_sp, conf, tid, ss in plan:
        ok_ss = [s for s in ss if min(s["box"][2], s["box"][3]) >= C.TRAIN_MIN_PX]
        for s in _diverse(ok_ss, C.TRAIN_FRAMES_PER_TRACK):
            cf = clean_frame(conn, v, s["f"])
            if not cf:
                continue
            ph = _dhash(cf[2], s["box"])
            sim = None
            if ph:
                ds = [_ham(ph, x) for x in have.get(label, [])]
                if ds and min(ds) <= C.TRAIN_DUP_BITS:
                    continue                                 # 이미 모은 것과 거의 같은 장면
                sim = round(1 - min(ds) / 64, 3) if ds else None
                have.setdefault(label, []).append(ph)
            score = C.TRAIN_REASON_RANK[reason] + (1 - (s["conf"] if s["conf"] is not None else 1)) * 0.5
            x, y, w, h = s["box"]
            cur = conn.execute(
                "INSERT OR IGNORE INTO train_candidates(video_id, frame_idx, track_id, detection_id, bbox, img_path,"
                " reason, ai_species, ai_conf, label, score, dup_sim, status, model_version, created_at,"
                " change_grp, phash) VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'pending',?,?,?,?)",
                (vid, s["f"], tid, s["det"]["id"] if s["det"] is not None else None,
                 json.dumps({"x": round(x), "y": round(y), "w": round(w), "h": round(h), "W": s["W"], "H": s["H"]}),
                 f"{cf[0]}/{cf[1]}", reason, ai_sp, round(conf, 3) if conf is not None else None, label,
                 round(score, 3), sim, ver, t0, grp, ph))
            n += cur.rowcount
    return n


def on_change(conn, vid, grp=None):
    """확정 · 수정 · 보류 · 박스 수정 · 사후 확인 뒤(검수 저장과 같은 트랜잭션). 실패해도 검수는 막지 않는다"""
    try:
        return collect(conn, vid, grp)
    except Exception:
        log.exception("학습 후보 수집 실패 video=%s", vid)
        return 0


def _undo_hook(conn, rows, user):
    """되돌린 동작이 만든 후보: 대기 중이면 다시 계산(지워짐), 이미 선정된 것은 제외 표시(학습된 버전은 되돌리지 않음)"""
    grps = {r["grp"] for r in rows if r["grp"]}
    for g in grps:
        conn.execute("UPDATE train_candidates SET status='excluded', note=COALESCE(note||' · ','')||'원래 확정을 되돌림',"
                     " decided_by=?, decided_at=? WHERE change_grp=? AND status='selected'", (user["id"], now(), g))
    for vid in {r["video_id"] for r in rows if r["video_id"]}:
        on_change(conn, vid, None)


from . import changes as _ch                                   # noqa: E402
_ch.UNDO_HOOKS.append(_undo_hook)
