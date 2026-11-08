"""기존 검출 결과 폴더(summary.json + frames/)를 실행 기록으로 가져오기.

모의 모드에서도 실제 검출 결과를 검토 화면에서 볼 수 있게 한다.
프레임 이미지는 복사하지 않고 원본 폴더를 그대로 참조한다(sub="ext{run_id}").
"""
import json, re
from pathlib import Path

from .db import connect, now, log
from .species import kor, group_of, KOR, LEGACY_NAMES, canon, canon_counts

_SUF = re.compile(r"^(.*)_(\d+)$")   # 이름 끝 _N = 사람이 검수한 마리수

# 한국어 클래스명 → 영문 코드 (batch_out results.json 형식용)
_EN = {v: k for k, v in KOR.items() if k != "night_duck"}
_EN.update({"반달곰": "bear", "왜가리비침": "heron_reflection",
            "왜가리(물그림자)": "heron_reflection"})
# S2: 종 이름 이행 이전에 만든 결과 폴더는 옛 이름(오리 · 왜가리 …)을 쓴다
_EN.update({old: _EN[new] for old, new in LEGACY_NAMES.items() if new in _EN})


def _load_items(p: Path):
    """결과 목록 파일 읽기 — summary.json(신·구) 또는 results.json(batch_out)"""
    for fn in ("summary.json", "results.json"):
        f = p / fn
        if f.exists():
            return json.load(open(f, encoding="utf-8")), fn
    return None, None


def _from_batch(v: dict) -> dict:
    """batch_out(results.json) 항목 → 공통(v2) 형식으로 변환.

    박스 좌표가 있으므로 검토 화면에서 박스 클릭 = 벡터 제출까지 된다.
    분류명이 한국어라 영문 코드로 되돌리고, 우세종과 다른 박스는 이상종으로 표시.
    """
    dom_ko = v.get("dominant")
    dom = v.get("dominant_raw") or _EN.get(dom_ko) or dom_ko
    counts_ko = {}
    for s in v.get("count") or []:            # ["삵 1", ...]
        try:
            k, n = s.rsplit(" ", 1); counts_ko[k] = int(n)
        except Exception:
            pass

    frames, frame_counts, hits_by_sp = [], [], {}
    strip = lambda s: s[7:] if isinstance(s, str) and s.startswith("frames/") else s
    for f in v.get("frames") or []:
        boxes = []
        for bi, b in enumerate(f.get("boxes") or []):
            ko = b.get("cls") or ""
            anom = bool(dom_ko) and ko != dom_ko
            boxes.append({"x": b.get("x"), "y": b.get("y"),
                          "w": b.get("w"), "h": b.get("h"),
                          "cls": _EN.get(ko), "cls_ko": ko,
                          "cls_conf": b.get("cls_conf"), "box_conf": b.get("box_conf"),
                          "is_anomaly": anom})
            if anom:
                hits_by_sp.setdefault(ko, []).append(
                    {"frame": f.get("idx"), "box": bi, "conf": b.get("cls_conf")})
        frames.append({"idx": f.get("idx"), "L": strip(f.get("L")),
                       "R": strip(f.get("R")),
                       "C": strip(f.get("C")),   # 깨끗한 프레임(있으면 벡터 크롭에 사용)
                       "W": f.get("W"), "H": f.get("H"),
                       "boxes": boxes})
        frame_counts.append(len(boxes))
    peak = (max(range(len(frame_counts)), key=lambda i: frame_counts[i])
            if frame_counts else 0)

    anomalies = []
    for ko, hits in hits_by_sp.items():
        hits.sort(key=lambda h: -(h.get("conf") or 0))
        anomalies.append({"species": _EN.get(ko), "species_ko": ko,
                          "frame": hits[0]["frame"], "box": hits[0]["box"],
                          "conf": hits[0].get("conf"), "hits": hits,
                          "n_frames": len({h["frame"] for h in hits})})

    return {"name": v.get("base") or "", "cat": v.get("category"),
            "n_frames": len(frames), "dominant": dom, "priority": None,
            "species_max": {}, "counts_ko": counts_ko,
            "confidence": v.get("confidence", 1.0),
            "frames": frames, "frame_counts": frame_counts,
            "peak_frame": peak, "anomalies": anomalies}


def inspect(path: str) -> dict:
    """가져오기 전 폴더 검사"""
    p = Path((path or "").strip())
    out = {"path": str(p), "exists": p.exists(), "summary": False,
           "frames": False, "count": 0, "already": None, "error": None}
    if not p.exists():
        return out
    out["frames"] = (p / "frames").is_dir()
    try:
        data, fn = _load_items(p)
        out["summary"] = bool(fn)
        if fn:
            out["count"] = len(data) if isinstance(data, list) else 0
            if not out["count"]:
                out["error"] = f"{fn} 에 영상 목록이 없습니다"
    except Exception as e:
        out["summary"] = True
        out["error"] = f"결과 파일 읽기 실패: {e}"
    conn = connect()
    dup = conn.execute("SELECT id FROM runs WHERE import_path=?"
                       " ORDER BY id DESC LIMIT 1", (str(p),)).fetchone()
    out["already"] = dup["id"] if dup else None
    return out


def do_import(path: str, user_id: int) -> dict:
    p = Path(path.strip())
    items, fn = _load_items(p)
    if not items:
        raise ValueError("summary.json / results.json 을 찾지 못했습니다")
    frames_root = p / "frames"

    conn = connect()
    cur = conn.execute(
        "INSERT INTO runs(model_id,folder_path,status,total,done,started_by,"
        "started_at,finished_at,message,import_path)"
        " VALUES(NULL,?,?,?,?,?,?,?,?,?)",
        (str(p), "done", len(items), len(items), user_id, now(), now(),
         "가져온 결과(실제 검출)", str(p)))
    run_id = cur.lastrowid
    sub = f"ext{run_id}"

    for v in items:
        if "base" in v:                       # batch_out(results.json) 형식
            v = _from_batch(v)
        name = v.get("name") or ""
        if not name:
            continue
        m = _SUF.match(name)
        name_count = int(m.group(2)) if m else None
        dom = v.get("priority") or v.get("dominant") or None
        sm = v.get("species_max") or {}
        counts = canon_counts(v.get("counts_ko") or {kor(k): n for k, n in sm.items()})

        # 새 형식(v2): summary.json 에 박스 좌표·이상종 위치가 들어 있음
        #  → 검토 화면에서 박스 클릭 = 벡터 DB 제출까지 가능
        new_fmt = bool(v.get("frames")) and isinstance(v["frames"][0], dict) \
                  and "boxes" in v["frames"][0]
        if new_fmt:
            frames_meta = v["frames"]
            anomalies = v.get("anomalies") or []
            confidence = v.get("confidence")
            if confidence is None: confidence = 1.0
            peak_frame = int(v.get("peak_frame") or 0)
            frame_counts = v.get("frame_counts") or []
        else:
            # 예전 형식: 프레임 이미지만 있고 좌표는 없음
            frames_meta = []
            fdir = frames_root / name
            if fdir.is_dir():
                for i, f in enumerate(sorted(fdir.glob("*.jpg"))):
                    rel = f"{name}/{f.name}"
                    frames_meta.append({"idx": i, "L": rel, "R": rel,
                                        "W": 1920, "H": 1080, "boxes": []})
            # 우세종 외 종은 이상종으로 표시 (프레임 위치 정보는 없음)
            anomalies = [{"species": k, "species_ko": kor(k),
                          "frame": None, "box": None, "conf": None}
                         for k in sm if k != dom]
            confidence = 1.0
            peak_frame = 0
            frame_counts = []

        cur_v = conn.execute(
            "INSERT INTO videos(run_id,filename,src_path,dominant,category,confidence,"
            "count_json,n_frames,peak_frame,anomaly_json,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, name, str(p / name), dom,
             v.get("cat") or group_of(dom), confidence,
             json.dumps(counts, ensure_ascii=False),
             len(frames_meta) or v.get("n_frames") or 0, peak_frame,
             json.dumps({"items": anomalies, "frames": frames_meta, "sub": sub,
                         "imported": True, "name_count": name_count,
                         "frame_counts": frame_counts},
                        ensure_ascii=False), now()))
        # S4: 박스 단위 수정(개체 종 · 삭제)과 학습 후보를 위해 판독과 같이 detections 행도 만든다
        det = [(cur_v.lastrowid, f.get("idx"), b.get("x"), b.get("y"), b.get("w"), b.get("h"),
                b.get("cls"), b.get("cls_conf"), b.get("box_conf"), 1)
               for f in frames_meta for b in (f.get("boxes") or [])]
        if det:
            conn.executemany("INSERT INTO detections(video_id,frame_idx,x,y,w,h,cls,cls_conf,box_conf,is_kept)"
                             " VALUES(?,?,?,?,?,?,?,?,?,?)", det)
    conn.commit()
    log(conn, user_id, "import", "run", run_id, f"{p} ({len(items)}개)")
    return {"run_id": run_id, "count": len(items)}
