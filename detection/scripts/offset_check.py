"""프레임 정렬(offset)을 **눈으로 한 번에 판정**하는 도구.

무엇을 보여주나
  소스마다 표본 클립을 몇 개 골라, 각 표본에 대해 Δ = -2..+2 를 가로로 나열한다.
  각 칸은 **GT 박스가 붙게 될 프레임(k+Δ)** 위에 GT(초록)와 사전학습 모델 예측(빨강)을
  겹쳐 그린 것이다.

  → **초록 박스가 동물 위에 정확히 얹힌 칸의 Δ** 가 정답이다.
    그 Δ 만큼 config 의 `data.frame_index.offset[<소스>]` 을 더하면 된다.

왜 이렇게 하나
  offset 은 소스당 정수 하나뿐이고 한 번만 정하면 끝난다.
  수백 장을 추론해 IoU 를 평균 내는 것보다, 몇 장을 사람이 보는 편이 빠르고 확실하다.
  (2026-08-08: 파일명 규칙에서 유추한 offset 이 틀려 테스트 GT 의 85% 가 오염됐다)

사용:
    python scripts/offset_check.py --config <cfg>
    python scripts/offset_check.py --config <cfg> --sources boxes_csv --samples 8
    python scripts/offset_check.py --config <cfg> --no-detector      # GT 만 (GPU 불필요)

산출: OUTPUT_ROOT/checks/offset_check.html  (자체 완결 HTML, 이미지 내장)
"""
from __future__ import annotations

import argparse
import base64
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cv2
import numpy as np

from camtrap.utils.common import load_config, parse_gt_frame, resolve


def draw_panel(img_path: Path, gt_xyxy, pred, thr, W0, H0, width=440):
    im = cv2.imread(str(img_path))
    if im is None:
        return ""
    sx, sy = im.shape[1] / W0, im.shape[0] / H0
    for b in gt_xyxy:                                   # GT: 초록, 두껍게
        cv2.rectangle(im, (int(b[0] * sx), int(b[1] * sy)),
                      (int(b[2] * sx), int(b[3] * sy)), (0, 230, 0), 4)
    if pred is not None:
        pb, pc = pred
        for b, c in zip(pb, pc):                        # 예측: 빨강, 얇게
            if c < thr:
                continue
            cv2.rectangle(im, (int(b[0]), int(b[1])), (int(b[2]), int(b[3])), (0, 0, 255), 2)
    h = int(im.shape[0] * width / im.shape[1])
    ok, buf = cv2.imencode(".jpg", cv2.resize(im, (width, h)),
                           [cv2.IMWRITE_JPEG_QUALITY, 80])
    return base64.b64encode(buf).decode() if ok else ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--sources", nargs="*", default=None,
                    help="비우면 config 에서 활성화된 소스 전부")
    ap.add_argument("--samples", type=int, default=5, help="소스당 표본 클립 수")
    ap.add_argument("--deltas", type=int, nargs="*", default=[-2, -1, 0, 1, 2])
    ap.add_argument("--min-boxes", type=int, default=2,
                    help="표본으로 쓸 프레임의 최소 GT 박스 수(많을수록 판정이 쉽다)")
    ap.add_argument("--conf", type=float, default=0.3, help="예측 박스 표시 임계값")
    ap.add_argument("--no-detector", action="store_true",
                    help="모델 예측 없이 GT 만 그린다(GPU 불필요, 더 빠름)")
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
        raise SystemExit(f"{frames_root} 에 프레임이 없습니다. 먼저 프레임을 추출하세요.")

    det = None
    if not args.no_detector:
        try:
            from camtrap.models.weights import resolve_weights
            from ultralytics import RTDETR, YOLO
            Cls = RTDETR if cfg["model"]["family"].lower() == "rtdetr" else YOLO
            det = Cls(str(resolve_weights(E["pretrained_for_union"],
                                          resolve(droot, P["weights_cache"]))))
        except Exception as e:
            print(f"⚠️ 모델 로드 실패 → GT 만 표시합니다: {e}")

    rng = random.Random(cfg["run"]["seed"])
    H = ["""<!doctype html><meta charset="utf-8"><title>프레임 정렬 판정</title><style>
body{font-family:system-ui,-apple-system,'Malgun Gothic',sans-serif;margin:22px;background:#fafafa}
h1{margin:0 0 6px}h2{margin:26px 0 8px;padding-bottom:6px;border-bottom:2px solid #ccc}
.note{background:#fff8e1;border-left:4px solid #f0ad4e;padding:12px 16px;margin:14px 0;
 border-radius:4px;line-height:1.6}
.legend{display:inline-block;background:#fff;border:1px solid #ddd;border-radius:6px;
 padding:8px 14px;margin:8px 0}
.g{display:inline-block;width:12px;height:12px;background:#00e600;margin-right:6px}
.r{display:inline-block;width:12px;height:12px;background:#ff0000;margin:0 6px 0 18px}
.row{background:#fff;border:1px solid #ddd;border-radius:8px;padding:12px;margin:14px 0;
 overflow-x:auto}
.meta{color:#555;font-size:13px;margin-bottom:8px}
.panels{display:flex;gap:10px}
figure{margin:0}
figcaption{font-size:13px;text-align:center;padding-top:5px;font-weight:600}
img{border:2px solid #ccc;border-radius:5px;display:block}
.cur img{border-color:#0d6efd;border-width:3px}
.cur figcaption{color:#0d6efd}
code{background:#eee;padding:2px 6px;border-radius:3px}
</style>
<h1>프레임 정렬(offset) 판정</h1>"""]
    H.append('<div class="legend"><span class="g"></span>GT (정답 박스)'
             + ('<span class="r"></span>사전학습 모델 예측' if det else '') + '</div>')
    H.append(f"""<div class="note">
<b>보는 법.</b> 한 줄이 표본 하나다. 가로로 Δ = {args.deltas} 를 나열했고,
각 칸은 <b>그 Δ 를 적용했을 때 GT 가 붙게 될 프레임</b>이다.<br>
→ <b>초록 박스가 동물 위에 정확히 얹힌 칸의 Δ</b> 를 고르면 된다.
파란 테두리가 현재 설정(Δ=0)이다.<br><br>
<b>고친 뒤.</b> 그 소스의 <code>data.frame_index.offset</code> 에 Δ 를 <b>더한다</b>.
예: 현재 <code>boxes_csv: 1</code> 인데 Δ=-1 이 맞으면 → <code>boxes_csv: 0</code>.<br>
수정 후 <b>커밋·push → 데이터셋 빌드부터 다시</b> 실행해야 반영된다.
</div>""")

    summary = []
    for src in srcs:
        pool = [im for im in coco["images"]
                if im["source"] == src and len(ann.get(im["id"], [])) >= args.min_boxes]
        if not pool:
            pool = [im for im in coco["images"]
                    if im["source"] == src and len(ann.get(im["id"], [])) >= 1]
        rng.shuffle(pool)

        rows, used = [], 0
        for im in pool:
            if used >= args.samples:
                break
            k = parse_gt_frame(im["file_name"], src, off)
            if k is None:
                continue
            panels = []
            for d in args.deltas:
                p = grid.get((im["clip"], k + d))
                if p is None:
                    panels.append((d, ""))
                    continue
                pred = None
                if det is not None:
                    r = det.predict(str(p), imgsz=cfg["train"]["imgsz"], conf=args.conf,
                                    max_det=cfg["val"]["max_det"], verbose=False)[0]
                    pred = ((r.boxes.xyxy.cpu().numpy(), r.boxes.conf.cpu().numpy())
                            if len(r.boxes) else (np.zeros((0, 4)), np.zeros((0,))))
                panels.append((d, draw_panel(p, ann[im["id"]], pred, args.conf,
                                             im.get("width", 1920), im.get("height", 1080))))
            if not any(b for _, b in panels):
                continue
            rows.append((im, k, panels))
            used += 1

        H.append(f'<h2>{src} — 현재 offset {off.get(src, 0)} · 표본 {len(rows)}개</h2>')
        if not rows:
            H.append('<div class="note">표본을 만들지 못했습니다. '
                     '프레임이 추출되어 있는지 확인하세요.</div>')
            summary.append((src, off.get(src, 0), 0))
            continue
        for im, k, panels in rows:
            H.append(f'<div class="row"><div class="meta">'
                     f'<b>{im["clip"]}</b> · {im.get("site","?")} · {im.get("day_night","?")} · '
                     f'GT 박스 {len(ann[im["id"]])}개 · 파일명 <code>{im["file_name"]}</code> · '
                     f'격자 k={k}</div><div class="panels">')
            for d, b64 in panels:
                cls = ' class="cur"' if d == 0 else ''
                cap = f'Δ = {d:+d}' + (' (현재)' if d == 0 else '')
                if b64:
                    H.append(f'<figure{cls}><img src="data:image/jpeg;base64,{b64}">'
                             f'<figcaption>{cap}</figcaption></figure>')
                else:
                    H.append(f'<figure{cls}><div style="width:440px;height:248px;'
                             f'background:#eee;border-radius:5px;display:flex;'
                             f'align-items:center;justify-content:center;color:#999">'
                             f'프레임 없음</div><figcaption>{cap}</figcaption></figure>')
            H.append('</div></div>')
        summary.append((src, off.get(src, 0), len(rows)))

    H.append("""<h2>수정 방법</h2><div class="note">
<code>configs/exp/*.yaml</code> 의 <code>data.frame_index.offset</code> 을 고친다:
<pre>    offset:
      coco_detection: 0
      result:         0
      bird:           1
      boxes_csv:      1      # ← Δ 만큼 더한 값으로
      mammal_batch:   1</pre>
커밋·push 후 <b>데이터셋 빌드 → 학습 → 평가</b> 를 다시 실행한다.
</div>""")

    out_dir = resolve(P["output_root"], "checks")
    out_dir.mkdir(parents=True, exist_ok=True)
    fp = out_dir / "offset_check.html"
    fp.write_text("\n".join(H), encoding="utf-8")

    print("\n=== 표본 생성 결과 ===")
    print(f"{'소스':16}{'현재 offset':>12}{'표본':>7}")
    for s, o, n in summary:
        print(f"{s:16}{o:>12}{n:>7}")
    print(f"\n★ {fp}")
    print("  초록 박스가 동물 위에 정확히 얹힌 칸의 Δ 를 고르세요.")
    print("  그 Δ 를 현재 offset 에 **더한** 값이 정답입니다.")


if __name__ == "__main__":
    main()
