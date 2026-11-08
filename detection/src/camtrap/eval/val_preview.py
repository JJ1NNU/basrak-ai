"""학습 직후 **val 셋 추론 결과**를 이미지로 저장하고 HTML 로 본다.

왜 필요한가
  ultralytics 가 저장하는 `val_batch*_pred.jpg` 는 마지막 배치 몇 장뿐이고 라벨이 잘려 보인다.
  학습이 끝난 시점에 **best.pt 로 val 전체를 다시 추론**해서, GT(초록)와 예측(빨강)을 겹쳐
  한눈에 훑을 수 있게 만든다. 숫자만 보고 놓치는 문제(박스 축소, 배경 오탐, 중복 박스)를
  여기서 잡는다.

정렬 기준
  기본은 **틀린 것부터** 보여준다(미탐 + 오탐이 많은 순). 잘 된 것만 봐서는 얻을 게 없다.

사용:
    python -m camtrap.eval.val_preview --config <cfg> --weights <best.pt>
    python -m camtrap.eval.val_preview --config <cfg> --weights <best.pt> --split test --n 60
"""
from __future__ import annotations

import argparse
import base64
import json
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from camtrap.utils.common import load_config, resolve, set_seed


def iou_mat(a, b):
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    x0 = np.maximum(a[:, None, 0], b[None, :, 0]); y0 = np.maximum(a[:, None, 1], b[None, :, 1])
    x1 = np.minimum(a[:, None, 2], b[None, :, 2]); y1 = np.minimum(a[:, None, 3], b[None, :, 3])
    it = np.clip(x1 - x0, 0, None) * np.clip(y1 - y0, 0, None)
    aa = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1]); bb = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return it / (aa[:, None] + bb[None, :] - it + 1e-9)


def b64(img, w=720, q=78):
    h = int(img.shape[0] * w / img.shape[1])
    ok, buf = cv2.imencode(".jpg", cv2.resize(img, (w, h)), [cv2.IMWRITE_JPEG_QUALITY, q])
    return base64.b64encode(buf).decode() if ok else ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--weights", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--split", default="val", choices=["val", "test", "train"])
    ap.add_argument("--n", type=int, default=48, help="HTML 에 실을 이미지 수")
    ap.add_argument("--conf", type=float, default=None, help="표시 임계값(기본 infer.conf)")
    ap.add_argument("--iou", type=float, default=None, help="TP 판정 IoU(기본 eval.iou_thr)")
    ap.add_argument("--order", default="worst",
                    choices=["worst", "random", "best"],
                    help="worst=틀린 것부터(기본) / random=무작위 / best=잘 맞은 것부터")
    ap.add_argument("--save-jpg", action="store_true",
                    help="HTML 뿐 아니라 개별 JPG 도 저장한다")
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    R, P, E = cfg["run"], cfg["paths"], cfg["eval"]
    set_seed(R["seed"], R["deterministic"])
    thr = args.conf if args.conf is not None else float(cfg["infer"]["conf"])
    iou_thr = args.iou if args.iou is not None else float(E.get("iou_thr", 0.5))

    ds = Path(P["scratch"]) / "dataset" / f"{R['name']}_{R['fold']}"
    img_dir, lab_dir = ds / "images" / args.split, ds / "labels" / args.split
    imgs = sorted(p for p in img_dir.iterdir()
                  if p.suffix.lower() in {".jpg", ".jpeg", ".png"} and "__aug" not in p.name)
    if not imgs:
        raise SystemExit(f"{img_dir} 가 비어 있습니다.")

    from ultralytics import RTDETR, YOLO
    Cls = RTDETR if cfg["model"]["family"].lower() == "rtdetr" else YOLO
    model = Cls(args.weights)
    imgsz, max_det = cfg["train"]["imgsz"], cfg["val"]["max_det"]

    print(f"[val_preview] {args.split} {len(imgs)}장 추론 (conf {thr}, IoU {iou_thr})...")
    recs = []
    B = 8
    for i in range(0, len(imgs), B):
        chunk = imgs[i:i + B]
        res = model.predict([str(p) for p in chunk], imgsz=imgsz, conf=thr,
                            max_det=max_det, verbose=False)
        for p, r in zip(chunk, res):
            im = cv2.imread(str(p))
            if im is None:
                continue
            Hh, Ww = im.shape[:2]
            lp = lab_dir / (p.stem + ".txt")
            rows = [ln.split() for ln in lp.read_text(encoding="utf-8").split("\n")
                    if ln.strip()] if lp.exists() else []
            if rows:
                a = np.array([[float(x) for x in q[1:]] for q in rows])
                gt = np.stack([(a[:, 0] - a[:, 2] / 2) * Ww, (a[:, 1] - a[:, 3] / 2) * Hh,
                               (a[:, 0] + a[:, 2] / 2) * Ww, (a[:, 1] + a[:, 3] / 2) * Hh], 1)
            else:
                gt = np.zeros((0, 4))
            pb = r.boxes.xyxy.cpu().numpy() if len(r.boxes) else np.zeros((0, 4))
            pc = r.boxes.conf.cpu().numpy() if len(r.boxes) else np.zeros((0,))

            M = iou_mat(pb, gt)
            used = np.zeros(len(gt), bool)
            tp = 0
            for a_ in np.argsort(-pc):
                j, best = -1, iou_thr
                for jj in range(len(gt)):
                    if not used[jj] and M[a_, jj] >= best:
                        j, best = jj, M[a_, jj]
                if j >= 0:
                    used[j] = True; tp += 1
            fn, fp = int((~used).sum()), int(len(pb) - tp)
            recs.append(dict(path=p, gt=gt, pb=pb, pc=pc, tp=tp, fn=fn, fp=fp,
                             n_gt=len(gt), n_pred=len(pb), err=fn * 2 + fp))
        if i % (B * 20) == 0:
            print(f"    {min(i + B, len(imgs))}/{len(imgs)}", end="\r")
    print(" " * 40, end="\r")

    if args.order == "worst":
        recs.sort(key=lambda r: (-r["err"], -r["n_gt"]))
    elif args.order == "best":
        recs.sort(key=lambda r: (r["err"], -r["n_gt"]))
    else:
        import random as _rd
        _rd.Random(R["seed"]).shuffle(recs)
    pick = recs[: args.n]

    out_dir = resolve(P["output_root"], f"eval/{R['name']}/{R['fold']}/val_preview_{args.split}")
    out_dir.mkdir(parents=True, exist_ok=True)

    tot = Counter()
    for r in recs:
        tot["gt"] += r["n_gt"]; tot["tp"] += r["tp"]; tot["fp"] += r["fp"]; tot["fn"] += r["fn"]
    rec_ = tot["tp"] / tot["gt"] if tot["gt"] else float("nan")
    pre_ = tot["tp"] / (tot["tp"] + tot["fp"]) if tot["tp"] + tot["fp"] else float("nan")

    cards = []
    for r in pick:
        im = cv2.imread(str(r["path"]))
        for b in r["gt"]:
            cv2.rectangle(im, (int(b[0]), int(b[1])), (int(b[2]), int(b[3])), (0, 220, 0), 3)
        for b, c in zip(r["pb"], r["pc"]):
            cv2.rectangle(im, (int(b[0]), int(b[1])), (int(b[2]), int(b[3])), (0, 0, 255), 2)
            cv2.putText(im, f"{c:.2f}", (int(b[0]), max(16, int(b[1]) - 5)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
        if args.save_jpg:
            cv2.imwrite(str(out_dir / f"{r['path'].stem}.jpg"), im,
                        [cv2.IMWRITE_JPEG_QUALITY, 88])
        cards.append((r, b64(im)))

    H = ["""<!doctype html><meta charset="utf-8"><title>val 추론 결과</title><style>
body{font-family:system-ui,-apple-system,'Malgun Gothic',sans-serif;margin:22px;background:#fafafa}
h1{margin:0 0 4px}.sub{color:#666;margin-bottom:12px}
.legend{background:#fff;border:1px solid #ddd;border-radius:6px;padding:9px 13px;display:inline-block}
.g{display:inline-block;width:12px;height:12px;background:#00dc00;margin-right:5px}
.r{display:inline-block;width:12px;height:12px;background:#ff0000;margin:0 5px 0 14px}
table.s{border-collapse:collapse;margin:12px 0}
table.s td,table.s th{border:1px solid #ddd;padding:6px 13px;font-size:14px}
table.s th{background:#eee}
.card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:11px;margin:12px 0}
.hd{font-size:14px;color:#444;margin-bottom:7px}
.bad{color:#c00;font-weight:700}.ok{color:#2a7}
img{border:1px solid #ccc;border-radius:5px}
</style><h1>val 추론 결과</h1>"""]
    H.append(f'<div class="sub">{args.split} · 표시 conf ≥ {thr} · TP 판정 IoU ≥ {iou_thr} · '
             f'정렬 {args.order} · {len(pick)}/{len(recs)}장 표시</div>')
    H.append('<div class="legend"><span class="g"></span>GT (정답)'
             '<span class="r"></span>모델 예측</div>')
    H.append(f'<table class="s"><tr><th>GT 박스</th><th>TP</th><th>FN(미탐)</th><th>FP(오탐)</th>'
             f'<th>recall</th><th>precision</th></tr><tr>'
             f'<td>{tot["gt"]:,}</td><td>{tot["tp"]:,}</td><td>{tot["fn"]:,}</td>'
             f'<td>{tot["fp"]:,}</td><td>{rec_:.4f}</td><td>{pre_:.4f}</td></tr></table>')
    for r, d in cards:
        cls = "bad" if r["err"] else "ok"
        H.append(f'<div class="card"><div class="hd"><b>{r["path"].stem}</b> · '
                 f'GT {r["n_gt"]} · 예측 {r["n_pred"]} · '
                 f'<span class="{cls}">TP {r["tp"]} / 미탐 {r["fn"]} / 오탐 {r["fp"]}</span>'
                 f'</div><img src="data:image/jpeg;base64,{d}" width="720"></div>')
    fp_html = out_dir.parent / f"val_preview_{args.split}.html"
    fp_html.write_text("\n".join(H), encoding="utf-8")

    print(f"\n{args.split} 전체: GT {tot['gt']:,} / TP {tot['tp']:,} / 미탐 {tot['fn']:,} "
          f"/ 오탐 {tot['fp']:,}  → recall {rec_:.4f}  precision {pre_:.4f}")
    print(f"★ {fp_html}  ({fp_html.stat().st_size/1e6:.1f} MB)")
    if args.save_jpg:
        print(f"   개별 JPG → {out_dir}")


if __name__ == "__main__":
    main()
