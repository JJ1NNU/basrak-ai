"""GT 어노테이션 누락 점검.

무엇을 하는가
  매니페스트(`labels_all_모름제외.csv`)의 **영상 단위 정답(is_animal, Category)** 과
  골드셋 COCO의 **박스 어노테이션**을 대조해 누락 의심 지점을 찾아낸다.

  실측 사례(2026-08-03): 평두메2 test 58클립 중 3편(04180347_1, 05050374_1, 05080388_1)이
  매니페스트에는 `조류`인데 COCO에는 박스가 0개였다. 평가 하네스는 이를 "빈 영상"으로
  오인해 오탐 3건으로 셌고, precision이 실제보다 낮게 나왔다.

⚠️ 개체 수는 추론하지 않는다.
  한 영상의 실제 개체 수는 박스 개수로 알 수 없다(가려짐·프레임 이탈·미어노테이션).
  이 도구는 **"박스가 있다/없다"** 와 **"모델이 뭔가를 봤다"** 만 보고하고,
  최종 판단은 사람이 영상을 보고 내린다.

플래그 종류
  A_animal_but_no_box   매니페스트=동물있음 인데 클립 전체 박스 0개  → 거의 확실한 누락
  B_empty_but_has_box   매니페스트=동물없음 인데 박스가 있음          → 라벨/박스 충돌
  C_model_sees_no_gt    GT 0박스 프레임인데 모델이 높은 conf로 탐지  → 누락 후보
  D_not_in_goldset      매니페스트=동물있음 인데 골드셋에 아예 없음    → 미어노테이션 영상

산출물
  gt_audit.csv          클립별 대조표 (전체)
  gt_audit_flagged.csv  플래그가 붙은 클립만
  gt_audit.html         ★ 사람이 눈으로 확인하는 리포트 (프레임 + 박스 그림)

사용:
    python -m camtrap.eval.gt_audit --config <cfg>                  # 대조표만 (모델 불필요)
    python -m camtrap.eval.gt_audit --config <cfg> --weights <pt>   # C 플래그 + HTML
    python -m camtrap.eval.gt_audit --config <cfg> --weights <pt> --sites 평두메2
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from camtrap.utils.common import load_config, parse_gt_frame, resolve


def b64(img, w=760, q=72) -> str:
    h = int(img.shape[0] * w / img.shape[1])
    small = cv2.resize(img, (w, h))
    ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, q])
    return base64.b64encode(buf).decode() if ok else ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--weights", default=None, help="있으면 C 플래그와 HTML을 생성")
    ap.add_argument("--sites", nargs="*", default=[])
    ap.add_argument("--conf", type=float, default=0.35, help="C 플래그 판정 임계값")
    ap.add_argument("--max-html", type=int, default=120)
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    P, D, E = cfg["paths"], cfg["data"], cfg["eval"]
    droot = P["data_root"]

    rows = list(csv.DictReader(
        resolve(droot, P["manifest_csv"]).open(encoding="utf-8-sig")))
    man = {r["File_Name"].rsplit(".", 1)[0]: r for r in rows}
    if args.sites:
        man = {k: v for k, v in man.items() if v["Folder"] in args.sites}

    coco = json.loads(resolve(droot, P["coco_json"]).read_text(encoding="utf-8"))
    keep = {k for k, v in D["sources"].items() if v}
    off = D["frame_index"]["offset"]

    per_ann = defaultdict(list)
    for a in coco["annotations"]:
        per_ann[a["image_id"]].append(a["bbox"])
    gold = defaultdict(lambda: dict(frames=0, boxes=0, zero_frames=[], src=None,
                                    site=None, day_night=None))
    for im in coco["images"]:
        if im["source"] not in keep:
            continue
        g = gold[im["clip"]]
        g["frames"] += 1
        nb = len(per_ann.get(im["id"], []))
        g["boxes"] += nb
        g["src"], g["site"], g["day_night"] = im["source"], im["site"], im["day_night"]
        if nb == 0:
            k = parse_gt_frame(im["file_name"], im["source"], off)
            if k:
                g["zero_frames"].append(k)

    # ---- 모델 추론 (C 플래그) --------------------------------------------------
    det: dict[tuple[str, int], tuple[np.ndarray, np.ndarray]] = {}
    frames_root = resolve(droot, P["frames_dir"])
    grid: dict[tuple[str, int], Path] = {}
    for p in frames_root.rglob("*.jpg"):
        c, _, kk = p.stem.rpartition("_")
        if c and kk.isdigit():
            grid[(c, int(kk))] = p

    if args.weights:
        from ultralytics import RTDETR, YOLO
        Cls = RTDETR if cfg["model"]["family"].lower() == "rtdetr" else YOLO
        model = Cls(args.weights)
        targets = [(c, k) for c, g in gold.items() for k in g["zero_frames"]
                   if (c, k) in grid and c in man]
        print(f"[audit] GT 0박스 프레임 {len(targets)}장에 모델 추론...")
        B = 8
        for i in range(0, len(targets), B):
            ch = targets[i:i + B]
            res = model.predict([str(grid[t]) for t in ch], imgsz=cfg["train"]["imgsz"],
                                conf=0.05, max_det=cfg["val"]["max_det"], verbose=False)
            for t, r in zip(ch, res):
                det[t] = ((r.boxes.xyxy.cpu().numpy(), r.boxes.conf.cpu().numpy())
                          if len(r.boxes) else (np.zeros((0, 4)), np.zeros((0,))))
            if i % (B * 20) == 0:
                print(f"    {min(i + B, len(targets))}/{len(targets)}", end="\r")
        print(" " * 40, end="\r")

    # ---- 대조표 ----------------------------------------------------------------
    out, flagged = [], []
    for clip, m in sorted(man.items()):
        g = gold.get(clip)
        in_gold = g is not None
        is_animal = m["is_animal"] == "1"
        n_box = g["boxes"] if in_gold else 0
        zf = g["zero_frames"] if in_gold else []
        hi = [(k, float(det[(clip, k)][1].max())) for k in zf
              if (clip, k) in det and len(det[(clip, k)][1])
              and float(det[(clip, k)][1].max()) >= args.conf]

        flags = []
        if in_gold and is_animal and n_box == 0:
            flags.append("A_animal_but_no_box")
        if in_gold and (not is_animal) and n_box > 0:
            flags.append("B_empty_but_has_box")
        if hi:
            flags.append("C_model_sees_no_gt")
        if (not in_gold) and is_animal:
            flags.append("D_not_in_goldset")

        row = dict(clip=clip, site=m["Folder"], category=m["Category"],
                   manifest_is_animal=m["is_animal"], manifest_count=m["Count"],
                   day_night=m["DayNight"], in_goldset=in_gold,
                   gold_source=(g["src"] if in_gold else ""),
                   gold_frames=(g["frames"] if in_gold else 0),
                   gold_boxes=n_box, gold_zero_box_frames=len(zf),
                   model_flag_frames=len(hi),
                   model_max_conf=round(max([c for _, c in hi], default=0.0), 4),
                   flags="|".join(flags), rel_path=m["rel_path"])
        out.append(row)
        if flags:
            row["_hi"] = hi
            flagged.append(row)

    out_dir = resolve(P["output_root"], "checks")
    out_dir.mkdir(parents=True, exist_ok=True)

    def dump(rs, fn):
        if not rs:
            return
        fields = [k for k in rs[0] if not k.startswith("_")]
        with open(out_dir / fn, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader(); w.writerows(rs)

    dump(out, "gt_audit.csv")
    dump(flagged, "gt_audit_flagged.csv")

    cnt = defaultdict(int)
    for r in flagged:
        for f in r["flags"].split("|"):
            cnt[f] += 1
    print("\n=== GT 어노테이션 점검 ===")
    print(f"  매니페스트 영상 {len(out)} / 골드셋 포함 {sum(1 for r in out if r['in_goldset'])}")
    for k in ["A_animal_but_no_box", "B_empty_but_has_box",
              "C_model_sees_no_gt", "D_not_in_goldset"]:
        print(f"  {k:24} {cnt.get(k, 0)}")
    print("\n  ⚠️ 개체 수는 박스 개수로 알 수 없습니다. 이 표는 '박스 유무'만 말합니다.")

    # ---- HTML ------------------------------------------------------------------
    if not args.weights:
        print(f"\n산출물 → {out_dir}  (--weights 를 주면 HTML 리포트도 만듭니다)")
        return

    cards = []
    for r in sorted(flagged, key=lambda x: -x["model_max_conf"])[: args.max_html]:
        clip = r["clip"]
        ks = [k for k, _ in r.get("_hi", [])][:2]
        if not ks and clip in gold:
            ks = gold[clip]["zero_frames"][:1]
        imgs = []
        for k in ks:
            p = grid.get((clip, k))
            if not p:
                continue
            img = cv2.imread(str(p))
            if img is None:
                continue
            pb, pc = det.get((clip, k), (np.zeros((0, 4)), np.zeros((0,))))
            sx = img.shape[1] / 1920.0
            sy = img.shape[0] / 1080.0
            for b, c in zip(pb, pc):
                if c < args.conf:
                    continue
                x0, y0, x1, y1 = [int(v) for v in
                                  (b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy)]
                cv2.rectangle(img, (x0, y0), (x1, y1), (0, 0, 255), 3)
                cv2.putText(img, f"{c:.2f}", (x0, max(20, y0 - 6)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
            imgs.append((k, b64(img)))
        if imgs:
            cards.append((r, imgs))

    html = ["""<!doctype html><meta charset="utf-8"><title>GT 어노테이션 점검</title>
<style>
body{font-family:system-ui,-apple-system,'Malgun Gothic',sans-serif;margin:24px;background:#fafafa}
h1{margin:0 0 4px} .sub{color:#666;margin-bottom:18px}
.note{background:#fff8e1;border-left:4px solid #f0ad4e;padding:12px 16px;margin:16px 0;border-radius:4px}
.card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:14px;margin:14px 0}
.hd{display:flex;gap:14px;align-items:baseline;flex-wrap:wrap}
.clip{font-weight:700;font-size:17px} .meta{color:#555;font-size:13px}
.flag{display:inline-block;background:#d9534f;color:#fff;border-radius:4px;padding:2px 8px;
 font-size:12px;margin-right:6px}
.flag.B{background:#f0ad4e} .flag.C{background:#5bc0de} .flag.D{background:#777}
.imgs{display:flex;gap:10px;flex-wrap:wrap;margin-top:10px}
.imgs figure{margin:0} .imgs img{border-radius:6px;border:1px solid #ccc}
figcaption{font-size:12px;color:#666;text-align:center}
button{margin-right:6px;padding:6px 12px;border:1px solid #bbb;background:#fff;border-radius:4px;
 cursor:pointer}
</style>
<h1>GT 어노테이션 점검</h1>"""]
    html.append(f'<div class="sub">플래그 {len(flagged)}건 / 표시 {len(cards)}건 · '
                f'판정 conf ≥ {args.conf} · 빨간 박스 = 모델 예측 (GT는 0개인 프레임)</div>')
    html.append('<div class="note"><b>개체 수는 박스 개수로 판단하지 마세요.</b> '
                '가려짐·프레임 이탈·미어노테이션 때문에 실제 개체 수와 박스 수는 다릅니다. '
                '이 리포트는 "박스가 있다/없다"와 "모델이 뭔가를 봤다"만 보고합니다. '
                '최종 판단은 원본 영상을 보고 내리세요.</div>')
    html.append('<div><button onclick="f(\'\')">전체</button>'
                '<button onclick="f(\'A_\')">A 누락의심</button>'
                '<button onclick="f(\'B_\')">B 라벨충돌</button>'
                '<button onclick="f(\'C_\')">C 모델탐지</button></div>')
    for r, imgs in cards:
        fl = "".join(f'<span class="flag {f[0]}">{f}</span>' for f in r["flags"].split("|"))
        html.append(f'<div class="card" data-flags="{r["flags"]}">'
                    f'<div class="hd"><span class="clip">{r["clip"]}</span>'
                    f'<span class="meta">{r["site"]} · {r["category"]} · {r["day_night"]} · '
                    f'매니페스트 Count={r["manifest_count"]} · GT박스 {r["gold_boxes"]} · '
                    f'모델최대conf {r["model_max_conf"]}</span></div>'
                    f'<div>{fl}</div>'
                    f'<div class="meta" style="margin-top:6px">경로: {r["rel_path"]}</div>'
                    '<div class="imgs">'
                    + "".join(f'<figure><img src="data:image/jpeg;base64,{d}" width="620">'
                              f'<figcaption>frame k={k} (t≈{k-1}s)</figcaption></figure>'
                              for k, d in imgs)
                    + '</div></div>')
    html.append("""<script>
function f(p){document.querySelectorAll('.card').forEach(c=>{
  c.style.display = (!p || c.dataset.flags.includes(p)) ? '' : 'none';});}
</script>""")
    hp = out_dir / "gt_audit.html"
    hp.write_text("\n".join(html), encoding="utf-8")
    print(f"\n산출물 → {out_dir}\n  ★ {hp}")


if __name__ == "__main__":
    main()
