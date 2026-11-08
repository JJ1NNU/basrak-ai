"""Seq-Bbox Matching — 영상 단위 튜블릿 연결로 미검출을 복구한다.

원 논문: Belhassen et al., "Improving Video Object Detection by Seq-Bbox Matching",
VISAPP 2019. (YOLOv3 68.6 → 80.9 mAP, 속도는 23 → 38 FPS)

3단계
  1. 프레임 단위 박스 매칭  — 인접 프레임의 박스를 IoU로 이어 튜블릿을 만든다
  2. 프레임 단위 재점수화    — 같은 튜블릿의 박스는 같은 개체이므로 신뢰도를 공유한다
  3. 튜블릿 단위 연결        — 끊긴 튜블릿의 끝과 시작을 매칭하고 **사이 구간을 보간**한다
                               ← 검출기가 아예 못 본 프레임에 박스를 새로 만든다

⚠️ 이 입력(run2)은 이미 score 0.65에서 잘려 있다.
   → 2단계(약한 검출 구제)는 구제할 대상이 거의 없어 효과가 제한적이다.
   → 실질 이득은 **3단계 보간**에서 나온다.

클래스 처리
  검출 단계의 정답은 단일 `animal` 이므로 **클래스 무관(class-agnostic)으로 연결**하고,
  튜블릿마다 종을 가중 투표로 정한다(가중치 = 박스신뢰도 × 분류확률).
  덤으로 프레임마다 종이 튀는 현상(species flicker)이 정리된다.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np


# --------------------------------------------------------------------------- #
def iou_mat(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """a, b: (N,4),(M,4) xyxy"""
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    x0 = np.maximum(a[:, None, 0], b[None, :, 0]); y0 = np.maximum(a[:, None, 1], b[None, :, 1])
    x1 = np.minimum(a[:, None, 2], b[None, :, 2]); y1 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.clip(x1 - x0, 0, None) * np.clip(y1 - y0, 0, None)
    aa = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1]); bb = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / (aa[:, None] + bb[None, :] - inter + 1e-9)


def greedy_match(A: np.ndarray, B: np.ndarray, thr: float) -> list[tuple[int, int]]:
    """IoU 내림차순 탐욕 1:1 매칭."""
    M = iou_mat(A, B)
    pairs, usedA, usedB = [], set(), set()
    idx = np.dstack(np.unravel_index(np.argsort(-M, axis=None), M.shape))[0] if M.size else []
    for i, j in idx:
        if M[i, j] < thr:
            break
        if i in usedA or j in usedB:
            continue
        usedA.add(int(i)); usedB.add(int(j)); pairs.append((int(i), int(j)))
    return pairs


def size_ok(b1, b2, lo=0.5, hi=2.0) -> bool:
    """크기가 급변하면 다른 개체로 본다."""
    a1 = max(1e-6, (b1[2] - b1[0]) * (b1[3] - b1[1]))
    a2 = max(1e-6, (b2[2] - b2[0]) * (b2[3] - b2[1]))
    return lo <= a2 / a1 <= hi


def center(b):
    return np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2])


# --------------------------------------------------------------------------- #
def build_tubelets(dets: dict[int, list[dict]], frames: list[int], link_iou: float):
    """1단계: 인접 프레임 매칭 → 튜블릿.

    dets: frame_idx -> [det, ...]   (det 는 dict, 'xyxy' 키 보유)
    반환: [ {frame_idx: det, ...}, ... ]
    """
    tubelets: list[dict] = []
    active: dict[int, dict] = {}          # 튜블릿 인덱스 -> 마지막 det

    for fi_prev, fi in zip([None] + frames[:-1], frames):
        cur = dets.get(fi, [])
        if not cur:
            active = {}                    # 프레임에 검출이 없으면 모든 트랙이 끊긴다
            continue
        B = np.array([d["xyxy"] for d in cur], float)

        if fi_prev is None or not active or fi - fi_prev > 1:
            # 시작 프레임이거나 프레임 번호가 건너뛴 경우 → 전부 새 튜블릿
            active = {}
            for d in cur:
                tubelets.append({fi: d})
                active[len(tubelets) - 1] = d
            continue

        keys = list(active)
        A = np.array([active[k]["xyxy"] for k in keys], float)
        pairs = greedy_match(A, B, link_iou)
        matched_b = set()
        new_active = {}
        for ia, ib in pairs:
            if not size_ok(A[ia], B[ib]):
                continue
            k = keys[ia]
            tubelets[k][fi] = cur[ib]
            new_active[k] = cur[ib]
            matched_b.add(ib)
        for ib, d in enumerate(cur):       # 매칭 안 된 박스 → 새 튜블릿
            if ib in matched_b:
                continue
            tubelets.append({fi: d})
            new_active[len(tubelets) - 1] = d
        active = new_active
    return tubelets


def link_tubelets(tubelets: list[dict], gap_iou: float, max_gap: int,
                  motion_compensate: bool = True):
    """3단계: 끊긴 튜블릿의 끝 ↔ 시작을 매칭하고 사이 구간을 보간한다.

    반환: (병합된 튜블릿 리스트, 보간으로 생성된 박스 수)
    """
    order = sorted(range(len(tubelets)), key=lambda i: min(tubelets[i]))
    merged = [dict(tubelets[i]) for i in order]
    alive = [True] * len(merged)
    n_interp = 0

    changed = True
    while changed:
        changed = False
        ends = sorted([i for i in range(len(merged)) if alive[i]], key=lambda i: max(merged[i]))
        for i in ends:
            if not alive[i]:
                continue
            e = max(merged[i])
            last = merged[i][e]
            # 시간상 뒤에 있고 공백이 max_gap 이하인 후보
            best, best_iou = None, gap_iou
            for j in range(len(merged)):
                if j == i or not alive[j]:
                    continue
                s = min(merged[j])
                gap = s - e
                if gap <= 0 or gap > max_gap:
                    continue
                first = merged[j][s]
                pred = np.array(last["xyxy"], float)
                if motion_compensate and len(merged[i]) >= 2:
                    fs = sorted(merged[i])
                    p0 = np.array(merged[i][fs[-2]]["xyxy"], float)
                    v = (pred - p0) / max(1, fs[-1] - fs[-2])
                    pred = pred + v * gap        # 등속 외삽
                ii = float(iou_mat(pred[None, :], np.array(first["xyxy"], float)[None, :])[0, 0])
                if ii >= best_iou and size_ok(last["xyxy"], first["xyxy"], 0.4, 2.5):
                    best, best_iou = j, ii
            if best is None:
                continue
            j = best
            s = min(merged[j])
            first = merged[j][s]
            b0 = np.array(last["xyxy"], float); b1 = np.array(first["xyxy"], float)
            for f in range(e + 1, s):            # ★ 미검출 구간 보간
                t = (f - e) / (s - e)
                bb = b0 * (1 - t) + b1 * t
                merged[i][f] = {
                    "xyxy": bb.tolist(),
                    "score": float(min(last["score"], first["score"])),
                    "cls_conf": float(min(last.get("cls_conf", 1.0), first.get("cls_conf", 1.0))),
                    "species": last["species"], "species_ko": last.get("species_ko", ""),
                    "category_id": last["category_id"],
                    "interp": True,
                }
                n_interp += 1
            merged[i].update(merged[j])
            alive[j] = False
            changed = True
    return [merged[i] for i in range(len(merged)) if alive[i]], n_interp


def rescore(tub: dict, mode: str, topk: int = 2) -> float:
    ss = sorted((d["score"] for d in tub.values()), reverse=True)
    if mode == "max":
        return ss[0]
    if mode == "avg":
        return float(np.mean(ss))
    return float(np.mean(ss[:topk]))          # avg_topk (기본)


def vote_species(tub: dict) -> tuple[str, str, int]:
    w = defaultdict(float)
    meta = {}
    for d in tub.values():
        if d.get("interp"):
            continue
        k = d["species"]
        w[k] += d["score"] * d.get("cls_conf", 1.0)
        meta[k] = (d.get("species_ko", ""), d["category_id"])
    if not w:
        d = next(iter(tub.values()))
        return d["species"], d.get("species_ko", ""), d["category_id"]
    best = max(w, key=w.get)
    return best, meta[best][0], meta[best][1]


# --------------------------------------------------------------------------- #
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--coco", required=True)
    ap.add_argument("--csv", required=True)
    ap.add_argument("--out-coco", required=True)
    ap.add_argument("--out-csv", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--link-iou", type=float, default=0.30, help="1단계 인접 프레임 연결 IoU")
    ap.add_argument("--gap-iou", type=float, default=0.20, help="3단계 튜블릿 연결 IoU(느슨하게)")
    ap.add_argument("--max-gap", type=int, default=3, help="보간 허용 공백 프레임 수")
    ap.add_argument("--min-len", type=int, default=2, help="이 길이 미만 튜블릿은 제거(단발 오탐)")
    ap.add_argument("--rescore", default="avg_topk", choices=["max", "avg", "avg_topk", "none"])
    ap.add_argument("--no-motion-compensate", action="store_true")
    args = ap.parse_args()

    coco = json.loads(Path(args.coco).read_text(encoding="utf-8"))
    imgs = coco["images"]
    by_id = {i["id"]: i for i in imgs}
    key2img = {(i["video"], i["frame_idx"]): i for i in imgs}
    cat_ko = {c["id"]: c["supercategory"] for c in coco["categories"]}
    cat_en = {c["id"]: c["name"] for c in coco["categories"]}

    # 원본 CSV: 영상 단위 판정 등 부가 컬럼을 그대로 물려받기 위해 보관
    csv_rows = list(csv.DictReader(Path(args.csv).open(encoding="utf-8-sig")))
    fields = list(csv_rows[0].keys())
    vid_meta = {}
    for r in csv_rows:
        vid_meta.setdefault(r["파일명"], r)

    # 영상별 검출 수집
    dets = defaultdict(lambda: defaultdict(list))
    for a in coco["annotations"]:
        im = by_id[a["image_id"]]
        x, y, w, h = a["bbox"]
        dets[im["video"]][im["frame_idx"]].append({
            "xyxy": [x, y, x + w, y + h], "score": float(a["score"]),
            "cls_conf": float(a.get("cls_conf", 1.0)),
            "species": cat_en[a["category_id"]], "species_ko": cat_ko[a["category_id"]],
            "category_id": a["category_id"], "interp": False,
        })

    frames_of = defaultdict(list)
    for i in imgs:
        frames_of[i["video"]].append(i["frame_idx"])
    for v in frames_of:
        frames_of[v] = sorted(set(frames_of[v]))

    stat = Counter()
    out_ann, out_rows = [], []
    aid = 1
    per_video = []

    for vid in sorted(frames_of):
        frames = frames_of[vid]
        d = dets.get(vid, {})
        n_in = sum(len(v) for v in d.values())
        tubs = build_tubelets(d, frames, args.link_iou)
        tubs, n_interp = link_tubelets(tubs, args.gap_iou, args.max_gap,
                                       not args.no_motion_compensate)
        kept = [t for t in tubs if len(t) >= args.min_len]
        n_drop = sum(len(t) for t in tubs if len(t) < args.min_len)

        n_out = 0
        for ti, t in enumerate(kept, 1):
            sp_en, sp_ko, cid = vote_species(t)
            ts = rescore(t, args.rescore) if args.rescore != "none" else None
            for f in sorted(t):
                b = t[f]
                sc = round(float(ts if ts is not None else b["score"]), 4)
                im = key2img.get((vid, f))
                if im is None:
                    continue
                x0, y0, x1, y1 = b["xyxy"]
                bw, bh = x1 - x0, y1 - y0
                out_ann.append({
                    "id": aid, "image_id": im["id"], "category_id": cid,
                    "bbox": [round(x0, 1), round(y0, 1), round(bw, 1), round(bh, 1)],
                    "area": round(bw * bh, 1), "iscrowd": 0, "segmentation": [],
                    "score": sc, "orig_score": round(float(b["score"]), 4),
                    "cls_conf": round(float(b.get("cls_conf", 1.0)), 4),
                    "is_anomaly": False,
                    "tubelet_id": f"{vid}#{ti}", "tubelet_len": len(t),
                    "source": "interp" if b.get("interp") else "det",
                })
                base = vid_meta.get(vid, {})
                out_rows.append({
                    "파일명": vid, "원본카테고리": im.get("gt_category_folder", ""),
                    "프레임": f, "이미지경로": im["file_name"],
                    "영상폭": im["width"], "영상높이": im["height"],
                    "x": int(round(x0)), "y": int(round(y0)),
                    "w": int(round(bw)), "h": int(round(bh)),
                    "면적": int(round(bw * bh)),
                    "종(영문)": sp_en, "종": sp_ko,
                    "분류확률": round(float(b.get("cls_conf", 1.0)), 4),
                    "박스신뢰도": sc,
                    "이상종": base.get("이상종", ""),
                    "영상판정종": base.get("영상판정종", ""),
                    "영상신뢰도": base.get("영상신뢰도", ""),
                    "튜블릿ID": f"{vid}#{ti}", "튜블릿길이": len(t),
                    "출처": "보간" if b.get("interp") else "검출",
                    "원본신뢰도": round(float(b["score"]), 4),
                })
                aid += 1
                n_out += 1
        stat["in"] += n_in; stat["out"] += n_out
        stat["interp"] += n_interp; stat["dropped"] += n_drop
        stat["tubelets"] += len(kept)
        per_video.append(dict(video=vid, n_in=n_in, n_out=n_out, n_interp=n_interp,
                              n_dropped=n_drop, n_tubelets=len(kept),
                              category=by_id[key2img[(vid, frames[0])]["id"]]["gt_category_folder"]))

    out = {"info": {**coco.get("info", {}), "postprocess": "Seq-Bbox Matching",
                    "params": {"link_iou": args.link_iou, "gap_iou": args.gap_iou,
                               "max_gap": args.max_gap, "min_len": args.min_len,
                               "rescore": args.rescore,
                               "motion_compensate": not args.no_motion_compensate}},
           "licenses": coco.get("licenses", []), "images": imgs,
           "annotations": out_ann, "categories": coco["categories"]}
    Path(args.out_coco).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")

    newf = fields + ["튜블릿ID", "튜블릿길이", "출처", "원본신뢰도"]
    with open(args.out_csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=newf, extrasaction="ignore")
        w.writeheader(); w.writerows(out_rows)

    # 리포트
    vid_in = {v for v, dd in dets.items() if sum(len(x) for x in dd.values())}
    vid_out = {r["파일명"] for r in out_rows}
    lines = [
        "# Seq-Bbox Matching 적용 결과", "",
        f"파라미터: link_iou={args.link_iou} / gap_iou={args.gap_iou} / "
        f"max_gap={args.max_gap} / min_len={args.min_len} / rescore={args.rescore}", "",
        f"| 항목 | 값 |", "|---|---|",
        f"| 입력 박스 | {stat['in']:,} |",
        f"| 출력 박스 | {stat['out']:,} ({stat['out']-stat['in']:+,}) |",
        f"| ★ 보간 생성 박스 | {stat['interp']:,} |",
        f"| min_len 미달 제거 박스 | {stat['dropped']:,} |",
        f"| 튜블릿 수 | {stat['tubelets']:,} |",
        f"| 검출된 영상 | {len(vid_in):,} → {len(vid_out):,} ({len(vid_out)-len(vid_in):+,}) |",
        "",
    ]
    bycat = defaultdict(lambda: Counter())
    for r in per_video:
        c = bycat[r["category"]]
        c["videos"] += 1; c["in"] += r["n_in"]; c["out"] += r["n_out"]
        c["interp"] += r["n_interp"]; c["dropped"] += r["n_dropped"]
        c["vid_in"] += int(r["n_in"] > 0); c["vid_out"] += int(r["n_out"] > 0)
    lines += ["## 원본 카테고리별", "",
              "| 카테고리 | 영상 | 입력박스 | 출력박스 | 보간 | 제거 | 검출영상 전→후 |",
              "|---|---|---|---|---|---|---|"]
    for k in sorted(bycat, key=lambda x: -bycat[x]["in"]):
        c = bycat[k]
        lines.append(f"| {k} | {c['videos']:,} | {c['in']:,} | {c['out']:,} | "
                     f"{c['interp']:,} | {c['dropped']:,} | {c['vid_in']:,} → {c['vid_out']:,} |")
    Path(args.report).write_text("\n".join(lines), encoding="utf-8")

    print("\n".join(lines))
    with open(Path(args.report).with_suffix(".per_video.csv"), "w", newline="",
              encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(per_video[0]))
        w.writeheader(); w.writerows(per_video)


if __name__ == "__main__":
    main()
