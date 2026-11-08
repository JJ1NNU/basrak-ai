"""S5e: 베스트 컷 = A급 영상 전부(결정 48, 2026-09-26) — 개수 제한 · 상위 N 없음.

A급 = 매우 선명하고 명확하게 찍힌 법정보호종(낮/밤 무관). 기준값은 모든 작업 뒤 시험해 보고 정한다 —
그때까지는 아래 가안을 DB settings `best.criteria` 에 두고 설정 › 베스트 컷에서 작업자 (승인)가 바꾼다.

  대상     확정 기록(조사기록, 취소 안 됨) 중 멸종위기 I · II급 또는 천연기념물 — 세부 종을 고른 기록은 세부 종 값.
           관찰종(세부 종 모르는 맹금류)은 기본 제외(observe=true 면 포함). 사진은 넣지 않는다(베스트 컷 = 영상)
  명확     그 종의 AI 박스 중 확신이 가장 높은 박스 — 확신 ≥ min_conf(0.85) · 짧은 변 ≥ 화면 짧은 변 × min_short(0.15) ·
           가장자리에 닿지 않음(no_edge, 화면의 1% 안쪽)
  선명     그 박스 영역의 선명도(회색조 · 짧은 변 160px 로 맞춘 뒤 라플라시안 분산) ≥ min_sharp(100)
  0929(사용자 02:54 「AI가 꽤 높게 · 낮 · 동물이 5초 이상 · 영상 자체도 선명」) 더함:
  영상 AI  영상 AI 확신(videos.confidence) ≥ min_vconf(0.80)
  낮       day_only — 낮 영상만(videos.is_night = 0, 판독 때 잰 채도 15 이상). 낮/밤을 모르면 뺀다
  등장     그 종 박스(사람이 고친 · 그린 것 포함, 지운 것 빼고)가 있는 프레임 수(1초 1장) ≥ min_secs(5)
  화면     대표 프레임 전체 선명도(회색조 · 짧은 변 480px 라플라시안 분산) ≥ min_vsharp(300)

영상마다 한 번 계산해 `best_metrics` 에 둔다(박스가 바뀌면 sig 가 달라져 다시 계산). 기준을 바꾸면 계산값을 다시
거르기만 한다. [베스트 컷에서 삭제](H-46)는 best_photos.excluded_at — 되돌리기는 기존 change_log(best_photo).
"""
import hashlib, json, logging

from .db import now
from .species import canon, EMPTY_SP, EXCLUDE_FROM_COUNT, merge

log = logging.getLogger("camtrap.best")

KEY = "best.criteria"
ALGO = 2                    # 0929: 등장 초 · 화면 선명도를 더 잰다(1 → 2 — 모두 다시 계산)
DEFAULT = {"grades": ["I", "II"], "natmon": True, "observe": False,
           "min_conf": 0.85, "min_sharp": 100.0, "min_short": 0.15, "no_edge": True,
           "min_vconf": 0.80, "day_only": True, "min_secs": 5, "min_vsharp": 300.0}
EDGE = 0.01
CROP_SHORT = 160
FRAME_SHORT = 480           # 화면 전체 선명도를 잴 때 맞추는 짧은 변
MAX_COMPUTE = 400           # 한 번 부를 때 새로 계산하는 최대 편수(나머지는 다음에 — 응답 pending)


class BestError(ValueError):
    pass


# ---------------------------------------------------------------- 기준
def _settings(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT, updated_by INTEGER,"
                 " updated_at TEXT)")


def get_criteria(conn) -> dict:
    _settings(conn)
    r = conn.execute("SELECT value, updated_by, updated_at FROM settings WHERE key=?", (KEY,)).fetchone()
    out = dict(DEFAULT)
    meta = {"updated_by": None, "updated_at": None}
    if r:
        try:
            out.update({k: v for k, v in json.loads(r["value"]).items() if k in DEFAULT})
        except Exception:
            pass
        u = conn.execute("SELECT display_name FROM users WHERE id=?", (r["updated_by"],)).fetchone()
        meta = {"updated_by": u["display_name"] if u else None, "updated_at": r["updated_at"]}
    return {**out, "default": dict(DEFAULT), **meta}


def set_criteria(conn, body: dict, actor) -> dict:
    cur = {k: v for k, v in get_criteria(conn).items() if k in DEFAULT}
    bad = set(body) - set(DEFAULT)
    if bad:
        raise BestError(f"모르는 칸: {', '.join(sorted(bad))}")
    for k, v in body.items():
        if k == "grades":
            if not isinstance(v, list) or not set(v) <= {"I", "II"}:
                raise BestError("grades 는 I · II 중에서")
            cur[k] = [g for g in ("I", "II") if g in v]
        elif k in ("natmon", "observe", "no_edge", "day_only"):
            if not isinstance(v, bool):
                raise BestError(f"{k} 는 켬/끔")
            cur[k] = v
        else:
            lim = {"min_conf": (0, 1), "min_sharp": (0, 100000), "min_short": (0, 1),
                   "min_vconf": (0, 1), "min_secs": (0, 3600), "min_vsharp": (0, 100000)}[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lim[0] <= v <= lim[1]:
                raise BestError(f"{k} 는 {lim[0]}~{lim[1]}")
            cur[k] = float(v)
    if not cur["grades"] and not cur["natmon"] and not cur["observe"]:
        raise BestError("대상 등급을 하나 이상 고르세요")
    _settings(conn)
    conn.execute("INSERT INTO settings(key, value, updated_by, updated_at) VALUES(?,?,?,?)"
                 " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_by=excluded.updated_by,"
                 " updated_at=excluded.updated_at", (KEY, json.dumps(cur), actor, now()))
    conn.commit()
    return get_criteria(conn)


# ---------------------------------------------------------------- 대상 · 계산
def _legal(o, c) -> bool:
    g = o["grade"] or ""
    return g in c["grades"] or (c["natmon"] and bool(o["natmon"])) or (c["observe"] and g == "관찰종")


def _candidates(conn, c) -> dict:
    """영상 → 그 영상의 법정보호종 확정 기록(첫 행). 확정 · 영상만"""
    out = {}
    for o in conn.execute(
            "SELECT o.*, v.media_kind FROM observations o JOIN videos v ON v.id=o.video_id"
            " WHERE o.retracted_at IS NULL AND o.species != ? AND v.status='confirmed'"
            " AND COALESCE(v.media_kind,'video')='video' ORDER BY o.id", (EMPTY_SP,)):
        if o["video_id"] not in out and _legal(o, c):
            out[o["video_id"]] = o
    return out


def _sig(dets) -> str:
    h = hashlib.sha1()
    for r in dets:
        h.update(f"{r['id']}|{r['deleted_at']}|{r['final_cls']}|{r['cls_conf']};".encode())
    return f"{ALGO}:{h.hexdigest()[:16]}"


def _det_species(r):
    if r["final_cls"]:
        return canon(r["final_cls"])
    from .species import kor
    return canon(kor(merge(r["cls"]))) if r["cls"] else None


def _pick_det(dets, species):
    ai = [r for r in dets if r["deleted_at"] is None and r["added_by"] is None and r["cls_conf"] is not None
          and merge(r["cls"]) not in EXCLUDE_FROM_COUNT and (r["w"] or 0) > 0 and (r["h"] or 0) > 0]
    same = [r for r in ai if _det_species(r) == canon(species)]
    pool = same or ai
    if not pool:
        return None
    return max(pool, key=lambda r: (r["cls_conf"] or 0, (r["w"] or 0) * (r["h"] or 0)))


def frame_file(conn, v, i):
    """영상 한 편의 i 번째 프레임 파일(보관소 → 깨끗한 프레임) — GET /api/videos/{id}/frames/{i}.jpg 와 같은 규칙"""
    if v["archive_rel"]:
        from . import archive as A
        p = A.frame_path(v["archive_rel"], i)
        return p if p.is_file() else None
    from .thumbs import clean_frame
    c = clean_frame(conn, v, i)
    return c[2] if c else None


def measure(img, x, y, w, h):
    """(선명도, 짧은 변 비율, 가장자리에 닿음) — img = BGR 또는 회색 ndarray"""
    import cv2
    g = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    H, W = g.shape[:2]
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(W, int(x + w)), min(H, int(y + h))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return 0.0, 0.0, True, W, H
    crop = g[y0:y1, x0:x1]
    s = CROP_SHORT / min(crop.shape[:2])
    crop = cv2.resize(crop, (max(4, round(crop.shape[1] * s)), max(4, round(crop.shape[0] * s))),
                      interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    sharp = float(cv2.Laplacian(crop, cv2.CV_64F).var())
    short = min(w, h) / float(min(W, H))
    mx, my = W * EDGE, H * EDGE
    edge = x <= mx or y <= my or x + w >= W - mx or y + h >= H - my
    return round(sharp, 1), round(short, 4), bool(edge), W, H


def frame_sharp(img):
    """화면 전체 선명도 — 회색조 · 짧은 변 FRAME_SHORT 로 맞춘 뒤 라플라시안 분산"""
    import cv2
    g = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    s = FRAME_SHORT / float(min(g.shape[:2]))
    g = cv2.resize(g, (max(4, round(g.shape[1] * s)), max(4, round(g.shape[0] * s))),
                   interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    return round(float(cv2.Laplacian(g, cv2.CV_64F).var()), 1)


def present_frames(dets, species) -> int:
    """그 종 박스가 있는 프레임 수(지운 박스 빼고 · 사람이 고친 · 그린 박스 포함). 그 종이 없으면 동물 박스 전체"""
    live = [r for r in dets if r["deleted_at"] is None and (r["added_by"] is not None or merge(r["cls"]) not in EXCLUDE_FROM_COUNT)]
    same = {r["frame_idx"] for r in live if _det_species(r) == canon(species)}
    return len(same) if same else len({r["frame_idx"] for r in live})


def _compute(conn, vid, species):
    import cv2, numpy as np
    dets = conn.execute("SELECT * FROM detections WHERE video_id=? ORDER BY frame_idx, id", (vid,)).fetchall()
    sig = _sig(dets)
    row = {"video_id": vid, "species": species, "sig": sig, "algo": ALGO, "computed_at": now(),
           "det_id": None, "frame_idx": None, "x": None, "y": None, "w": None, "h": None, "fw": None, "fh": None,
           "conf": None, "sharp": None, "short_frac": None, "edge": None,
           "present_sec": present_frames(dets, species), "vsharp": None}
    d = _pick_det(dets, species)
    if d is not None:
        v = conn.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
        p = frame_file(conn, v, d["frame_idx"])
        row.update({"det_id": d["id"], "frame_idx": d["frame_idx"], "x": d["x"], "y": d["y"], "w": d["w"],
                    "h": d["h"], "conf": d["cls_conf"]})
        if p:
            try:
                img = cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)   # 한글 경로
                if img is not None:
                    sh, sf, ed, W, H = measure(img, d["x"], d["y"], d["w"], d["h"])
                    row.update({"sharp": sh, "short_frac": sf, "edge": int(ed), "fw": W, "fh": H,
                                "vsharp": frame_sharp(img)})
            except Exception:
                log.exception("베스트 컷 선명도 계산 실패 video=%s", vid)
    cols = list(row)
    conn.execute(f"INSERT OR REPLACE INTO best_metrics({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                 [row[k] for k in cols])
    return row


def refresh(conn, cands, limit=MAX_COMPUTE) -> int:
    """계산값이 없거나 박스가 바뀐 영상을 다시 잰다. 남은 편수를 돌려준다"""
    have = {r["video_id"]: r for r in conn.execute("SELECT video_id, sig, species FROM best_metrics")}
    todo = []
    for vid, o in cands.items():
        h = have.get(vid)
        if h is None or h["species"] != canon(o["species"]):
            todo.append(vid)
            continue
        dets = conn.execute("SELECT id, deleted_at, final_cls, cls_conf FROM detections WHERE video_id=?"
                            " ORDER BY frame_idx, id", (vid,)).fetchall()
        if _sig(dets) != h["sig"]:
            todo.append(vid)
    for vid in todo[:limit]:
        _compute(conn, vid, canon(cands[vid]["species"]))
    if todo:
        conn.commit()
    return max(0, len(todo) - limit)


def is_a(m, c, v=None) -> bool:
    """m = best_metrics 행, v = videos 행(confidence · is_night) — 없으면 영상 칸 기준은 보지 않는다(옛 부름)"""
    if m is None or m["conf"] is None or m["sharp"] is None:
        return False
    if m["conf"] < c["min_conf"] or m["sharp"] < c["min_sharp"] or (m["short_frac"] or 0) < c["min_short"]:
        return False
    if c["no_edge"] and m["edge"]:
        return False
    if (m["present_sec"] or 0) < c["min_secs"] or (m["vsharp"] or 0) < c["min_vsharp"]:
        return False
    if v is not None:
        if (v["confidence"] or 0) < c["min_vconf"]:
            return False
        if c["day_only"] and v["is_night"] != 0:
            return False
    return True


def half_of(d) -> str:
    if not d or len(d) < 7:
        return None
    return f"{d[:4]}H{1 if int(d[5:7]) <= 6 else 2}"


def _deploy(conn, cam, day):
    if not cam or not day:
        return None
    r = conn.execute("SELECT installed_at, retrieved_at FROM camera_deployments WHERE camera_id=?"
                     " AND substr(installed_at,1,10) <= ? AND COALESCE(substr(retrieved_at,1,10),'9999') >= ?"
                     " ORDER BY installed_at DESC LIMIT 1", (cam, day, day)).fetchone()
    return {"from": (r["installed_at"] or "")[:10], "to": (r["retrieved_at"] or "")[:10] or None} if r else None


def listing(conn, half=None, species=None, limit=None) -> dict:
    """A급 영상 전부(최근 촬영부터). half = 'YYYYH1|H2'(없으면 A급이 있는 마지막 반기), species = 표시 이름"""
    c = get_criteria(conn)
    cands = _candidates(conn, c)
    pending = refresh(conn, cands)
    ex = {r["video_id"] for r in conn.execute("SELECT video_id FROM best_photos WHERE excluded_at IS NOT NULL")}
    ms = {r["video_id"]: r for r in conn.execute("SELECT * FROM best_metrics")}
    vs = {r["id"]: r for r in conn.execute("SELECT v.id, v.confidence, v.is_night FROM videos v"
                                           " JOIN best_metrics m ON m.video_id=v.id")}
    alls = []
    for vid, o in cands.items():
        if vid in ex or vid not in vs or not is_a(ms.get(vid), c, vs[vid]):
            continue
        alls.append((vid, o, ms[vid]))
    halves = sorted({half_of(o["shot_date"]) or "none" for _, o, _ in alls}, reverse=True)
    if half in (None, "", "latest"):
        half = halves[0] if halves else None
    in_half = [x for x in alls if (half_of(x[1]["shot_date"]) or "none") == half] if half != "all" else alls
    name = lambda o: o["sub_name"] or o["species"]
    sp_list = {}
    for _, o, _ in in_half:
        sp_list[name(o)] = sp_list.get(name(o), 0) + 1
    rows = [x for x in in_half if not species or name(x[1]) == species]
    rows.sort(key=lambda x: (x[1]["shot_at"] or "", x[0]), reverse=True)
    total = len(rows)
    if limit:
        rows = rows[:limit]
    users = {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}
    items = []
    for vid, o, m in rows:
        v = conn.execute("SELECT id, filename, dominant, confidence, duration_sec, n_frames, is_night, camera_id,"
                         " shot_at, file_hash FROM videos WHERE id=?", (vid,)).fetchone()
        th = conn.execute("SELECT hash FROM video_thumbs WHERE video_id=? ORDER BY ai_conf DESC LIMIT 1",
                          (vid,)).fetchone()
        from .species import video_name
        items.append({
            "video_id": vid, "filename": o["filename"] or v["filename"], "camera": o["site_folder"],
            "camera_id": o["camera_id"], "shot_at": o["shot_at"], "is_night": o["is_night"],
            "species": name(o), "group": o["species"] if o["sub_name"] else None, "sci_name": o["sci_name"],
            "grade": o["grade"], "natmon": bool(o["natmon"]), "count": o["count"],
            "pos": {"x": o["pos_x"], "y": o["pos_y"]} if o["pos_x"] is not None else None,
            "deploy": _deploy(conn, o["camera_id"], o["shot_date"]),
            "ai": {"species": video_name(v["dominant"]), "conf": v["confidence"]},
            "confirmed_by": users.get(o["confirmed_by"]),
            "n_frames": v["n_frames"], "duration_sec": v["duration_sec"],
            "frame_idx": m["frame_idx"], "box": {"x": m["x"], "y": m["y"], "w": m["w"], "h": m["h"],
                                                 "W": m["fw"], "H": m["fh"], "conf": m["conf"]},
            "sharp": m["sharp"], "short_frac": m["short_frac"], "present_sec": m["present_sec"], "vsharp": m["vsharp"],
            "file_hash": v["file_hash"],
            "thumb": th["hash"] if th else None})
    return {"half": half, "halves": halves, "species": sorted(sp_list.items(), key=lambda x: (-x[1], x[0])),
            "total": total, "items": items, "pending": pending,
            "criteria": {k: c[k] for k in DEFAULT}, "excluded": len(ex),
            "candidates": len(cands)}


def exclude_row(conn, video_id):
    """[베스트 컷에서 삭제] 대상 행 — 미리 뽑아 둔 행이 없으면(A급 목록) 만든다"""
    b = conn.execute("SELECT * FROM best_photos WHERE video_id=?", (video_id,)).fetchone()
    if b:
        return b
    v = conn.execute("SELECT id, run_id, shot_at, final_species FROM videos WHERE id=?", (video_id,)).fetchone()
    if not v:
        return None
    conn.execute("INSERT INTO best_photos(video_id, run_id, half, species, picked_at) VALUES(?,?,?,?,?)",
                 (video_id, v["run_id"], half_of((v["shot_at"] or "")[:10]), v["final_species"], now()))
    return conn.execute("SELECT * FROM best_photos WHERE video_id=?", (video_id,)).fetchone()
