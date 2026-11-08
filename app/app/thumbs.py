"""S3: 깨끗한 프레임 재생성(B8 근본 해결) · 영상 × 종 썸네일(video_thumbs).

- clean_frame: 박스 · 라벨이 그려지지 않은 원본 프레임. 판독 때 저장한 C 프레임이 있으면 그것,
  없으면(그 기능 이전 결과 · 가져온 결과) **원본 영상에서 같은 프레임을 다시 뽑아**
  frames/clean/v{id}/f###_C.jpg 로 저장한다. 베스트 컷 화면은 이 위에 박스를 따로 그린다(결정 14).
- build_video_thumbs: 종마다 확신이 가장 높은 프레임 → 320×180 WebP(q70), 파일 이름 = 내용 해시.
  박스는 썸네일 기준 0~1 좌표로 따로 저장(구워 넣지 않음), 평균색(LQIP) · 그 종의 AI 개체수 · 확신.
  한 영상에 여러 종이면 종마다 한 장(K-5 · S-1). 빈영상은 가운데 프레임 한 장(확신 없음).
주소는 기존 /frames/{sub}/{name}/{file} 경로로 나간다(sub = clean · thumbs).
"""
import hashlib, io, json, logging, mimetypes
from pathlib import Path

from .config import cfg
from .db import now
from . import codes as C
from .species import kor, merge, canon_counts, video_name, is_empty, EMPTY_SP, EXCLUDE_FROM_COUNT

mimetypes.add_type("image/webp", ".webp")      # 파이썬 3.10 기본 표에 없다
log = logging.getLogger("camtrap.thumbs")


def _meta(v):
    try:
        return json.loads(v["anomaly_json"] or "{}")
    except Exception:
        return {}


def _frame_entry(meta, idx):
    frames = meta.get("frames") or []
    for f in frames:
        if f.get("idx") == idx:
            return f
    return frames[len(frames) // 2] if frames else None


def _run_opts(conn, run_id):
    """그 실행의 프레임 추출 간격. 0831 실행은 message 에 모드 문자열이 덮여 있어 config 기본값"""
    fps_sample = (cfg.pipeline or {}).get("fps_sample", 1)
    r = conn.execute("SELECT message FROM runs WHERE id=?", (run_id,)).fetchone()
    try:
        m = json.loads(r["message"]) if r and r["message"] else {}
        if isinstance(m, dict) and m.get("fps_sample"):
            fps_sample = float(m["fps_sample"])
    except Exception:
        pass
    return fps_sample


def _disk(sub, rel):
    if not rel:
        return None
    if str(sub).startswith("ext"):
        from .db import connect
        r = connect().execute("SELECT import_path FROM runs WHERE id=?", (int(sub[3:]),)).fetchone()
        return (cfg.import_root(r["import_path"]) / "frames" / rel) if r and r["import_path"] else None
    p = cfg.frames_dir / sub / rel
    if not p.exists():
        from .archive import virtual_frame        # C3: 서버 판독 프레임은 보관소에
        p = virtual_frame(rel) or p
    return p


def _grab(src, idx, fps_sample):
    """원본에서 idx 번째 추출 프레임(BGR). 사진은 그 사진"""
    from .pipeline import PHOTO_EXTS, read_image
    if Path(src).suffix.lower() in PHOTO_EXTS:
        return read_image(src)
    import cv2
    from .pipeline import open_capture
    cap, done = open_capture(src)            # S4: 한글 경로 대비
    if cap is None:
        return None
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30
        step = max(1, round(fps / max(fps_sample, 0.01)))
        target = idx * step
        cap.set(cv2.CAP_PROP_POS_FRAMES, target)
        ok, f = cap.read()
        if ok and f is not None and f.size:
            return f
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)          # 탐색이 안 되는 코덱: 처음부터 읽기
        i = 0
        while True:
            ok, f = cap.read()
            if not ok:
                return None
            if i == target:
                return f
            i += 1
    finally:
        cap.release()
        done()


def _write_jpg(path, bgr, q=95):
    import cv2
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, q])
    if ok:
        buf.tofile(str(path))                        # 한글 경로에서도 쓰이게
    return ok


def clean_frame(conn, v, idx=None):
    """깨끗한 프레임 → (sub, rel, 디스크 경로) 또는 None.
    v: videos 행(id · run_id · anomaly_json · src_path · peak_frame)."""
    meta = _meta(v)
    idx = v["peak_frame"] if idx is None else idx
    fe = _frame_entry(meta, idx)
    sub = meta.get("sub") or f"run{v['run_id']}"
    if fe:
        idx = fe.get("idx", idx)
        p = _disk(sub, fe.get("C"))
        if p and p.exists():
            return sub, fe["C"], p
    rel = f"v{v['id']}/f{(idx or 0):03d}_C.jpg"
    p = cfg.frames_dir / "clean" / rel
    if p.exists():
        return "clean", rel, p
    src = v["src_path"]
    if not src or not Path(src).exists():
        return None
    try:
        bgr = _grab(src, idx or 0, _run_opts(conn, v["run_id"]))
        if bgr is None or not _write_jpg(p, bgr):
            return None
    except Exception:
        log.exception("깨끗한 프레임 재생성 실패 video=%s", v["id"])
        return None
    return "clean", rel, p


def _load_rgb(path):
    from PIL import Image
    with Image.open(str(path)) as im:
        return im.convert("RGB")


def _thumb(img, boxes):
    """cover 맞춤으로 320×180 에 채우고, 박스를 썸네일 기준 0~1 좌표로 옮긴다"""
    from PIL import Image
    W, H = img.size
    tw, th = C.THUMB_W, C.THUMB_H
    s = max(tw / W, th / H)
    nw, nh = max(tw, round(W * s)), max(th, round(H * s))
    im = img.resize((nw, nh), Image.BILINEAR)
    ox, oy = (nw - tw) // 2, (nh - th) // 2
    im = im.crop((ox, oy, ox + tw, oy + th))
    out = []
    for b in boxes:
        x1 = (b["x"] * s - ox) / tw; y1 = (b["y"] * s - oy) / th
        x2 = ((b["x"] + b["w"]) * s - ox) / tw; y2 = ((b["y"] + b["h"]) * s - oy) / th
        x1, y1, x2, y2 = (max(0.0, min(1.0, t)) for t in (x1, y1, x2, y2))
        if x2 > x1 and y2 > y1:
            out.append({"x": round(x1, 4), "y": round(y1, 4), "w": round(x2 - x1, 4),
                        "h": round(y2 - y1, 4), "species": b["sp"], "conf": b.get("cls_conf")})
    return im, out


def build_video_thumbs(conn, vid, commit=True) -> int:
    """영상 한 편의 종별 썸네일을 (다시) 만든다. 만든 장수를 돌려준다."""
    v = conn.execute("SELECT id, run_id, anomaly_json, src_path, peak_frame, dominant, confidence,"
                     " count_json FROM videos WHERE id=?", (vid,)).fetchone()
    if not v:
        return 0
    meta = _meta(v)
    frames = meta.get("frames") or []
    try:
        counts = canon_counts(json.loads(v["count_json"] or "{}"))
    except Exception:
        counts = {}
    best = {}                  # 종 → (확신, 프레임 idx)
    for fr in frames:
        for b in fr.get("boxes") or []:
            code = merge(b.get("cls"))
            if not code or code in EXCLUDE_FROM_COUNT:
                continue
            sp = kor(code)
            c = b.get("cls_conf") or 0
            if sp not in best or c > best[sp][0]:
                best[sp] = (c, fr.get("idx", 0))
    dom = video_name(v["dominant"])
    if is_empty(dom) or not best:
        mid = frames[len(frames) // 2].get("idx", 0) if frames else 0
        plan = [(EMPTY_SP, mid, 0, None)]
    else:
        plan = [(sp, idx, counts.get(sp), round(v["confidence"], 3) if sp == dom and v["confidence"]
                 is not None else round(c, 3)) for sp, (c, idx) in best.items()]
    made = 0
    conn.execute("DELETE FROM video_thumbs WHERE video_id=?", (vid,))
    for sp, idx, n, conf in plan:
        cf = clean_frame(conn, v, idx)
        if not cf:
            continue
        try:
            img = _load_rgb(cf[2])
            fe = _frame_entry(meta, idx) or {}
            boxes = [{**b, "sp": kor(merge(b.get("cls")))} for b in fe.get("boxes") or []
                     if merge(b.get("cls")) not in EXCLUDE_FROM_COUNT]
            im, nb = _thumb(img, boxes)
            buf = io.BytesIO()
            im.save(buf, "WEBP", quality=C.THUMB_Q, method=4)
            data = buf.getvalue()
            h = hashlib.sha1(data).hexdigest()[:20]
            p = cfg.frames_dir / "thumbs" / h[:2] / f"{h}.webp"
            if not p.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
            r, g, b = im.resize((1, 1)).getpixel((0, 0))
            conn.execute(
                "INSERT OR REPLACE INTO video_thumbs(video_id, species, frame_idx, path, hash, boxes, lqip,"
                " ai_count, ai_conf, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (vid, sp, idx, f"thumbs/{h[:2]}/{h}.webp", h, json.dumps(nb, ensure_ascii=False),
                 f"#{r:02x}{g:02x}{b:02x}", n, conf, now()))
            made += 1
        except Exception:
            log.exception("썸네일 실패 video=%s species=%s", vid, sp)
    if commit:
        conn.commit()
    return made


def backfill(conn, limit=None, where="1=1", args=()) -> dict:
    """썸네일이 없는 영상 채우기(원본 또는 깨끗한 프레임이 있을 때만)"""
    q = ("SELECT id FROM videos v WHERE NOT EXISTS (SELECT 1 FROM video_thumbs t WHERE t.video_id=v.id)"
         f" AND {where} ORDER BY id")
    if limit:
        q += f" LIMIT {int(limit)}"
    ok = miss = 0
    for r in conn.execute(q, args).fetchall():
        if build_video_thumbs(conn, r["id"], commit=False):
            ok += 1
        else:
            miss += 1
        if (ok + miss) % 50 == 0:
            conn.commit()
    conn.commit()
    return {"made": ok, "missing_source": miss}
