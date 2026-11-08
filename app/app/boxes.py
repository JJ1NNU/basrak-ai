"""S4: 박스(개체) 단위 수정 · 삭제 · 추가 — 개별 검수 R-17 · R-18 · R-19 · R-20 · 영상 상세 D-4.

박스의 원본은 판독 결과(anomaly_json 의 frames[].boxes)이고, detections 표가 같은 순서로 한 줄씩 들고 있다
(판독 · 가져오기 때 프레임마다 박스 순서대로 넣음). 사람의 수정은 detections 에만 남긴다:
final_cls(사람이 고친 종 — 한국어 종명) · final_sub(0927: 사람이 고른 세부 종 KTSN — 박스 · 개체마다) ·
deleted_by/at(오검출 삭제, 행은 남김) · added_by/at(사람이 그린 박스).
각 동작은 change_log(entity=detection)로 되돌린다. 확정된 영상의 박스를 고치면 학습 후보를 다시 모은다(train).
"""
import json

from . import records
from .db import now
from .species import canon, display, KOR, EXCLUDE_FROM_COUNT, merge


class BoxError(ValueError):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def det_rows(conn, vid):
    return conn.execute("SELECT * FROM detections WHERE video_id=? ORDER BY frame_idx, id", (vid,)).fetchall()


def det_map(conn, vid):
    """(프레임, 그 프레임 안 AI 박스 순번) → detections 행, 사람이 그린 박스 목록"""
    m, added, seen = {}, [], {}
    for r in det_rows(conn, vid):
        if r["added_by"] is not None:
            added.append(r)
            continue
        k = seen.get(r["frame_idx"], 0)
        seen[r["frame_idx"]] = k + 1
        m[(r["frame_idx"], k)] = r
    return m, added


def label(r):
    """박스의 최종 종(사람 수정 우선)"""
    if r["final_cls"]:
        return canon(r["final_cls"])
    return display(merge(r["cls"]), None) if r["cls"] else None


def sub_of(r):
    """박스의 세부 종 KTSN(0927) — 없으면 None"""
    try:
        return r["final_sub"] or None
    except (IndexError, KeyError):
        return None


_SUBN = {}


def sub_name(conn, ktsn):
    if not ktsn:
        return None
    if ktsn not in _SUBN:
        from . import ksl
        k = ksl.get(conn, ktsn)
        _SUBN[ktsn] = k["name_ko"] if k else None
    return _SUBN[ktsn]


def _out(r, ordinal=None, conn=None):
    sk = sub_of(r)
    return {"id": r["id"], "frame_idx": r["frame_idx"], "ord": ordinal, "x": r["x"], "y": r["y"],
            "w": r["w"], "h": r["h"], "cls": r["cls"], "ai_species": display(merge(r["cls"]), None) if r["cls"] else None,
            "species": label(r), "final_species": r["final_cls"], "conf": r["cls_conf"], "box_conf": r["box_conf"],
            "sub": sk, "sub_name": sub_name(conn, sk) if conn is not None and sk else None,
            "deleted": bool(r["deleted_at"]), "added": r["added_by"] is not None}


def list_boxes(conn, vid) -> list:
    m, added = det_map(conn, vid)
    out = [_out(r, k[1], conn) for k, r in sorted(m.items())]
    out += [_out(r, None, conn) for r in added]
    return sorted(out, key=lambda b: (b["frame_idx"], b["added"], b["ord"] or 0, b["id"]))


_SKIP = {KOR[c] for c in EXCLUDE_FROM_COUNT} | set(EXCLUDE_FROM_COUNT)


def suggest_counts(conn, vid) -> dict:
    """박스 기준 종별 개체수 제안 = 프레임마다 그 종 박스 수의 최댓값(삭제 제외). 영상 단위 판정(R-18 자동 반영)"""
    per = {}
    for r in det_rows(conn, vid):
        if r["deleted_at"]:
            continue
        sp = label(r)
        if not sp or sp in _SKIP or r["cls"] in EXCLUDE_FROM_COUNT and not r["final_cls"]:
            continue
        per.setdefault(sp, {}).setdefault(r["frame_idx"], 0)
        per[sp][r["frame_idx"]] += 1
    return {sp: max(fr.values()) for sp, fr in sorted(per.items(), key=lambda x: -max(x[1].values()))}


def suggest_items(conn, vid) -> list:
    """0927: 박스 기준 최종 결과 줄 = (종, 세부 종)마다 프레임별 박스 수의 최댓값.
    [{species, sub, sub_name, count}] — 세부 종을 안 고른 박스는 sub=None(상위 분류군 줄)"""
    per = {}
    for r in det_rows(conn, vid):
        if r["deleted_at"]:
            continue
        sp = label(r)
        if not sp or sp in _SKIP or r["cls"] in EXCLUDE_FROM_COUNT and not r["final_cls"]:
            continue
        k = (sp, sub_of(r))
        per.setdefault(k, {}).setdefault(r["frame_idx"], 0)
        per[k][r["frame_idx"]] += 1
    from . import ksl
    out = []
    for (sp, sk), fr in per.items():
        k = ksl.get(conn, sk) if sk else None
        out.append({"species": sp, "sub": sk, "sub_name": k["name_ko"] if k else None,
                    "grade": k["grade"] if k else None, "natmon": bool(k["natmon"]) if k else False,
                    "count": max(fr.values())})
    return sorted(out, key=lambda x: (-x["count"], x["species"], x["sub_name"] or ""))


def _state(r):
    return {"final_cls": r["final_cls"], "final_sub": sub_of(r), "deleted_by": r["deleted_by"], "deleted_at": r["deleted_at"]}


def _get(conn, det_id):
    r = conn.execute("SELECT * FROM detections WHERE id=?", (det_id,)).fetchone()
    if not r:
        raise BoxError("박스가 없습니다", 404)
    return r


def _after(conn, r, actor, field, before, grp):
    n = conn.execute("SELECT * FROM detections WHERE id=?", (r["id"],)).fetchone()
    cid = records.change(conn, "detection", r["id"], r["video_id"], field, before,
                         _state(n) if n else None, actor, grp=grp)
    from . import train                     # 확정된 영상이면 오검출 · 미검출 후보를 다시 모은다
    train.on_change(conn, r["video_id"], grp)
    conn.commit()
    return {"ok": True, "box": _out(n, None, conn) if n else None, "undo_id": cid,
            "suggest": suggest_counts(conn, r["video_id"]), "suggest_items": suggest_items(conn, r["video_id"])}


def track_ids(conn, r) -> list:
    """이 박스와 같은 개체(트랙 — tracks.build 가 판독 결과로 다시 묶음)의 detections id, 이 박스가 맨 앞.
    사람이 그린 박스 · 트랙을 못 찾으면 그 박스 하나"""
    if r["added_by"] is not None:
        return [r["id"]]
    v = conn.execute("SELECT anomaly_json FROM videos WHERE id=?", (r["video_id"],)).fetchone()
    try:
        meta = json.loads((v and v["anomaly_json"]) or "{}")
    except Exception:
        return [r["id"]]
    m, _ = det_map(conn, r["video_id"])
    key = next((k for k, x in m.items() if x["id"] == r["id"]), None)
    if key is None:
        return [r["id"]]
    from .tracks import build
    for t in build(meta)["tracks"]:
        keys = [(s["f"], s["bi"]) for s in t.get("samples") or []]
        if key in keys:
            return [r["id"]] + [m[k]["id"] for k in keys if k in m and m[k]["id"] != r["id"]]
    return [r["id"]]


def set_species(conn, det_id, species, actor) -> dict:
    """박스 종 수정(R-18) — 0927: 같은 개체(트랙)의 박스를 모두 고친다. 한 프레임만 고치면 다른 프레임의 같은
    개체가 옛 종으로 남아 최종 결과(박스 기준 제안)에 옛 종 · 새 종이 함께 나왔다. 삭제한 박스는 그대로 둔다.
    되돌리기 = 같은 grp 한 번"""
    r = _get(conn, det_id)
    sp = canon((species or "").strip())
    if not sp:
        raise BoxError("종을 고르세요")
    grp = records.new_grp()
    ids = track_ids(conn, r)
    first, n = None, 0
    for i in ids:
        x = conn.execute("SELECT * FROM detections WHERE id=?", (i,)).fetchone()
        if not x or (i != det_id and x["deleted_at"]) or (label(x) == sp and not x["deleted_at"]):
            continue
        before = _state(x)
        conn.execute("UPDATE detections SET final_cls=?, final_sub=NULL, deleted_by=NULL, deleted_at=NULL WHERE id=?",
                     (sp, i))                  # 0927: 종이 바뀌면 세부 종은 지운다
        cid = records.change(conn, "detection", i, x["video_id"], "cls", before, _state(
            conn.execute("SELECT * FROM detections WHERE id=?", (i,)).fetchone()), actor, grp=grp)
        first = first or cid
        n += 1
    if first is None:                        # 이미 그 종 — 기록 없이 지금 상태만
        return {"ok": True, "box": _out(r, None, conn), "undo_id": None, "n_boxes": 0,
                "suggest": suggest_counts(conn, r["video_id"]), "suggest_items": suggest_items(conn, r["video_id"])}
    from . import train
    train.on_change(conn, r["video_id"], grp)
    conn.commit()
    n_r = conn.execute("SELECT * FROM detections WHERE id=?", (det_id,)).fetchone()
    return {"ok": True, "box": _out(n_r, None, conn), "undo_id": first, "n_boxes": n,
            "suggest": suggest_counts(conn, r["video_id"]), "suggest_items": suggest_items(conn, r["video_id"])}


def individuals(conn, vid, sp) -> int:
    """영상에서 그 종 개체 수 = 프레임마다 그 종 박스 수(삭제 제외)의 최댓값"""
    per = {}
    for x in det_rows(conn, vid):
        if not x["deleted_at"] and label(x) == sp:
            per[x["frame_idx"]] = per.get(x["frame_idx"], 0) + 1
    return max(per.values()) if per else 0


def set_sub(conn, det_id, sub, actor, scope="auto") -> dict:
    """0927(사용자 결정): 박스 오른쪽 클릭 세부 종 — 박스(개체)마다 따로. sub = KTSN · '' = 동정하지 않음(지움).
    scope(0927b 사용자 17:54) — 어느 박스까지 바꾸나:
      track = 같은 개체(트랙, tracks.build — 1초 1장 프레임끼리 박스가 25% 넘게 겹치면 같은 개체로 이음)의 박스
      all   = 이 영상의 그 종 박스 모두(「모든 오리과에 적용」)
      auto  = 그 종이 한 개체뿐이면(프레임마다 그 종 박스가 1개 이하) all, 여럿이면 track.
    결함 수정: 한 개체여도 움직이면 트랙이 여러 개로 끊겨 일부 프레임만 바뀌고 나머지가 「상위 분류군」으로 남아 최종 결과가
    「백로과 1 · 중대백로 1」 두 줄이 되던 것 → 한 개체면 그 종 박스 모두. 되돌리기 = 같은 grp 한 번"""
    from . import ksl
    r = _get(conn, det_id)
    if r["deleted_at"]:
        raise BoxError("삭제한 박스입니다", 409)
    if scope not in ("auto", "track", "all"):
        raise BoxError("sub_scope 는 auto · track · all")
    sp = label(r)
    sub = (sub or "").strip() or None
    if sub:
        if not ksl.scope_of(conn, sp):
            raise BoxError(f"{sp}은 세부 종이 없습니다")
        k = ksl.get(conn, sub)
        if not k:
            raise BoxError("국가 표준 종목록에 없는 세부 종입니다")
        if not any(x["ktsn"] == sub for x in (ksl.sub_list(conn, sp) or {}).get("rows", [])):
            raise BoxError(f"「{k['name_ko']}」은 {sp}의 세부 종이 아닙니다")
    n_ind = individuals(conn, r["video_id"], sp)
    use = scope if scope != "auto" else ("all" if n_ind <= 1 else "track")
    ids = [x["id"] for x in det_rows(conn, r["video_id"])] if use == "all" else track_ids(conn, r)
    grp = records.new_grp()
    first, n = None, 0
    for i in ids:
        x = conn.execute("SELECT * FROM detections WHERE id=?", (i,)).fetchone()
        if not x or x["deleted_at"] or label(x) != sp or sub_of(x) == sub:
            continue
        before = _state(x)
        conn.execute("UPDATE detections SET final_sub=? WHERE id=?", (sub, i))
        cid = records.change(conn, "detection", i, x["video_id"], "sub", before, _state(
            conn.execute("SELECT * FROM detections WHERE id=?", (i,)).fetchone()), actor, grp=grp)
        first = first or cid
        n += 1
    if first is not None:
        conn.commit()
    n_r = conn.execute("SELECT * FROM detections WHERE id=?", (det_id,)).fetchone()
    return {"ok": True, "box": _out(n_r, None, conn), "undo_id": first, "n_boxes": n, "scope": use, "individuals": n_ind,
            "suggest": suggest_counts(conn, r["video_id"]), "suggest_items": suggest_items(conn, r["video_id"])}


def set_row_sub(conn, vid, species, old_sub, new_sub, actor) -> dict:
    """0927: 최종 결과 줄(종 · 옛 세부 종)의 세부 종을 바꾸면 그 줄에 든 박스도 모두 — 되돌리기 = 같은 grp 한 번.
    박스가 없는 줄이면 n_boxes 0(화면이 줄만 바꾼다)"""
    from . import ksl
    sp = canon((species or "").strip())
    new_sub = (new_sub or "").strip() or None
    if new_sub:
        if not ksl.scope_of(conn, sp):
            raise BoxError(f"{sp}은 세부 종이 없습니다")
        if not any(x["ktsn"] == new_sub for x in (ksl.sub_list(conn, sp) or {}).get("rows", [])):
            raise BoxError(f"{sp}의 세부 종이 아닙니다")
    grp = records.new_grp()
    first, n = None, 0
    for x in det_rows(conn, vid):
        if x["deleted_at"] or label(x) != sp or (sub_of(x) or "") != ((old_sub or "").strip()) or sub_of(x) == new_sub:
            continue
        before = _state(x)
        conn.execute("UPDATE detections SET final_sub=? WHERE id=?", (new_sub, x["id"]))
        cid = records.change(conn, "detection", x["id"], vid, "sub", before, _state(
            conn.execute("SELECT * FROM detections WHERE id=?", (x["id"],)).fetchone()), actor, grp=grp)
        first = first or cid
        n += 1
    if first is not None:
        conn.commit()
    return {"ok": True, "undo_id": first, "n_boxes": n, "suggest": suggest_counts(conn, vid),
            "suggest_items": suggest_items(conn, vid)}


def set_sub_where(conn, vid, species, old_sub, new_sub, actor=None):
    """0927: 최종 결과 줄 · 조사기록 줄의 세부 종을 바꾸면 그 줄에 든 박스(같은 종 · 같은 옛 세부 종)도 따라 바꾼다.
    일괄 처리 · 조사기록 수정에서 부른다(되돌리기는 영상 스냅샷 쪽에서 — 박스는 기록만)."""
    n = 0
    for x in det_rows(conn, vid):
        if x["deleted_at"] or label(x) != species or (sub_of(x) or "") != (old_sub or ""):
            continue
        conn.execute("UPDATE detections SET final_sub=? WHERE id=?", (new_sub or None, x["id"]))
        n += 1
    return n


SIMILAR_IOU = 0.5          # 0929(사용자 01:08): 개체 삭제 때 함께 지울 「비슷한 위치」 — 지운 박스와 겹침(IoU)이 이만큼 이상


def _box_iou(a, b):
    ax2, ay2, bx2, by2 = a["x"] + a["w"], a["y"] + a["h"], b["x"] + b["w"], b["y"] + b["h"]
    iw, ih = min(ax2, bx2) - max(a["x"], b["x"]), min(ay2, by2) - max(a["y"], b["y"])
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    return inter / float(a["w"] * a["h"] + b["w"] * b["h"] - inter)


def similar_ids(conn, r) -> list:
    """같은 영상에서 지운 AI 박스 r 과 비슷한 위치(IoU ≥ SIMILAR_IOU)의 살아 있는 AI 박스 — 다른 프레임 · 같은 프레임 모두(r 은 빼고).
    사람이 그린 박스는 함께 지우지 않는다(사람이 그린 박스를 지울 때도 그 한 개만)"""
    if r["added_by"] is not None or not all(r[k] is not None for k in ("x", "y", "w", "h")) or r["w"] <= 0 or r["h"] <= 0:
        return []
    out = []
    for x in conn.execute("SELECT id, x, y, w, h FROM detections WHERE video_id=? AND id<>? AND deleted_at IS NULL"
                          " AND added_by IS NULL", (r["video_id"], r["id"])):
        if all(x[k] is not None for k in ("x", "y", "w", "h")) and x["w"] > 0 and x["h"] > 0 \
                and _box_iou(r, x) >= SIMILAR_IOU:
            out.append(x["id"])
    return out


def delete(conn, det_id, actor, similar=False) -> dict:
    """개체 삭제(R-19). similar=True(0929 개별 검수) = 비슷한 위치의 박스도 함께 — 되돌리기는 한 번(같은 grp)"""
    r = _get(conn, det_id)
    if r["deleted_at"]:
        raise BoxError("이미 삭제한 박스입니다", 409)
    grp = records.new_grp()
    before = _state(r)
    t = now()
    others = similar_ids(conn, r) if similar else []
    conn.execute("UPDATE detections SET deleted_by=?, deleted_at=? WHERE id=?", (actor, t, det_id))
    for i in others:
        x = conn.execute("SELECT * FROM detections WHERE id=?", (i,)).fetchone()
        b0 = _state(x)
        conn.execute("UPDATE detections SET deleted_by=?, deleted_at=? WHERE id=?", (actor, t, i))
        records.change(conn, "detection", i, x["video_id"], "delete", b0,
                       _state(conn.execute("SELECT * FROM detections WHERE id=?", (i,)).fetchone()), actor, grp=grp)
    out = _after(conn, r, actor, "delete", before, grp)
    out["n_boxes"] = 1 + len(others)
    return out


def add(conn, vid, frame_idx, x, y, w, h, species, actor) -> dict:
    """사람이 그린 박스(미검출 보완). 좌표는 원본 프레임 픽셀"""
    v = conn.execute("SELECT id, n_frames, anomaly_json FROM videos WHERE id=?", (vid,)).fetchone()
    if not v:
        raise BoxError("영상이 없습니다", 404)
    try:
        meta = json.loads(v["anomaly_json"] or "{}")
    except Exception:
        meta = {}
    fr = next((f for f in meta.get("frames") or [] if f.get("idx") == frame_idx), None)
    if fr is None:
        raise BoxError("그 프레임이 없습니다")
    W, H = fr.get("W") or 1920, fr.get("H") or 1080
    if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > W + 1 or y + h > H + 1:
        raise BoxError("박스가 프레임 밖입니다")
    sp = canon((species or "").strip())
    if not sp:
        raise BoxError("종을 고르세요")
    grp = records.new_grp()
    cur = conn.execute("INSERT INTO detections(video_id, frame_idx, x, y, w, h, cls, cls_conf, box_conf, is_kept,"
                       " final_cls, added_by, added_at) VALUES(?,?,?,?,?,?,NULL,NULL,NULL,1,?,?,?)",
                       (vid, frame_idx, int(x), int(y), int(w), int(h), sp, actor, now()))
    r = conn.execute("SELECT * FROM detections WHERE id=?", (cur.lastrowid,)).fetchone()
    return _after(conn, r, actor, "add", None, grp)


def overlay_frames(conn, vid, frames):
    """영상 상세(GET /api/videos/{id})의 frames[].boxes 에 det_id · 최종 종 · 삭제 표시를 붙이고
    사람이 그린 박스를 더한다(칸만 추가)"""
    m, added = det_map(conn, vid)
    by_f = {}
    for r in added:
        by_f.setdefault(r["frame_idx"], []).append(r)
    for f in frames:
        for i, b in enumerate(f.get("boxes") or []):
            r = m.get((f.get("idx"), i))
            if r:
                b["det_id"] = r["id"]
                b["final_ko"] = label(r)
                b["sub"] = sub_of(r)
                b["sub_name"] = sub_name(conn, b["sub"])
                b["deleted"] = bool(r["deleted_at"])
        for r in by_f.get(f.get("idx"), []):
            f.setdefault("boxes", []).append({"x": r["x"], "y": r["y"], "w": r["w"], "h": r["h"], "cls": None,
                                              "cls_ko": r["final_cls"], "det_id": r["id"], "final_ko": r["final_cls"],
                                              "sub": sub_of(r), "sub_name": sub_name(conn, sub_of(r)),
                                              "deleted": bool(r["deleted_at"]), "added": True})


def overlay_tracks(conn, vid, tracks):
    """트랙 표본(tracks.build 의 samples[].bi)에 det_id · 최종 종 · 삭제 표시"""
    m, _ = det_map(conn, vid)
    for t in tracks:
        for s in t.get("samples") or []:
            r = m.get((s.get("f"), s.get("bi")))
            if r:
                s["det_id"] = r["id"]
                s["final_ko"] = label(r)
                s["sub"] = sub_of(r)
                s["sub_name"] = sub_name(conn, s["sub"])
                s["deleted"] = bool(r["deleted_at"])
