"""프레임별 박스를 '트랙'(같은 개체의 시계열)으로 묶는다.

파이프라인은 프레임마다 박스만 남기고 개체 ID 를 남기지 않는다.
검토 화면에서 "이 개체가 몇 번 프레임부터 몇 번까지 나오고, 그동안 종 판정이
흔들렸는가" 를 보려면 개체 단위로 이어붙여야 한다.

방법은 인접 프레임 간 IoU 그리디 매칭이다. 추적기를 새로 학습시키지 않고
이미 있는 박스만으로 만들 수 있어야 하므로 단순한 규칙을 쓴다.
  - IoU 가 IOU_MIN 이상인 박스끼리 잇는다 (큰 것부터)
  - MAX_GAP 프레임까지는 잠깐 놓쳐도 같은 개체로 본다 (트랙 끊김 표시는 남긴다)

좌표는 0~1 로 정규화해 내보낸다. 화면 크기와 무관하게 얹을 수 있어야 한다.
"""
import json
from collections import Counter

from .species import kor, display

IOU_MIN = 0.25          # 이보다 겹치면 같은 개체로 본다
MAX_GAP = 2             # 몇 프레임까지 놓쳐도 이어붙일지


def _iou(a, b):
    ax2, ay2 = a["x"] + a["w"], a["y"] + a["h"]
    bx2, by2 = b["x"] + b["w"], b["y"] + b["h"]
    iw = max(0, min(ax2, bx2) - max(a["x"], b["x"]))
    ih = max(0, min(ay2, by2) - max(a["y"], b["y"]))
    inter = iw * ih
    if inter <= 0:
        return 0.0
    ua = a["w"] * a["h"] + b["w"] * b["h"] - inter
    return inter / ua if ua > 0 else 0.0


def build(meta: dict) -> dict:
    """anomaly_json 을 받아 {tracks, frames, frame_counts, n_frames} 를 돌려준다."""
    frames = sorted((meta.get("frames") or []), key=lambda f: f.get("idx", 0))
    sub = meta.get("sub") or ""
    out_frames, counts = [], []
    for f in frames:
        out_frames.append({
            "idx": f.get("idx"),
            "W": f.get("W"), "H": f.get("H"),
            # 화면에는 박스가 그려지지 않은 원본(C)을 깔고 박스는 따로 얹는다.
            # 예전 배포본처럼 C 가 없으면 어쩔 수 없이 R 을 쓴다(박스가 두 번 보인다).
            "img": f"{sub}/{f['C']}" if f.get("C") else
                   (f"{sub}/{f.get('R') or f.get('L')}" if (f.get("R") or f.get("L")) else None),
            "clean": bool(f.get("C")),
        })
        counts.append(len(f.get("boxes") or []))

    tracks, live = [], []          # live: 아직 이어붙일 수 있는 트랙
    seq = 0
    for f in frames:
        fi = f.get("idx", 0)
        W, H = f.get("W") or 1, f.get("H") or 1
        boxes = f.get("boxes") or []
        cand = []
        for bi, b in enumerate(boxes):
            nb = {"x": b["x"] / W, "y": b["y"] / H, "w": b["w"] / W, "h": b["h"] / H}
            cand.append((bi, b, nb))

        # (트랙, 박스) 쌍을 IoU 높은 순으로 그리디 매칭
        pairs = []
        for t in live:
            last = t["samples"][-1]
            if fi - last["f"] > MAX_GAP:
                continue
            for bi, b, nb in cand:
                v = _iou(last["box_n"], nb)
                if v >= IOU_MIN:
                    pairs.append((v, t, bi, b, nb))
        pairs.sort(key=lambda p: -p[0])
        used_t, used_b = set(), set()
        for v, t, bi, b, nb in pairs:
            if id(t) in used_t or bi in used_b:
                continue
            used_t.add(id(t)); used_b.add(bi)
            last_f = t["samples"][-1]["f"]
            if fi - last_f > 1:
                t["gaps"].append([last_f + 1, fi - 1])
            t["samples"].append(_sample(fi, b, nb, bi))

        for bi, b, nb in cand:                      # 매칭 못 한 박스는 새 트랙
            if bi in used_b:
                continue
            seq += 1
            t = {"id": seq, "samples": [_sample(fi, b, nb, bi)], "gaps": []}
            tracks.append(t); live.append(t)

        live = [t for t in live if fi - t["samples"][-1]["f"] <= MAX_GAP]

    for t in tracks:
        _finish(t)
    tracks.sort(key=lambda t: (-len(t["samples"]), t["samples"][0]["f"]))
    for i, t in enumerate(tracks, 1):               # 화면에 보이는 번호는 1부터
        t["id"] = i

    return {"tracks": tracks, "frames": out_frames,
            "frame_counts": counts, "n_frames": len(out_frames)}


def _sample(fi, b, nb, bi=None):
    # bi = 그 프레임 안 박스 순번(S4: detections 행과 짝)
    return {"f": fi, "bi": bi, "sp": b.get("cls"), "sp_ko": display(b.get("cls"), b.get("cls_ko")),
            "conf": b.get("cls_conf"), "box_conf": b.get("box_conf"),
            "anomaly": bool(b.get("is_anomaly")),
            "box": [round(nb["x"], 5), round(nb["y"], 5),
                    round(nb["w"], 5), round(nb["h"], 5)],
            "box_n": nb}


def _finish(t):
    s = t["samples"]
    for x in s:
        x.pop("box_n", None)
    c = Counter(x["sp"] for x in s if x["sp"])
    n = sum(c.values()) or 1
    # 상위 후보 = 이 트랙이 프레임마다 무엇으로 분류됐는지의 분포.
    # 모델의 2·3순위 점수가 아니다 (파이프라인이 그것을 남기지 않는다).
    t["top"] = [[kor(k), round(v / n, 3)] for k, v in c.most_common(3)]
    dom = c.most_common(1)[0][0] if c else None
    t["sp"] = dom
    t["sp_ko"] = kor(dom) if dom else "미상"
    confs = [x["conf"] for x in s if x["conf"] is not None]
    bconfs = [x["box_conf"] for x in s if x["box_conf"] is not None]
    t["conf"] = round(max(confs), 3) if confs else 0.0
    t["conf_mean"] = round(sum(confs) / len(confs), 3) if confs else 0.0
    t["box_conf"] = round(max(bconfs), 3) if bconfs else 0.0
    t["from"] = s[0]["f"]; t["to"] = s[-1]["f"]
    t["n_samples"] = len(s)
    t["anomaly"] = any(x["anomaly"] for x in s)


def of_video(row) -> dict:
    try:
        meta = json.loads(row["anomaly_json"] or "{}")
    except Exception:
        meta = {}
    d = build(meta)
    d["sub"] = meta.get("sub") or ""
    return d
