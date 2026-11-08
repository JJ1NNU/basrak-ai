"""GT 박스 하나하나에 대해 파인튜닝 전/후를 대응 비교한다.

무엇을 답하나
  "조류는 좋아지고 큰 객체만 나빠졌다"는 가설을 **박스 단위로** 검증한다.
  집계 지표(recall 0.780 vs 0.855)는 어느 박스가 좋아지고 어느 박스가 나빠졌는지
  말해주지 않는다. 이 스크립트는 같은 GT 박스에 대한 두 모델의 matched_conf 를 짝지어
  개선/회귀를 직접 센다.

  개선(gain)  : 사전학습 미탐 → 파인튜닝 탐지
  회귀(regress): 사전학습 탐지 → 파인튜닝 미탐   ← catastrophic forgetting 의 흔적
  둘 다 탐지  : conf 변화량으로 정도를 본다

★ GPU가 필요 없다. evaluate 가 남긴 `_pred_cache/` 를 그대로 읽는다.

사용:
    python -m camtrap.eval.box_delta --config <cfg> --weights <best.pt> --set run.fold=fold_A

산출물 (OUTPUT_ROOT/eval/<exp>/<fold>/)
    box_delta.csv          GT 박스별 두 모델 matched_conf
    box_delta_summary.md   크기·주야·밀도별 개선/회귀 집계
    box_delta.html         ★ 회귀가 심한 사례를 눈으로 (초록 GT / 주황 사전학습 / 빨강 파인튜닝)
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

from camtrap.eval.evaluate import (_clip_of, _k_of, cache_tag, load_cache,
                                   match_boxes, size_bin)
from camtrap.models.weights import resolve_weights
from camtrap.utils.common import load_config, resolve


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--weights", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--split", default="test")
    ap.add_argument("--max-cases", type=int, default=16)
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    R, P, E = cfg["run"], cfg["paths"], cfg["eval"]
    fold, op = R["fold"], float(cfg["infer"]["conf"])
    iou_thr = float(E.get("iou_thr", 0.5))
    edges = list(E.get("size_bins", [32, 64, 96, 192]))
    imgsz = cfg["train"]["imgsz"]

    out_dir = resolve(P["output_root"], f"eval/{R['name']}/{fold}")
    cdir = out_dir / "_pred_cache"
    pre_path = str(resolve_weights(E["pretrained_for_union"],
                                   resolve(P["data_root"], P["weights_cache"])))
    ft_fp = cdir / f"ft_{cache_tag(args.weights, imgsz)}.npz"
    pre_fp = cdir / f"pre_{cache_tag(pre_path, imgsz)}.npz"
    for fp in (ft_fp, pre_fp):
        if not fp.exists():
            raise SystemExit(f"캐시 없음: {fp}\n  → 먼저 evaluate 를 한 번 실행하세요.")
    PF, PP = load_cache(ft_fp), load_cache(pre_fp)
    print(f"[delta] 캐시 로드: 파인튜닝 {len(PF)}장 / 사전학습 {len(PP)}장")

    ds = Path(P["scratch"]) / "dataset" / f"{R['name']}_{fold}"
    img_dir, lab_dir = ds / "images" / args.split, ds / "labels" / args.split
    imgs = sorted(p for p in img_dir.iterdir()
                  if p.suffix.lower() in {".jpg", ".jpeg", ".png"} and "__aug" not in p.name)
    coco = json.loads(resolve(P["data_root"], P["coco_json"]).read_text(encoding="utf-8"))
    meta = {}
    for im in coco["images"]:
        meta.setdefault(im["clip"], im)

    rows, by_img = [], {}
    for p in imgs:
        lp = lab_dir / (p.stem + ".txt")
        r_ = [ln.split() for ln in lp.read_text(encoding="utf-8").split("\n")
              if ln.strip()] if lp.exists() else []
        m = meta.get(_clip_of(p.stem), {})
        W, H = m.get("width", 1920), m.get("height", 1080)
        if not r_:
            continue
        a = np.array([[float(x) for x in q[1:]] for q in r_])
        g = np.stack([(a[:, 0] - a[:, 2] / 2) * W, (a[:, 1] - a[:, 3] / 2) * H,
                      (a[:, 0] + a[:, 2] / 2) * W, (a[:, 1] + a[:, 3] / 2) * H], 1)
        _, cf_ft, _ = match_boxes(PF.get(p.stem, (np.zeros((0, 4)), np.zeros((0,)))), g, iou_thr)
        _, cf_pre, _ = match_boxes(PP.get(p.stem, (np.zeros((0, 4)), np.zeros((0,)))), g, iou_thr)
        by_img[p.stem] = (p, g, cf_ft, cf_pre)
        for j in range(len(g)):
            x0, y0, x1, y1 = g[j]
            f_hit, p_hit = cf_ft[j] >= op, cf_pre[j] >= op
            rows.append(dict(
                clip=_clip_of(p.stem), stem=p.stem, k=_k_of(p.stem),
                size_bin=size_bin(x1 - x0, y1 - y0, edges),
                day_night=m.get("day_night", "?"),
                n_boxes_bin=("1" if len(g) <= 1 else "2-9" if len(g) <= 9
                             else "10-29" if len(g) <= 29 else "30+"),
                conf_pretrained=round(float(cf_pre[j]), 4),
                conf_finetuned=round(float(cf_ft[j]), 4),
                delta=round(float(cf_ft[j] - cf_pre[j]), 4),
                status=("둘다탐지" if f_hit and p_hit else "개선" if f_hit
                        else "회귀" if p_hit else "둘다미탐")))

    if not rows:
        raise SystemExit("GT 박스가 없습니다.")
    with open(out_dir / "box_delta.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)

    # ---- 집계 ----------------------------------------------------------------
    def tab(dim):
        g = defaultdict(Counter)
        for r in rows:
            g[r[dim]][r["status"]] += 1
        return g

    L = [f"# GT 박스별 파인튜닝 전/후 대응 비교 — {R['name']} / {fold} / conf {op}", "",
         f"- GT 박스 {len(rows)}개 · IoU {iou_thr}",
         "- **개선** = 사전학습 미탐 → 파인튜닝 탐지 / **회귀** = 사전학습 탐지 → 파인튜닝 미탐", ""]
    tot = Counter(r["status"] for r in rows)
    L += ["## 전체", "| 상태 | 개수 | 비율 |", "|---|---|---|"]
    for k in ("둘다탐지", "개선", "회귀", "둘다미탐"):
        L.append(f"| {k} | {tot[k]} | {tot[k]/len(rows):.3f} |")
    L += ["", f"**순증 = 개선 {tot['개선']} − 회귀 {tot['회귀']} = "
          f"{tot['개선']-tot['회귀']:+d}**", ""]
    for dim, title in [("size_bin", "크기별"), ("day_night", "주야별"),
                       ("n_boxes_bin", "밀도별")]:
        L += [f"## {title}", "| 값 | GT | 둘다탐지 | 개선 | 회귀 | 둘다미탐 | 순증 | 회귀율 |",
              "|---|---|---|---|---|---|---|---|"]
        for val, c in sorted(tab(dim).items(), key=lambda x: str(x[0])):
            n = sum(c.values())
            net = c["개선"] - c["회귀"]
            L.append(f"| {val} | {n} | {c['둘다탐지']} | {c['개선']} | **{c['회귀']}** | "
                     f"{c['둘다미탐']} | **{net:+d}** | {c['회귀']/n:.3f} |")
        L.append("")
    both = [r for r in rows if r["status"] == "둘다탐지"]
    if both:
        L += ["## 둘 다 탐지한 박스의 신뢰도 변화",
              f"- 평균 Δ {np.mean([r['delta'] for r in both]):+.4f} / "
              f"중앙값 {np.median([r['delta'] for r in both]):+.4f}", ""]
        L += ["| 크기 | n | Δ평균 |", "|---|---|---|"]
        g = defaultdict(list)
        for r in both:
            g[r["size_bin"]].append(r["delta"])
        for k in sorted(g):
            L.append(f"| {k} | {len(g[k])} | {float(np.mean(g[k])):+.4f} |")
    (out_dir / "box_delta_summary.md").write_text("\n".join(L), encoding="utf-8")

    # ---- 회귀 사례 HTML --------------------------------------------------------
    reg = defaultdict(int)
    for r in rows:
        if r["status"] == "회귀":
            reg[r["stem"]] += 1
    worst = [s for s, _ in sorted(reg.items(), key=lambda x: -x[1])][: args.max_cases]

    H = ["""<!doctype html><meta charset="utf-8"><title>회귀 사례</title><style>
body{font-family:system-ui,-apple-system,'Malgun Gothic',sans-serif;margin:24px;background:#fafafa}
h1{margin:0 0 4px}.sub{color:#666;margin-bottom:14px}
.legend{background:#fff;border:1px solid #ddd;border-radius:6px;padding:10px 14px;
 display:inline-block;margin-bottom:12px}
.sw{display:inline-block;width:12px;height:12px;margin:0 6px 0 14px}
.card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:12px;margin:12px 0}
.clip{font-weight:700;font-size:16px}.meta{color:#555;font-size:13px}
img{border:1px solid #ccc;border-radius:5px}
</style><h1>파인튜닝이 잃어버린 개체 — 회귀 사례</h1>"""]
    H.append(f'<div class="sub">사전학습은 찾았는데 파인튜닝이 놓친 박스가 많은 프레임 '
             f'상위 {len(worst)}장 · conf {op}</div>')
    H.append('<div class="legend"><span class="sw" style="background:#00dc00"></span>GT'
             '<span class="sw" style="background:#ff8c00"></span>사전학습'
             '<span class="sw" style="background:#ff0000"></span>파인튜닝</div>')
    for s in worst:
        p, g, cf_ft, cf_pre = by_img[s]
        im = cv2.imread(str(p))
        if im is None:
            continue
        m = meta.get(_clip_of(s), {})
        sx, sy = im.shape[1] / m.get("width", 1920), im.shape[0] / m.get("height", 1080)
        pb_p, pc_p = PP.get(s, (np.zeros((0, 4)), np.zeros((0,))))
        pb_f, pc_f = PF.get(s, (np.zeros((0, 4)), np.zeros((0,))))
        for b in g:
            cv2.rectangle(im, (int(b[0]*sx), int(b[1]*sy)), (int(b[2]*sx), int(b[3]*sy)),
                          (0, 220, 0), 2)
        for b, c in zip(pb_p, pc_p):
            if c >= op:
                cv2.rectangle(im, (int(b[0]*sx), int(b[1]*sy)),
                              (int(b[2]*sx), int(b[3]*sy)), (0, 140, 255), 2)
        for b, c in zip(pb_f, pc_f):
            if c >= op:
                cv2.rectangle(im, (int(b[0]*sx), int(b[1]*sy)),
                              (int(b[2]*sx), int(b[3]*sy)), (0, 0, 255), 2)
        h = int(im.shape[0] * 900 / im.shape[1])
        ok, buf = cv2.imencode(".jpg", cv2.resize(im, (900, h)), [cv2.IMWRITE_JPEG_QUALITY, 78])
        if not ok:
            continue
        H.append(f'<div class="card"><div><span class="clip">{_clip_of(s)}</span> '
                 f'<span class="meta">k={_k_of(s)} · {m.get("site","?")} · '
                 f'{m.get("day_night","?")} · GT {len(g)}개 · '
                 f'사전학습 {int((pc_p>=op).sum())} · 파인튜닝 {int((pc_f>=op).sum())} · '
                 f'<b>회귀 {reg[s]}개</b></span></div>'
                 f'<img src="data:image/jpeg;base64,{base64.b64encode(buf).decode()}" '
                 f'width="880"></div>')
    (out_dir / "box_delta.html").write_text("\n".join(H), encoding="utf-8")

    # ---- 콘솔 -------------------------------------------------------------------
    print(f"\n{'='*66}\nGT 박스 {len(rows)}개 · conf {op}\n{'='*66}")
    for k in ("둘다탐지", "개선", "회귀", "둘다미탐"):
        print(f"  {k:8} {tot[k]:6d}  ({tot[k]/len(rows):.3f})")
    print(f"  순증 {tot['개선']-tot['회귀']:+d}")
    print(f"\n{'크기':>12}{'GT':>7}{'개선':>7}{'회귀':>7}{'순증':>7}{'회귀율':>9}")
    for val, c in sorted(tab("size_bin").items(), key=lambda x: str(x[0])):
        n = sum(c.values())
        print(f"{val:>12}{n:7d}{c['개선']:7d}{c['회귀']:7d}"
              f"{c['개선']-c['회귀']:+7d}{c['회귀']/n:9.3f}")
    print(f"\n산출물 → {out_dir}\n  ★ box_delta_summary.md / box_delta.html")


if __name__ == "__main__":
    main()
