"""영상 처리 파이프라인.

- torch/ultralytics/transformers 가 있으면 실제 추론
- 없으면 모의(mock) 모드: 프레임은 실제로 뽑고 박스만 가짜
- frame_mode="first" 면 0번 프레임 1장만 처리 (개발용, CPU에서도 빠름)
"""
import json, math, os, random, time
from collections import Counter, defaultdict
from pathlib import Path

from .species import (EMPTY_SP, kor, group_of, merge, EXCLUDE_FROM_COUNT, INTERNAL_ONLY,
                      MAMMAL_CATS, MAMMALS, BIRDS_SET, COEXIST)

VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".mpg", ".mpeg", ".wmv", ".m4v"}
from .mediameta import PHOTO_EXTS          # S3: 사진도 입력이다(1프레임 영상)
MEDIA_EXTS = VIDEO_EXTS | PHOTO_EXTS


def list_videos(folder) -> list:
    p = Path(folder)
    if not p.exists():
        return []
    return sorted([f for f in p.rglob("*") if f.suffix.lower() in VIDEO_EXTS])


def check_deps() -> dict:
    """필요 라이브러리 설치 여부"""
    out = {}
    for name, mod in [("opencv", "cv2"), ("pillow", "PIL"), ("numpy", "numpy"),
                      ("torch", "torch"), ("ultralytics", "ultralytics"),
                      ("transformers", "transformers")]:
        try:
            __import__(mod); out[name] = True
        except Exception:
            out[name] = False
    out["can_real"] = all(out.get(k) for k in
                          ("opencv", "pillow", "numpy", "torch", "ultralytics", "transformers"))
    out["can_frames"] = bool(out.get("opencv") and out.get("pillow"))
    return out


# ------------------------------------------------------------------
# 공통 유틸
# ------------------------------------------------------------------
def _area(b): return max(0, b[2] - b[0]) * max(0, b[3] - b[1])


def _inter(a, b):
    x1 = max(a[0], b[0]); y1 = max(a[1], b[1])
    x2 = min(a[2], b[2]); y2 = min(a[3], b[3])
    return max(0, x2 - x1) * max(0, y2 - y1)


def _iou(a, b):
    i = _inter(a, b); u = _area(a) + _area(b) - i
    return i / u if u > 0 else 0


def _ioa(a, b):
    i = _inter(a, b); return i / (min(_area(a), _area(b)) or 1)


def read_image(path):
    """S3: 사진 한 장 → BGR 프레임. 윈도우 한글 경로에서도 열리게 imdecode 를 쓰고,
    cv2 가 못 읽는 형식(HEIC 등)은 PIL 로 연다. 실패하면 None."""
    try:
        import cv2, numpy as np
        buf = np.fromfile(str(path), dtype=np.uint8)
        f = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        if f is not None and f.size:
            return f
    except Exception:
        pass
    try:
        import numpy as np
        from PIL import Image
        with Image.open(str(path)) as im:
            rgb = np.asarray(im.convert("RGB"))
        return rgb[:, :, ::-1].copy()
    except Exception:
        return None


def _short_path(p):
    """윈도우 짧은 경로(8.3, 예: C:\\임시\\캠트랩~1\\) — 한글 · 띄어쓰기가 없는 이름. 못 얻으면 None"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 1024)
        s = buf.value if n else None
        return s if s and s.isascii() else None
    except Exception:
        return None


def open_capture(vpath):
    """S4: 영상 열기 — 한글 · 띄어쓰기 경로에서도 반드시 열리게(기술참고 §7).
    ① 그대로 ② 윈도우 짧은 경로(8.3) ③ 영문 임시 폴더로 복사해서. 반환 (cap, 뒷정리 함수) · 못 열면 (None, …)"""
    import cv2
    cap = cv2.VideoCapture(str(vpath))
    if cap.isOpened():
        return cap, (lambda: None)
    cap.release()
    s = str(vpath)
    if s.isascii() or not Path(s).is_file():
        return None, (lambda: None)
    sp = _short_path(s)
    if sp:
        cap = cv2.VideoCapture(sp)
        if cap.isOpened():
            return cap, (lambda: None)
        cap.release()
    import shutil, tempfile
    tmp_root = Path(os.environ.get("SystemDrive", "C:") + "\\camtrap_tmp") if os.name == "nt" \
        else Path(tempfile.gettempdir())
    try:
        tmp_root.mkdir(parents=True, exist_ok=True)
        if not str(tmp_root).isascii():
            return None, (lambda: None)
        fd, tmp = tempfile.mkstemp(suffix=Path(s).suffix.lower(), dir=str(tmp_root))
        os.close(fd)
        shutil.copyfile(s, tmp)
    except OSError:
        return None, (lambda: None)

    def _rm():
        try:
            os.remove(tmp)
        except OSError:
            pass
    cap = cv2.VideoCapture(tmp)
    if cap.isOpened():
        return cap, _rm
    cap.release()
    _rm()
    return None, (lambda: None)


def read_frames(vpath, fps_sample=1, max_frames=None):
    """영상에서 프레임 추출. max_frames=1 이면 0번 프레임만.
    S3: 사진(JPG · PNG 등)은 1프레임 영상으로 — 같은 파이프라인을 그대로 탄다."""
    if Path(str(vpath)).suffix.lower() in PHOTO_EXTS:
        f = read_image(vpath)
        return ([f], (f.shape[1], f.shape[0])) if f is not None else ([], None)
    import cv2
    cap, done = open_capture(vpath)          # S4: 한글 경로 대비(짧은 경로 · 영문 임시 복사)
    if cap is None:
        return [], None
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    step = max(1, round(fps / max(fps_sample, 0.01)))
    frames, wh, i, fail = [], None, 0, 0
    while True:
        ok, f = cap.read()
        if not ok:
            fail += 1
            if fail > 30: break
            continue
        fail = 0
        if f is None or f.size == 0: continue
        if wh is None: wh = (f.shape[1], f.shape[0])
        if i % step == 0:
            frames.append(f)
            if max_frames and len(frames) >= max_frames:
                break
        i += 1
    cap.release()
    done()
    return frames, wh


def draw_result(frame_bgr, records, dominant, out_left, out_right, quality=85,
                out_clean=None, clean_quality=95, refl=None):
    """좌: 분류 라벨 / 우: 박스만. 두 장 저장.

    out_clean 을 주면 아무것도 그리지 않은 원본 프레임도 한 장 더 저장한다.
    벡터 DB 에 넣을 크롭은 반드시 이 깨끗한 프레임에서 잘라야 한다.
    (박스 선이 그려진 이미지를 자르면 추론 때 쓴 크롭과 화소가 달라진다)
    refl 은 수면 비침으로 판정돼 제거된 박스 목록 — 좌측에만 회색으로 표시.
    """
    import cv2
    from PIL import Image, ImageDraw, ImageFont

    COLORS = [(255, 80, 80), (80, 255, 80), (80, 150, 255), (255, 255, 80),
              (255, 80, 255), (80, 255, 255), (255, 150, 80), (150, 80, 255)]
    H, W = frame_bgr.shape[:2]
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    if out_clean:
        Image.fromarray(rgb).save(out_clean, quality=clean_quality)
    L = Image.fromarray(rgb); R = Image.fromarray(rgb.copy())
    dL, dR = ImageDraw.Draw(L), ImageDraw.Draw(R)
    try:
        fnt = ImageFont.truetype("malgun.ttf", max(15, H // 36))
    except Exception:
        try:
            fnt = ImageFont.truetype(
                "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf", max(15, H // 36))
        except Exception:
            fnt = ImageFont.load_default()

    lw = max(2, W // 350)

    def _label(dr, x1, y1, text, col):
        bb = dr.textbbox((0, 0), text, font=fnt)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        lx, ly = x1, y1 - th - 5
        if ly < 0: ly = y1 + 3
        if lx + tw + 6 > W: lx = W - tw - 6
        if lx < 0: lx = 0
        dr.rectangle([lx, ly, lx + tw + 6, ly + th + 5], fill=col)
        dr.text((lx + 3, ly + 2), text, font=fnt, fill=(0, 0, 0))

    for r in (refl or []):                      # 수면 비침으로 제거된 박스
        x1, y1, x2, y2 = [int(v) for v in r["bx"]]
        dL.rectangle([x1, y1, x2, y2], outline=(150, 150, 150), width=lw)
        _label(dL, x1, y1, "비침 ✕", (150, 150, 150))

    boxes_meta = boxes_meta_of(records, dominant)
    for n, (r, b) in enumerate(zip(_kept_sorted(records), boxes_meta), 1):
        x1, y1, x2, y2 = [int(v) for v in r["bx"]]
        col = COLORS[(n - 1) % len(COLORS)]
        dL.rectangle([x1, y1, x2, y2], outline=col, width=lw)
        dR.rectangle([x1, y1, x2, y2], outline=col, width=lw)
        _label(dL, x1, y1, f"{n} {b['cls_ko']} {r['cc']:.0%}", col)
    L.save(out_left, quality=quality)
    R.save(out_right, quality=quality)
    return boxes_meta, W, H


def _kept_sorted(records):
    return sorted([r for r in records if r.get("kept")], key=lambda r: r["bx"][0])


def boxes_meta_of(records, dominant):
    """남은 박스 → 화면 · DB(detections)용 목록. 그림을 그리지 않는 서버 판독(C3)도 같은 값"""
    dom_m = merge(dominant) if dominant else None
    out = []
    for r in _kept_sorted(records):
        x1, y1, x2, y2 = [int(v) for v in r["bx"]]
        cls_m = merge(r["cls"])                 # night_duck → duck 통일 표기
        out.append({"x": x1, "y": y1, "w": x2 - x1, "h": y2 - y1,
                    "cls": cls_m, "cls_ko": kor(cls_m),
                    "cls_conf": round(r["cc"], 3),
                    "box_conf": round(r.get("sc", 0), 3),
                    "is_anomaly": bool(dom_m and cls_m != dom_m
                                       and cls_m not in EXCLUDE_FROM_COUNT)})
    return out


def summarize(per_frame, n_frames, dominant):
    """프레임별 kept → 종별 최대 마리수 / 최대카운트 프레임 / 이상종 위치"""
    frame_counts = []
    species_max = Counter()
    anomalies = []
    for fidx, recs in enumerate(per_frame):
        c = Counter()
        for bi, r in enumerate(recs):
            if not r.get("kept"): continue
            cls = merge(r["cls"])
            if cls in EXCLUDE_FROM_COUNT: continue
            c[cls] += 1
            if dominant and cls != merge(dominant):
                anomalies.append({"species": cls, "species_ko": kor(cls),
                                  "frame": fidx, "box": bi,
                                  "conf": round(r["cc"], 3)})
        for k, v in c.items():
            species_max[k] = max(species_max[k], v)
        frame_counts.append(sum(c.values()))

    peak = int(max(range(len(frame_counts)), key=lambda i: frame_counts[i])) if frame_counts else 0
    # 종별로 가장 확신도 높은 1개를 대표로 삼되,
    # 그 종이 나온 프레임 목록을 모두 남긴다 (화면의 '다른 종으로 이동' 버튼용)
    best, hits = {}, {}
    for a in anomalies:
        sp = a["species"]
        hits.setdefault(sp, []).append({"frame": a["frame"], "box": a["box"],
                                        "conf": a["conf"]})
        if sp not in best or a["conf"] > best[sp]["conf"]:
            best[sp] = a
    for sp, a in best.items():
        seen, order = set(), []
        for h in sorted(hits[sp], key=lambda h: -h["conf"]):
            if h["frame"] not in seen:
                seen.add(h["frame"]); order.append(h)
        a["hits"] = order            # 확신도 높은 프레임부터
        a["n_frames"] = len(order)
    return dict(species_max=dict(species_max), peak_frame=peak,
                anomalies=sorted(best.values(), key=lambda a: -a["conf"]),
                frame_counts=frame_counts)


# ------------------------------------------------------------------
# 모의 파이프라인
# ------------------------------------------------------------------
def frame_saturation(frames):
    """S2: 낮/밤 판정용 채도 — 대표 프레임 3장(처음 · 가운데 · 끝)의 HSV S 평균의 중앙값.

    IR 야간 영상은 흑백이라 채도가 0 에 가깝다. 기준값과의 비교(야간 여부)는 DB 설정을
    읽을 수 있는 runner 에서 한다. 프레임이 없으면 None.
    """
    if not frames:
        return None
    n = len(frames)
    picks = sorted({0, n // 2, n - 1})
    vals = []
    try:
        import cv2
        for i in picks:
            vals.append(float(cv2.cvtColor(frames[i], cv2.COLOR_BGR2HSV)[:, :, 1].mean()))
    except Exception:
        return None
    vals.sort()
    return round(vals[len(vals) // 2], 2)


class MockPipeline:
    name = "모의"

    def __init__(self, model_path=None, opts=None):
        self.opts = opts or {}
        self.classes = ["gorani", "roedeer", "wildboar", "duck", "heron_egret",
                        "raccoondog", "leopardcat", "hare"]
        info_path = Path(model_path or "") / "dino_meta.json"
        if info_path.exists():
            try:
                cls = json.load(open(info_path, encoding="utf-8")).get("classes", [])
                # night_duck 등 내부 전용 클래스는 모의 데이터에 쓰지 않는다
                cls = sorted({merge(c) for c in cls if c not in INTERNAL_ONLY})
                if cls: self.classes = cls
            except Exception:
                pass

    def process(self, vpath, frames_dir, opts):
        """개체가 프레임마다 조금씩 움직이는 '트랙' 방식 모의 데이터"""
        rnd = random.Random(hash(str(vpath)) & 0xFFFFFFFF)
        if opts.get("frame_mode") == "first":
            max_frames = 1
        else:
            max_frames = int(opts.get("mock_max_frames", 30))

        frames, wh = [], None
        if opts.get("_frames") is not None:      # C1: 보관소 프레임으로 판독(서버 — 원본 영상 없음)
            frames, wh = opts["_frames"]
            max_frames = len(frames)
        else:
            try:
                frames, wh = read_frames(vpath, opts.get("fps_sample", 1), max_frames)
            except Exception:
                pass
        n = len(frames) if frames else max_frames
        W, H = wh or (1920, 1080)

        dominant = rnd.choice(self.classes)
        others = [c for c in self.classes if c != dominant] or [dominant]
        n_animals = rnd.choices([1, 2, 3, 4], weights=[45, 30, 18, 7])[0]

        # 개체별 트랙 생성: 시작 위치 + 이동 방향
        tracks = []
        for _ in range(n_animals):
            bw = rnd.randint(int(W * .07), int(W * .22))
            bh = int(bw * rnd.uniform(.55, .95))
            tracks.append({
                "x": rnd.randint(0, max(1, W - bw)),
                "y": rnd.randint(int(H * .25), max(int(H * .25) + 1, H - bh)),
                "w": bw, "h": bh,
                "dx": rnd.uniform(-W * .012, W * .012),
                "dy": rnd.uniform(-H * .004, H * .004),
                "enter": rnd.randint(0, max(0, n // 3)),      # 등장 프레임
                "leave": rnd.randint(int(n * .6), n),          # 퇴장 프레임
                "conf": rnd.uniform(.62, .95),
            })

        # 이상종(우세종과 다른 종)이 나타날 프레임 1~2개
        anomaly_frames = set()
        if n > 3 and rnd.random() < .55:
            anomaly_frames = set(rnd.sample(range(n), rnd.choice([1, 2])))
        anomaly_species = rnd.choice(others)

        per_frame = []
        for fi in range(n):
            recs = []
            for t in tracks:
                if not (t["enter"] <= fi < t["leave"]):
                    continue
                jitter = lambda v: v * rnd.uniform(.6, 1.4)
                x = int(max(0, min(W - t["w"], t["x"] + jitter(t["dx"]) * fi)))
                y = int(max(0, min(H - t["h"], t["y"] + jitter(t["dy"]) * fi)))
                w = int(t["w"] * rnd.uniform(.92, 1.08))
                h = int(t["h"] * rnd.uniform(.92, 1.08))
                cls = dominant
                if fi in anomaly_frames and recs == []:
                    cls = anomaly_species
                elif rnd.random() < .015:
                    cls = rnd.choice(others)
                recs.append({
                    "bx": (x, y, min(W, x + w), min(H, y + h)),
                    "sc": round(min(.99, t["conf"] * rnd.uniform(.9, 1.08)), 3),
                    "cls": cls,
                    "cc": round(rnd.uniform(.55, .99), 3),
                    "kept": True,
                })
            per_frame.append(recs)

        return self._finish(vpath, frames, per_frame, dominant, frames_dir, W, H, opts)

    def _finish(self, vpath, frames, per_frame, dominant, frames_dir, W, H, opts,
                confidence=None, refl_per_frame=None):
        # S3: 업로드 판독은 여러 카메라의 같은 이름(IMG_0001.MP4)이 한 실행에 들어오므로
        #     프레임 폴더 이름을 부르는 쪽이 정한다(없으면 0831 과 같이 파일 이름)
        base = opts.get("frame_base") or Path(vpath).stem
        summ = summarize(per_frame, len(per_frame), dominant)
        if opts.get("_archive"):
            # C3: 서버 판독 — 프레임은 보관소에 있고 박스는 화면이 그린다. 그림 파일을 만들지 않고
            #     C 칸에는 옛 모양 주소(u<받기 번호>/fNNN_C.jpg)만 — archive.virtual_frame 이 보관소로 잇는다
            frames_meta = [{"idx": fi, "L": None, "R": None, "C": f"{base}/f{fi:03d}_C.jpg", "W": W, "H": H,
                            "boxes": boxes_meta_of(recs, dominant)} for fi, recs in enumerate(per_frame)]
            return self._result(vpath, frames, per_frame, dominant, summ, frames_meta, confidence)
        vdir = Path(frames_dir) / base
        vdir.mkdir(parents=True, exist_ok=True)

        # 깨끗한 프레임(C)은 항상 저장한다 — 벡터 DB 크롭 · 트랙 · 베스트 컷이 쓴다.
        # 2026-09-22: 끄는 옵션 save_clean_frames 삭제(0831 부터 설정이 판독 옵션으로 전달되지 않아
        # 실제로는 늘 켜져 있었다). 빠진 옛 결과는 thumbs.clean_frame 이 원본에서 다시 뽑는다.
        save_clean = True

        frames_meta = []
        for fi, recs in enumerate(per_frame):
            lp = vdir / f"f{fi:03d}_L.jpg"; rp = vdir / f"f{fi:03d}_R.jpg"
            cp = (vdir / f"f{fi:03d}_C.jpg") if save_clean else None
            if frames and fi < len(frames):
                boxes, W, H = draw_result(frames[fi], recs, dominant, lp, rp,
                                          out_clean=cp,
                                          refl=(refl_per_frame[fi]
                                                if refl_per_frame else None))
            else:
                boxes = [{"x": r["bx"][0], "y": r["bx"][1],
                          "w": r["bx"][2] - r["bx"][0], "h": r["bx"][3] - r["bx"][1],
                          "cls": r["cls"], "cls_ko": kor(r["cls"]),
                          "cls_conf": r["cc"], "box_conf": r["sc"],
                          "is_anomaly": r["cls"] != dominant} for r in recs]
                _placeholder(lp, W, H, f"{base} f{fi}")
                _placeholder(rp, W, H, f"{base} f{fi}")
            frames_meta.append({"idx": fi, "L": f"{base}/f{fi:03d}_L.jpg",
                                "R": f"{base}/f{fi:03d}_R.jpg",
                                "C": (f"{base}/f{fi:03d}_C.jpg"
                                      if cp and Path(cp).exists() else None),
                                "W": W, "H": H, "boxes": boxes})

        return self._result(vpath, frames, per_frame, dominant, summ, frames_meta, confidence)

    def _result(self, vpath, frames, per_frame, dominant, summ, frames_meta, confidence):
        # 실제 파이프라인은 계산된 신뢰도를 넘기고, 모의는 임시값을 쓴다
        conf = confidence if confidence is not None \
            else 0.5 + 0.4 * (len(summ["species_max"]) == 1)
        return dict(
            filename=Path(vpath).name, src_path=str(vpath),
            dominant=merge(dominant), dominant_ko=kor(merge(dominant)),
            category=group_of(merge(dominant)),
            confidence=round(conf, 3),
            counts={kor(k): v for k, v in summ["species_max"].items()},
            counts_raw=summ["species_max"],
            n_frames=len(per_frame), peak_frame=summ["peak_frame"],
            frame_counts=summ["frame_counts"],
            sat_mean=frame_saturation(frames),
            anomalies=summ["anomalies"], frames=frames_meta)


def _placeholder(path, W, H, text):
    try:
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (min(W, 640), min(H, 360)), (35, 38, 44))
        ImageDraw.Draw(im).text((14, 14), text, fill=(150, 155, 165))
        im.save(path, quality=70)
    except Exception:
        Path(path).write_bytes(b"")


# ------------------------------------------------------------------
# 실제 파이프라인
# ------------------------------------------------------------------
def sam_imgsz(opts):
    """C1: SAM3 입력 크기(pipeline.sam_imgsz). 없음 · 0 · 빈칸 = ultralytics 기본값. 정수 하나 또는 [높이, 너비]"""
    v = (opts or {}).get("sam_imgsz")
    if v in (None, "", 0, "0"):
        return None
    if isinstance(v, (list, tuple)):
        v = [int(x) for x in v][:2]
        return v if all(x > 0 for x in v) else None
    v = int(v)
    return v if v > 0 else None


class RealPipeline(MockPipeline):
    name = "실제"

    def __init__(self, model_path, opts):
        self.model_path = Path(model_path)
        self.opts = opts
        self._loaded = False

    def load(self, dino_dir, sam_ckpt, device=None):
        import numpy as np, torch, json as _json
        from transformers import AutoModel, AutoImageProcessor
        from ultralytics.models.sam import SAM3SemanticPredictor

        self.np = np; self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")

        self.set_db(self.model_path)

        self.processor = AutoImageProcessor.from_pretrained(str(dino_dir))
        self.dino = AutoModel.from_pretrained(str(dino_dir)).to(self.device).eval()
        ov = dict(conf=self.opts.get("sam_conf", 0.65), task="segment", mode="predict",
                  model=str(sam_ckpt), verbose=False, save=False, show=False,
                  retina_masks=False, device=self.device)
        imgsz = sam_imgsz(self.opts)
        if imgsz:                  # C1: 비우면 ultralytics 기본값(지금 640 → 644) 그대로 — 0831 과 같은 계산
            ov["imgsz"] = imgsz
        self.sam = SAM3SemanticPredictor(overrides=ov)
        self._loaded = True
        return self.device

    def set_db(self, model_path):
        """참조 DB(dino_emb · dino_label · dino_meta) 교체. S7: GPU 서버가 버전을 바꿀 때도 쓴다"""
        import json as _json
        np, torch = self.np, self.torch
        self.model_path = Path(model_path)
        emb = np.load(self.model_path / "dino_emb.npy")
        self.labels = np.load(self.model_path / "dino_label.npy")
        self.classes = _json.load(open(self.model_path / "dino_meta.json",
                                       encoding="utf-8"))["classes"]
        self.emb_t = torch.from_numpy(emb.astype("float32")).to(self.device)
        self.cls2idx = {c: i for i, c in enumerate(self.classes)}
        self.bg_idx = self.cls2idx.get("background", 0)

    # --- detection ---
    def _detect(self, frame, tmp_path):
        import cv2
        ok, buf = cv2.imencode(".jpg", frame)       # S4: cv2.imwrite 는 윈도우 한글 경로에 못 쓴다
        if ok:
            buf.tofile(str(tmp_path))
        self.sam.set_image(str(tmp_path))
        res = self.sam(text=["animal", "bird"])
        r = res[0] if isinstance(res, (list, tuple)) else res
        out = []
        if getattr(r, "boxes", None) is not None and r.boxes is not None:
            xyxy = r.boxes.xyxy.cpu().numpy()
            cf = (r.boxes.conf.cpu().numpy() if r.boxes.conf is not None
                  else self.np.ones(len(xyxy)))
            for b, c in zip(xyxy, cf):
                out.append((float(b[0]), float(b[1]), float(b[2]), float(b[3]), float(c)))
        return out

    def _grow_nms(self, dets, W, H):
        pad = self.opts.get("det_pad", .08)
        t_iou = self.opts.get("det_nms_iou", .6); t_ioa = self.opts.get("det_nms_ioa", .8)
        g = []
        for (x1, y1, x2, y2, sc) in dets:
            bw = (x2 - x1) * pad; bh = (y2 - y1) * pad
            g.append((max(0, x1 - bw), max(0, y1 - bh), min(W, x2 + bw), min(H, y2 + bh), sc))
        g.sort(key=lambda d: -d[4]); keep = []
        for d in g:
            if not any(_iou(d[:4], k[:4]) > t_iou or _ioa(d[:4], k[:4]) > t_ioa for k in keep):
                keep.append(d)
        return keep

    def _embed(self, crops):
        """크롭(PIL RGB) → 정규화된 DINOv3 CLS 특징값(torch, n×d). S7: 학습 · 유사 비교도 이 함수"""
        torch = self.torch
        B = self.opts.get("emb_batch", 32)
        outs = []
        with torch.no_grad():
            for i in range(0, len(crops), B):
                inp = self.processor(images=crops[i:i + B], return_tensors="pt").to(self.device)
                out = self.dino(**inp)
                outs.append(torch.nn.functional.normalize(out.last_hidden_state[:, 0, :], dim=1))
        return torch.cat(outs, 0) if outs else None

    def _embed_votes(self, crops):
        if not crops: return []
        torch = self.torch
        K = self.opts.get("knn_k", 10)
        res = []
        emb = self._embed(crops)
        with torch.no_grad():
            sims = emb @ self.emb_t.T
            idx = torch.topk(sims, min(K, sims.shape[1]), dim=1).indices.cpu().numpy()
        for bi in range(len(crops)):
            res.append(Counter(self.labels[idx[bi]].tolist()))
        return res

    # ---- v5 휴리스틱 ----
    def _top1(self, vt):
        total = sum(vt.values()) or 1
        c, n = vt.most_common(1)[0]
        return self.classes[c], n / total

    def _smooth(self, fd):
        """시계열 투표 스무딩: 앞뒤 프레임의 같은 자리(IoU≥기준) 박스 표를 합산"""
        tw = int(self.opts.get("track_win", 2))
        ti = self.opts.get("track_iou", .5)
        out = []
        for fi, row in enumerate(fd):
            nrow = []
            for (bx, sc, vt) in row:
                agg = Counter(vt)
                for nf in range(max(0, fi - tw), min(len(fd), fi + tw + 1)):
                    if nf == fi: continue
                    for (bx2, _sc2, vt2) in fd[nf]:
                        if _iou(bx, bx2) >= ti:
                            agg += vt2
                nrow.append((bx, sc, agg))
            out.append(nrow)
        return out

    def _is_reflection_pair(self, top, bot, pt, pb):
        """위(진짜 왜가리)/아래(수면 비침) 박스 쌍인지 기하+확률로 판정"""
        o = self.opts
        ox = max(0.0, min(top[2], bot[2]) - max(top[0], bot[0]))
        minw = min(top[2] - top[0], bot[2] - bot[0]) or 1
        if ox / minw < o.get("refl_xovl", .5): return False
        th = (top[3] - top[1]) or 1; gap = bot[1] - top[3]
        if not (-o.get("refl_vovl", .5) * th <= gap <= o.get("refl_vgap", .5) * th):
            return False
        ar = _area(bot) / (_area(top) or 1)
        if not (o.get("refl_ar_lo", .4) <= ar <= o.get("refl_ar_hi", 2.5)):
            return False
        if not (pt[0] >= pb[0] and pb[1] > pt[1] and pb[1] >= o.get("refl_min", .10)):
            return False
        return True

    def _stage1(self, frames, W, H, tmp):
        """프레임들 → 프레임마다 [(박스 xyxy, 박스 신뢰도, kNN 표 Counter{라벨 번호: 표})]"""
        import cv2
        from PIL import Image
        pad = self.opts.get("crop_pad", .06)
        fd = []
        for f in frames:
            dets = self._grow_nms(self._detect(f, tmp), W, H)
            crops, boxes = [], []
            for (x1, y1, x2, y2, sc) in dets:
                bw = int((x2 - x1) * pad); bh = int((y2 - y1) * pad)
                a = max(0, int(x1) - bw); b = max(0, int(y1) - bh)
                cc = min(W, int(x2) + bw); dd = min(H, int(y2) + bh)
                if cc <= a or dd <= b: continue
                sub = f[b:dd, a:cc]
                if sub.size == 0: continue
                crops.append(Image.fromarray(cv2.cvtColor(sub, cv2.COLOR_BGR2RGB)))
                boxes.append(((a, b, cc, dd), sc))
            votes = self._embed_votes(crops)
            fd.append([(bx, sc, vt) for (bx, sc), vt in zip(boxes, votes)])
        return fd

    def process(self, vpath, frames_dir, opts):
        max_frames = 1 if opts.get("frame_mode") == "first" else opts.get("max_frames")
        if opts.get("_frames") is not None:      # C1: 보관소 프레임으로 판독(서버 — 원본 영상 없음)
            frames, wh = opts["_frames"]
        else:
            frames, wh = read_frames(vpath, opts.get("fps_sample", 1), max_frames)
        if not frames:
            return dict(filename=Path(vpath).name, src_path=str(vpath),
                        dominant=None, dominant_ko=EMPTY_SP, category="배경",
                        confidence=0.0, counts={}, counts_raw={},
                        n_frames=0, peak_frame=0, anomalies=[], frames=[])
        W, H = wh
        tmp = Path(frames_dir) / "_tmp.jpg"
        # 영상이 든 상위 폴더명이 포유류 분류면 '포유류 우선권' 적용
        is_mammal = Path(vpath).parent.name in MAMMAL_CATS

        # 1) 탐지 → 크롭 → kNN 투표 (클래스 병합 없이 원본 표 그대로)
        #    S7: GPU 가 필요한 단계는 여기뿐 — 원격판(RemotePipeline)은 이 함수만 GPU 서버에 보낸다
        fd = self._stage1(frames, W, H, tmp)
        self.last_raw = fd                    # C1: 보관소 ai_<버전>.json 에 남길 1단계 결과(박스 · 신뢰도 · kNN 표)

        # 2) 시계열 투표 스무딩
        fd = self._smooth(fd)

        # 3) 우세종 = 박스신뢰도 × 분류확률^1.5 × 면적비^0.5 (배경·비침 제외)
        pw = self.opts.get("prob_pow", 1.5); aw = self.opts.get("area_pow", .5)
        S = Counter()
        for row in fd:
            for (bx, sc, vt) in row:
                c, pb = self._top1(vt)
                if c in ("background", "heron_reflection"): continue
                S[c] += sc * (pb ** pw) * ((_area(bx) / (W * H)) ** aw)
        dominant = S.most_common(1)[0][0] if S else None
        dom_is_bird = dominant in BIRDS_SET

        # 4) 포유류 우선권 — 영상 단위 기준종만 바꾼다
        priority = None
        if is_mammal:
            if dominant in MAMMALS:
                priority = dominant
            else:
                mS = {k: v for k, v in S.items() if k in MAMMALS}
                priority = max(mS, key=mS.get) if mS else None
        effective = priority or dominant      # 카운트·신뢰도·이상종의 기준종

        has_refl = "heron_reflection" in self.cls2idx
        hi = self.cls2idx.get("heron_egret")
        h_ioa = self.opts.get("hard_ioa", .9); h_iou = self.opts.get("hard_iou", .7)

        # 5) 프레임별 판정 (v5)
        per_frame, refl_per_frame = [], []
        for row in fd:
            recs = []
            for (bx, sc, vt) in row:
                total = sum(vt.values()) or 1
                t1c, t1p = self._top1(vt)
                is_refl = (t1c == "heron_reflection")
                p_heron = (vt.get(hi, 0) / total) if hi is not None else 0.0
                p_refl = ((vt.get(self.cls2idx["heron_reflection"], 0) / total)
                          if has_refl else 0.0)
                if is_mammal and priority is not None and priority in self.cls2idx:
                    pi = self.cls2idx[priority]
                    vp = vt.get(pi, 0); vb = vt.get(self.bg_idx, 0)
                    cn, pb, keep = ((priority, vp / total, True) if vp >= vb
                                    else ("background", vb / total, False))
                elif (dominant is not None and dominant not in COEXIST
                      and dominant in self.cls2idx):
                    di = self.cls2idx[dominant]
                    vp = vt.get(di, 0); vb = vt.get(self.bg_idx, 0)
                    cn, pb, keep = ((dominant, vp / total, True) if vp >= vb
                                    else ("background", vb / total, False))
                else:
                    cn, pb = t1c, t1p; keep = (cn != "background")
                    if dom_is_bird and cn in MAMMALS: keep = False
                # 비침 단독 승격(의도된 설계): 비친 왜가리만 찍혀도 왜가리로 인정
                if is_refl and hi is not None:
                    cn, pb, keep = "heron_egret", p_heron, True
                recs.append({"bx": bx, "sc": sc, "cls": cn, "cc": pb,
                             "is_refl": is_refl, "p_heron": p_heron,
                             "p_refl": p_refl, "rr": False, "kept": False,
                             "keep": keep})
            # 왜가리류가 2개 이상이면 비침 제거 (kNN 판정 + 위/아래 기하 판정)
            hidx = [j for j, r in enumerate(recs)
                    if r["cls"] == "heron_egret" and r["keep"]]
            if len(hidx) >= 2:
                for j in hidx:
                    if recs[j]["is_refl"]: recs[j]["rr"] = True
                for a in hidx:
                    for b in hidx:
                        if a == b or recs[b]["rr"]: continue
                        A, B = recs[a], recs[b]
                        if (A["bx"][1] + A["bx"][3]) / 2 >= (B["bx"][1] + B["bx"][3]) / 2:
                            continue
                        if self._is_reflection_pair(
                                A["bx"], B["bx"],
                                (A["p_heron"], A["p_refl"]),
                                (B["p_heron"], B["p_refl"])):
                            recs[b]["rr"] = True
            # 하드 겹침 제거
            cand = sorted([r for r in recs if r["keep"] and not r["rr"]],
                          key=lambda r: -(r["sc"] * (r["cc"] ** pw)))
            alive = []
            for r in cand:
                if not any(_ioa(r["bx"], a["bx"]) > h_ioa
                           or _iou(r["bx"], a["bx"]) > h_iou for a in alive):
                    r["kept"] = True; alive.append(r)
            per_frame.append(recs)
            refl_per_frame.append([r for r in recs if r["rr"]])

        # 6) 최종 신뢰도 = (0.2×등장비율+0.8) × 분류확률평균 × 박스신뢰도평균
        #    기준종 = priority or dominant (우선권 발동 시에도 0이 되지 않게)
        eff_m = merge(effective) if effective else None
        probs = [r["cc"] for recs in per_frame for r in recs
                 if r["kept"] and merge(r["cls"]) == eff_m]
        bconf = [r["sc"] for recs in per_frame for r in recs
                 if r["kept"] and merge(r["cls"]) == eff_m]
        present = sum(1 for recs in per_frame
                      if any(r["kept"] and merge(r["cls"]) == eff_m for r in recs))
        pr = present / len(per_frame) if per_frame else 0
        avg_p = sum(probs) / len(probs) if probs else 0
        avg_b = sum(bconf) / len(bconf) if bconf else 0
        confidence = round((0.2 * pr + 0.8) * avg_p * avg_b, 3)

        return self._finish(vpath, frames, per_frame, effective, frames_dir, W, H,
                            opts, confidence=confidence,
                            refl_per_frame=refl_per_frame)


def make_pipeline(model_path, opts, prefer_real=True, inference=None):
    """가능하면 실제, 아니면 모의. S7: inference.backend 가 remote 면 GPU 서버 판독(원격)"""
    deps = check_deps()
    if (inference or {}).get("backend") == "engine":      # C1: 서버 — 같은 프로세스의 GPU 엔진(gpu_server)
        from .inference.engine import EnginePipeline, attached
        if attached():
            return EnginePipeline(model_path, opts), deps
    if (inference or {}).get("backend") == "remote":
        from .inference.remote import RemotePipeline
        return RemotePipeline(model_path, opts, inference), deps
    if prefer_real and deps["can_real"]:
        return RealPipeline(model_path, opts), deps
    return MockPipeline(model_path, opts), deps
