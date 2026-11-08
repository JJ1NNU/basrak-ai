"""★ 학습 전 필수 점검: GT 박스가 신규 추출 프레임에 제대로 얹히는가?

왜 필요한가
  골드셋 COCO의 파일명 규칙은 소스마다 다르고, bird(Roboflow) 소스는 재현 불가능한
  해시가 붙어 있어 파일명 직접 매칭이 불가능하다. 그래서 (clip, 1fps 격자 인덱스)로
  매칭하는데, 인덱스 시작점(0-based / 1-based)은 **파일명 규칙에서 유추한 값**이다.
  1초만 밀려도 박스가 엉뚱한 프레임에 붙고, 학습은 아무 에러 없이 조용히 망가진다.

두 가지 검증을 한다.
  A) 컨택트시트  — GT 박스를 그린 프레임 격자 이미지를 만든다. **눈으로 본다.**
  B) offset 자동 판정 — 사전학습 MDv6로 후보 offset(-1/0/+1)마다 검출하고
                        GT와의 IoU를 비교한다. 정렬이 맞는 offset의 IoU가 뚜렷이 높다.

사용:
    python scripts/verify_alignment.py --config configs/exp/mdv6_rtdetr_c_gold_v1.yaml
    python scripts/verify_alignment.py --config <cfg> --no-detector      # A만
    python scripts/verify_alignment.py --config <cfg> --samples 24 --candidates -1 0 1
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cv2
import numpy as np

from camtrap.utils.common import load_config, parse_gt_frame, resolve


def iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """a,b: (N,4),(M,4) xyxy → (N,M)"""
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    x0 = np.maximum(a[:, None, 0], b[None, :, 0])
    y0 = np.maximum(a[:, None, 1], b[None, :, 1])
    x1 = np.minimum(a[:, None, 2], b[None, :, 2])
    y1 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.clip(x1 - x0, 0, None) * np.clip(y1 - y0, 0, None)
    aa = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1])
    bb = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / (aa[:, None] + bb[None, :] - inter + 1e-9)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--samples", type=int, default=16, help="컨택트시트 프레임 수")
    ap.add_argument("--score-frames", type=int, default=120, help="offset 판정 표본 수")
    ap.add_argument("--candidates", type=int, nargs="*", default=[-1, 0, 1])
    ap.add_argument("--no-detector", action="store_true")
    ap.add_argument("--source", default=None, help="특정 소스만 (예: bird)")
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    P, D = cfg["paths"], cfg["data"]
    droot = P["data_root"]
    coco = json.loads(resolve(droot, P["coco_json"]).read_text(encoding="utf-8"))
    keep = {k for k, v in D["sources"].items() if v}
    if args.source:
        keep &= {args.source}

    # 프레임 격자 인덱스
    frames_root = resolve(droot, P["frames_dir"])
    grid: dict[tuple[str, int], Path] = {}
    for p in frames_root.rglob("*.jpg"):
        clip, _, kk = p.stem.rpartition("_")
        if clip and kk.isdigit():
            grid[(clip, int(kk))] = p
    if not grid:
        raise SystemExit(f"{frames_root} 에 프레임이 없습니다. extract_frames 먼저 실행하세요.")

    imgs = {im["id"]: im for im in coco["images"] if im["source"] in keep}
    boxes = defaultdict(list)
    for a in coco["annotations"]:
        if a["image_id"] in imgs:
            x, y, w, h = a["bbox"]
            boxes[a["image_id"]].append([x, y, x + w, y + h])

    base_off = D["frame_index"]["offset"]
    out_dir = resolve(P["output_root"], "checks")
    out_dir.mkdir(parents=True, exist_ok=True)

    # --- A. 컨택트시트 --------------------------------------------------------
    rng = random.Random(cfg["run"]["seed"])
    cands = [im for im in imgs.values() if len(boxes[im["id"]]) >= 2]
    rng.shuffle(cands)

    tiles, used = [], []
    for im in cands:
        k = parse_gt_frame(im["file_name"], im["source"], base_off)
        if k is None:
            continue
        p = grid.get((im["clip"], k))
        if p is None:
            continue
        img = cv2.imread(str(p))
        if img is None:
            continue
        sx, sy = img.shape[1] / im["width"], img.shape[0] / im["height"]
        for (x0, y0, x1, y1) in boxes[im["id"]]:
            cv2.rectangle(img, (int(x0 * sx), int(y0 * sy)), (int(x1 * sx), int(y1 * sy)),
                          (0, 255, 0), 3)
        cv2.putText(img, f"{im['source']} {im['clip']} k={k} n={len(boxes[im['id']])}",
                    (12, 44), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 255, 255), 3)
        tiles.append(cv2.resize(img, (640, 360)))
        used.append({"clip": im["clip"], "k": k, "source": im["source"],
                     "file_name": im["file_name"], "frame": str(p)})
        if len(tiles) >= args.samples:
            break

    if tiles:
        cols = 4
        rows = (len(tiles) + cols - 1) // cols
        sheet = np.zeros((rows * 360, cols * 640, 3), np.uint8)
        for i, t in enumerate(tiles):
            r, c = divmod(i, cols)
            sheet[r * 360:(r + 1) * 360, c * 640:(c + 1) * 640] = t
        sheet_path = out_dir / "alignment_contact_sheet.jpg"
        cv2.imwrite(str(sheet_path), sheet, [cv2.IMWRITE_JPEG_QUALITY, 88])
        (out_dir / "alignment_samples.json").write_text(
            json.dumps(used, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[A] 컨택트시트: {sheet_path}")
        print("    ★ 초록 박스가 동물 위에 정확히 얹혀 있는지 눈으로 확인하세요.")
        print("      박스가 동물 옆/앞뒤로 밀려 있으면 offset이 틀린 것입니다.")
    else:
        print("[A] 시각화할 프레임을 찾지 못했습니다. offset 또는 추출 모드를 확인하세요.")

    if args.no_detector:
        return

    # --- B. offset 자동 판정 ---------------------------------------------------
    print(f"\n[B] 사전학습 MDv6로 offset 후보 {args.candidates} 채점 중...")
    try:
        from camtrap.models.weights import resolve_weights
        from ultralytics import RTDETR
        w = resolve_weights(cfg["eval"]["pretrained_for_union"],
                            resolve(droot, P["weights_cache"]))
        det = RTDETR(str(w))
    except Exception as e:
        print(f"    검출기 로드 실패 → 자동 판정 생략: {e}")
        return

    pool = [im for im in imgs.values() if len(boxes[im["id"]]) >= 1]
    rng.shuffle(pool)
    pool = pool[: args.score_frames]

    results = {}
    for delta in args.candidates:
        ious, n_used = [], 0
        for im in pool:
            k0 = parse_gt_frame(im["file_name"], im["source"], base_off)
            if k0 is None:
                continue
            p = grid.get((im["clip"], k0 + delta))
            if p is None:
                continue
            r = det.predict(str(p), imgsz=cfg["train"]["imgsz"], conf=0.2,
                            max_det=300, verbose=False)[0]
            pred = r.boxes.xyxy.cpu().numpy() if len(r.boxes) else np.zeros((0, 4))
            gt = np.array(boxes[im["id"]], dtype=float)
            img = cv2.imread(str(p))
            if img is None:
                continue
            sx, sy = img.shape[1] / im["width"], img.shape[0] / im["height"]
            gt = gt * np.array([sx, sy, sx, sy])
            M = iou_matrix(gt, pred)
            ious.append(float(M.max(axis=1).mean()) if M.size else 0.0)
            n_used += 1
        results[delta] = (float(np.mean(ious)) if ious else 0.0, n_used)

    print("\n    offset Δ | 평균 최대IoU | 표본")
    for d, (m, n) in sorted(results.items()):
        mark = ""
        print(f"       {d:+d}    |    {m:.3f}     | {n}{mark}")
    best = max(results, key=lambda d: results[d][0])
    print(f"\n    → 최적 Δ = {best:+d}")
    if best == 0:
        print("    ✅ 현재 config의 offset이 맞습니다. 그대로 진행하세요.")
    else:
        print(f"    ⚠️ config의 data.frame_index.offset 을 소스별로 {best:+d} 만큼 조정해야 합니다.")
        print("       단, IoU 차이가 작으면(< 0.05) 판정이 약합니다. 컨택트시트를 우선하세요.")

    (out_dir / "alignment_offset_scores.json").write_text(
        json.dumps({str(k): v for k, v in results.items()}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
