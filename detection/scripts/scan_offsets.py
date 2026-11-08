"""모든 소스의 프레임 offset 을 **실측으로** 확정한다.

왜 필요한가
  골드셋 소스마다 파일명 규칙과 인덱스 시작점이 다르다. offset 을 파일명 규칙에서
  "유추"해 왔는데, 2026-08-08 육안 확인에서 `boxes_csv` 의 GT 가 **1초 뒤 프레임에
  붙어 있는 것**이 발견됐다. GT 박스가 1초 전 위치를 가리켜 recall 이 실제보다
  크게 낮게 측정됐다(테스트 GT 의 85% 가 이 소스다).

어떻게 판정하나
  사전학습 MDv6 를 오라클로 쓴다. 후보 Δ 마다 GT 박스를 (k+Δ) 프레임에 얹고
  모델 검출과의 IoU 를 잰다. **정렬이 맞는 Δ 에서 IoU 가 뚜렷하게 최대**가 된다.
  모델이 완벽할 필요는 없다 — Δ 사이의 상대 비교만 하기 때문이다.

사용:
    python scripts/scan_offsets.py --config <cfg>
    python scripts/scan_offsets.py --config <cfg> --sources boxes_csv mammal_batch
    python scripts/scan_offsets.py --config <cfg> --write     # config 를 실제로 수정

⚠️ 이 스크립트는 GPU 를 쓴다(사전학습 모델 추론). 소스당 200프레임 × 5Δ ≈ 2~3분.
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


def iou_mat(a, b):
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    x0 = np.maximum(a[:, None, 0], b[None, :, 0]); y0 = np.maximum(a[:, None, 1], b[None, :, 1])
    x1 = np.minimum(a[:, None, 2], b[None, :, 2]); y1 = np.minimum(a[:, None, 3], b[None, :, 3])
    it = np.clip(x1 - x0, 0, None) * np.clip(y1 - y0, 0, None)
    aa = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1]); bb = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return it / (aa[:, None] + bb[None, :] - it + 1e-9)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--sources", nargs="*", default=None, help="비우면 활성 소스 전부")
    ap.add_argument("--candidates", type=int, nargs="*", default=[-2, -1, 0, 1, 2])
    ap.add_argument("--frames", type=int, default=200, help="소스당 표본 프레임 수")
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--margin", type=float, default=0.03,
                    help="1등과 2등 IoU 차이가 이보다 작으면 '판정 불가'로 표시")
    ap.add_argument("--write", action="store_true", help="권장값을 config 에 실제로 기록")
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    P, D, E = cfg["paths"], cfg["data"], cfg["eval"]
    droot = P["data_root"]
    off = dict(D["frame_index"]["offset"])
    srcs = args.sources or sorted(k for k, v in D["sources"].items() if v)

    coco = json.loads(resolve(droot, P["coco_json"]).read_text(encoding="utf-8"))
    ann = defaultdict(list)
    for a in coco["annotations"]:
        x, y, w, h = a["bbox"]
        ann[a["image_id"]].append([x, y, x + w, y + h])

    frames_root = resolve(droot, P["frames_dir"])
    grid: dict[tuple[str, int], Path] = {}
    for p in frames_root.rglob("*.jpg"):
        c, _, kk = p.stem.rpartition("_")
        if c and kk.isdigit():
            grid[(c, int(kk))] = p
    if not grid:
        raise SystemExit(f"{frames_root} 에 프레임이 없습니다.")

    from camtrap.models.weights import resolve_weights
    from ultralytics import RTDETR, YOLO
    Cls = RTDETR if cfg["model"]["family"].lower() == "rtdetr" else YOLO
    det = Cls(str(resolve_weights(E["pretrained_for_union"],
                                  resolve(droot, P["weights_cache"]))))
    imgsz = cfg["train"]["imgsz"]
    rng = random.Random(cfg["run"]["seed"])

    report, recommend = {}, {}
    for src in srcs:
        pool = [im for im in coco["images"]
                if im["source"] == src and len(ann.get(im["id"], [])) >= 1]
        rng.shuffle(pool)
        pool = pool[: args.frames]
        if not pool:
            print(f"[{src}] GT 박스가 있는 이미지가 없습니다. 건너뜁니다.")
            continue

        scores = {}
        for delta in args.candidates:
            ious, n = [], 0
            for im in pool:
                k = parse_gt_frame(im["file_name"], src, off)
                if k is None:
                    continue
                p = grid.get((im["clip"], k + delta))
                if p is None:
                    continue
                img = cv2.imread(str(p))
                if img is None:
                    continue
                r = det.predict(str(p), imgsz=imgsz, conf=args.conf,
                                max_det=cfg["val"]["max_det"], verbose=False)[0]
                pred = r.boxes.xyxy.cpu().numpy() if len(r.boxes) else np.zeros((0, 4))
                gt = np.array(ann[im["id"]], float)
                sx, sy = img.shape[1] / im.get("width", 1920), img.shape[0] / im.get("height", 1080)
                gt = gt * np.array([sx, sy, sx, sy])
                M = iou_mat(gt, pred)
                ious.append(float(M.max(axis=1).mean()) if M.size else 0.0)
                n += 1
            scores[delta] = (float(np.mean(ious)) if ious else 0.0, n)

        order = sorted(scores.items(), key=lambda x: -x[1][0])
        best, (b_iou, b_n) = order[0]
        second_iou = order[1][1][0] if len(order) > 1 else 0.0
        margin = b_iou - second_iou
        cur = off.get(src, 0)
        rec = cur + best
        verdict = "확정" if margin >= args.margin else "⚠️ 판정 불가(차이 작음)"
        report[src] = {"scores": {str(k): v for k, v in scores.items()},
                       "current_offset": cur, "best_delta": best,
                       "recommended_offset": rec, "margin": round(margin, 4),
                       "verdict": verdict}
        if margin >= args.margin:
            recommend[src] = rec

        print(f"\n=== {src} ===  (현재 offset {cur})")
        print(f"{'Δ':>4}{'평균 최대IoU':>14}{'표본':>7}")
        for d, (v, n) in sorted(scores.items()):
            mark = "  ← 최적" if d == best else ""
            print(f"{d:>+4}{v:>14.4f}{n:>7}{mark}")
        print(f"  1·2등 차이 {margin:.4f} → {verdict}")
        if best != 0 and margin >= args.margin:
            print(f"  ★ offset 을 {cur} → {rec} 로 바꿔야 합니다 "
                  f"(GT 가 {abs(best)}프레임 {'뒤' if best < 0 else '앞'}으로 밀려 있음)")

    out = resolve(P["output_root"], "checks") / "offset_scan.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n리포트 → {out}")

    print("\n=== 권장 offset ===")
    for s in srcs:
        r = report.get(s)
        if not r:
            continue
        flag = "" if r["recommended_offset"] == r["current_offset"] else "   ★ 변경 필요"
        print(f"  {s:16} {r['current_offset']} → {r['recommended_offset']}{flag}")

    if args.write and recommend:
        cp = Path(cfg["_config_path"])
        txt = cp.read_text(encoding="utf-8")
        for s, v in recommend.items():
            import re
            txt = re.sub(rf"(^\s+{re.escape(s)}:\s+)-?\d+", rf"\g<1>{v}", txt,
                         count=1, flags=re.M)
        cp.write_text(txt, encoding="utf-8")
        print(f"\n★ config 수정 완료: {cp}")
        print("   ⚠️ prepare 를 다시 실행해야 반영됩니다.")
    elif recommend:
        print("\n(--write 를 주면 config 를 실제로 수정합니다)")


if __name__ == "__main__":
    main()
