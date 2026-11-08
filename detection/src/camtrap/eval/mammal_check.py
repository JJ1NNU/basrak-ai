"""포유류 능력 퇴화 검증 — 박스 GT가 없어도 할 수 있는 최선의 측정.

가설
  조류 밀집 데이터로만 파인튜닝한 결과, 포유류(대개 큰 객체) 탐지력이 떨어졌다.

왜 이 스크립트가 필요한가
  골드셋은 조류 100%라 포유류 박스 GT가 없다. 그러나 매니페스트에는
  **영상 단위 정답(Category)** 이 있으므로 "이 영상에 동물이 있는가"는 채점할 수 있다.
  파인튜닝 전/후를 **같은 영상·같은 프레임**에서 재는 대응표본(paired) 비교라
  절대 성능이 아니라 **변화량**을 신뢰할 수 있다.

★ 대조군이 핵심
  포유류만 보면 "임계값이 전반적으로 올라간 것"과 "포유류만 나빠진 것"을 구분할 수 없다.
  그래서 조류 영상을 같은 수만큼 뽑아 함께 잰다. 두 집단의 변화량 차이가 증거다.

표본
  매니페스트에서 골드셋(video_index.csv)에 없는 영상만 고른다 → train/val/test 어디에도 없다.
  포유류: 고라니_노루 / 중형포유류 / 멧돼지 전수
  조류 대조군: 같은 수만큼 무작위(사이트·주야 층화)

사용:
    python -m camtrap.eval.mammal_check --config <cfg> --weights <best.pt>
    python -m camtrap.eval.mammal_check --config <cfg> --weights <best.pt> --control 40 --no-cache

산출물 (OUTPUT_ROOT/checks/)
    mammal_check.csv     영상별 대응 비교
    mammal_check.md      요약 통계
    mammal_check.html    ★ 좌(사전학습) / 우(파인튜닝) 나란히 보기
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

from camtrap.eval.evaluate import cache_tag
from camtrap.models.weights import resolve_weights
from camtrap.utils.common import load_config, resolve

MAMMAL = {"고라니_노루", "중형포유류", "멧돼지"}


def sample_frames(video: Path, fps=1.0, cap=30):
    c = cv2.VideoCapture(str(video))
    src = c.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(c.get(cv2.CAP_PROP_FRAME_COUNT))
    if total <= 0:
        c.release()
        return []
    step = max(1, int(round(src / fps)))
    want = set(range(0, total, step))
    out, i = [], 0
    while len(out) < cap:
        ok, fr = c.read()
        if not ok:
            break
        if i in want:
            out.append((i / src, fr))
        i += 1
    c.release()
    return out


def draw(img, boxes, confs, color, thr):
    im, n, areas = img.copy(), 0, []
    for b, cf in zip(boxes, confs):
        if cf < thr:
            continue
        n += 1
        x0, y0, x1, y1 = [int(v) for v in b]
        areas.append((x1 - x0) * (y1 - y0))
        cv2.rectangle(im, (x0, y0), (x1, y1), color, 3)
        cv2.putText(im, f"{cf:.2f}", (x0, max(22, y0 - 7)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)
    return im, n, areas


def b64(img, w=600, q=70):
    h = int(img.shape[0] * w / img.shape[1])
    ok, buf = cv2.imencode(".jpg", cv2.resize(img, (w, h)), [cv2.IMWRITE_JPEG_QUALITY, q])
    return base64.b64encode(buf).decode() if ok else ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--weights", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--control", type=int, default=0,
                    help="조류 대조군 편수 (0이면 포유류와 같은 수)")
    ap.add_argument("--conf", type=float, default=None)
    ap.add_argument("--frames-per-video", type=int, default=30)
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    P, E, R = cfg["paths"], cfg["eval"], cfg["run"]
    droot = P["data_root"]
    thr = args.conf if args.conf is not None else float(cfg["infer"]["conf"])
    rng = random.Random(R["seed"])

    with resolve(droot, P["video_index"]).open(encoding="utf-8-sig") as f:
        gold = {r["clip"] for r in csv.DictReader(f)}
    rows = list(csv.DictReader(
        resolve(droot, P["manifest_csv"]).open(encoding="utf-8-sig")))
    pool = [r for r in rows if r["File_Name"].rsplit(".", 1)[0] not in gold]

    mam = [r for r in pool if r["Category"] in MAMMAL]
    n_ctrl = args.control or len(mam)
    birds = [r for r in pool if r["Category"] == "조류"]
    by = defaultdict(list)
    for r in birds:
        by[(r["Folder"], r["DayNight"])].append(r)
    for v in by.values():
        rng.shuffle(v)
    keys = sorted(by)
    ctrl, i = [], 0
    while len(ctrl) < min(n_ctrl, len(birds)) and keys:
        k = keys[i % len(keys)]
        if by[k]:
            ctrl.append(by[k].pop())
        else:
            keys.remove(k)
            if not keys:
                break
            continue
        i += 1
    picked = [("포유류", r) for r in mam] + [("조류(대조)", r) for r in ctrl]

    print(f"[mammal] 포유류 {len(mam)}편 / 조류 대조군 {len(ctrl)}편 (전부 골드셋 밖)")
    print(f"         포유류 카테고리 {dict(Counter(r['Category'] for r in mam))}")
    print(f"         표시 conf {thr} · 중단해도 이어서 진행")

    from ultralytics import RTDETR, YOLO
    Cls = RTDETR if cfg["model"]["family"].lower() == "rtdetr" else YOLO
    ft = Cls(args.weights)
    pre_path = str(resolve_weights(E["pretrained_for_union"],
                                   resolve(droot, P["weights_cache"])))
    pre = Cls(pre_path)
    imgsz, max_det = cfg["train"]["imgsz"], cfg["val"]["max_det"]
    vroot = resolve(droot, P["videos_dir"])

    ck = resolve(P["output_root"], "checks")
    ck.mkdir(parents=True, exist_ok=True)
    cache_fp = ck / f"_mammal_cache_{cache_tag(args.weights, imgsz)}.jsonl"
    done = {}
    if not args.no_cache and cache_fp.exists():
        for ln in cache_fp.read_text(encoding="utf-8").splitlines():
            try:
                o = json.loads(ln)
                done[o["rec"]["rel_path"]] = o
            except Exception:
                pass
        print(f"[mammal] 캐시 재사용 {len(done)}편")
    cout = None if args.no_cache else cache_fp.open("a", encoding="utf-8")

    recs, cards = [], []
    for idx, (grp, r) in enumerate(picked, 1):
        if r["rel_path"] in done:
            o = done[r["rel_path"]]
            recs.append(o["rec"])
            cards.append((o["rec"], o["pre"], o["ft"]))
            continue
        vp = vroot / r["rel_path"]
        if not vp.exists():
            print(f"  ⚠️ 영상 없음: {vp}")
            continue
        frames = sample_frames(vp, 1.0, args.frames_per_video)
        if not frames:
            continue

        best = dict(score=-1.0)
        mx_ft = mx_pre = 0.0
        nd_ft = nd_pre = 0
        ar_ft, ar_pre = [], []
        for t, fr in frames:
            r1 = ft.predict(fr, imgsz=imgsz, conf=0.02, max_det=max_det, verbose=False)[0]
            r2 = pre.predict(fr, imgsz=imgsz, conf=0.02, max_det=max_det, verbose=False)[0]
            b1 = (r1.boxes.xyxy.cpu().numpy(), r1.boxes.conf.cpu().numpy()) if len(r1.boxes) \
                else (np.zeros((0, 4)), np.zeros((0,)))
            b2 = (r2.boxes.xyxy.cpu().numpy(), r2.boxes.conf.cpu().numpy()) if len(r2.boxes) \
                else (np.zeros((0, 4)), np.zeros((0,)))
            c1 = float(b1[1].max()) if len(b1[1]) else 0.0
            c2 = float(b2[1].max()) if len(b2[1]) else 0.0
            mx_ft, mx_pre = max(mx_ft, c1), max(mx_pre, c2)
            nd_ft = max(nd_ft, int((b1[1] >= thr).sum()))
            nd_pre = max(nd_pre, int((b2[1] >= thr).sum()))
            for b, c, acc in ((b1, c1, ar_ft), (b2, c2, ar_pre)):
                for bb, cc in zip(b[0], b[1]):
                    if cc >= thr:
                        acc.append(float(np.sqrt(max(0., (bb[2]-bb[0])*(bb[3]-bb[1])))))
            s = max(c1, c2)
            if s > best["score"]:
                best = dict(score=s, t=t, frame=fr, ft=b1, pre=b2)
        if best["score"] < 0:
            continue
        if best["score"] == 0:
            t, fr = frames[len(frames) // 2]
            best.update(t=t, frame=fr, ft=(np.zeros((0, 4)), np.zeros((0,))),
                        pre=(np.zeros((0, 4)), np.zeros((0,))))

        im_pre, n_pre, _ = draw(best["frame"], *best["pre"], (255, 140, 0), thr)
        im_ft, n_ft, _ = draw(best["frame"], *best["ft"], (0, 0, 255), thr)
        rec = dict(group=grp, clip=r["File_Name"].rsplit(".", 1)[0], site=r["Folder"],
                   category=r["Category"], day_night=r["DayNight"],
                   manifest_count=r["Count"],
                   maxconf_pretrained=round(mx_pre, 4), maxconf_finetuned=round(mx_ft, 4),
                   delta_conf=round(mx_ft - mx_pre, 4),
                   detected_pretrained=mx_pre >= thr, detected_finetuned=mx_ft >= thr,
                   ndet_pretrained=n_pre, ndet_finetuned=n_ft,
                   median_size_pretrained=round(float(np.median(ar_pre)), 1) if ar_pre else 0.0,
                   median_size_finetuned=round(float(np.median(ar_ft)), 1) if ar_ft else 0.0,
                   verdict=("동일" if (mx_ft >= thr) == (mx_pre >= thr)
                            else ("파인튜닝이 잃음" if mx_pre >= thr else "파인튜닝이 얻음")),
                   best_frame_sec=round(best["t"], 1), rel_path=r["rel_path"])
        recs.append(rec)
        p64, f64 = b64(im_pre), b64(im_ft)
        cards.append((rec, p64, f64))
        if cout:
            cout.write(json.dumps({"rec": rec, "pre": p64, "ft": f64},
                                  ensure_ascii=False) + "\n")
            cout.flush()
        if idx % 5 == 0:
            print(f"    {idx}/{len(picked)}", end="\r")
    if cout:
        cout.close()
    print(" " * 40, end="\r")

    if not recs:
        raise SystemExit("처리된 영상이 없습니다. 경로를 확인하세요.")
    with open(ck / "mammal_check.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(recs[0]))
        w.writeheader(); w.writerows(recs)

    # ---- 요약 --------------------------------------------------------------
    def stat(g):
        rs = [r for r in recs if r["group"] == g]
        if not rs:
            return None
        dp = sum(r["detected_pretrained"] for r in rs) / len(rs)
        df = sum(r["detected_finetuned"] for r in rs) / len(rs)
        d = [r["delta_conf"] for r in rs]
        return dict(n=len(rs), det_pre=round(dp, 4), det_ft=round(df, 4),
                    det_delta=round(df - dp, 4),
                    conf_pre=round(float(np.mean([r["maxconf_pretrained"] for r in rs])), 4),
                    conf_ft=round(float(np.mean([r["maxconf_finetuned"] for r in rs])), 4),
                    conf_delta_mean=round(float(np.mean(d)), 4),
                    conf_delta_median=round(float(np.median(d)), 4),
                    lost=sum(1 for r in rs if r["verdict"] == "파인튜닝이 잃음"),
                    gained=sum(1 for r in rs if r["verdict"] == "파인튜닝이 얻음"))

    S = {g: stat(g) for g in ("포유류", "조류(대조)")}
    L = ["# 포유류 퇴화 검증 (대응표본)", "",
         f"- 표본은 전부 골드셋 밖 = train/val/test 어디에도 없음",
         f"- 같은 영상·같은 프레임에서 두 모델을 비교 → **변화량**을 신뢰할 수 있음",
         f"- 표시 conf {thr}", "",
         "| 집단 | n | 영상탐지율(사전학습→파인튜닝) | Δ | 평균 최대conf(전→후) | Δ평균 | Δ중앙값 | 잃음 | 얻음 |",
         "|---|---|---|---|---|---|---|---|---|"]
    for g, s in S.items():
        if not s:
            continue
        L.append(f"| **{g}** | {s['n']} | {s['det_pre']} → {s['det_ft']} | "
                 f"**{s['det_delta']:+.4f}** | {s['conf_pre']} → {s['conf_ft']} | "
                 f"**{s['conf_delta_mean']:+.4f}** | {s['conf_delta_median']:+.4f} | "
                 f"{s['lost']} | {s['gained']} |")
    if S["포유류"] and S["조류(대조)"]:
        diff = S["포유류"]["conf_delta_mean"] - S["조류(대조)"]["conf_delta_mean"]
        L += ["", f"**차이-of-차이 = {diff:+.4f}**",
              "", "- 음수면 포유류가 조류보다 더 많이 떨어졌다는 뜻 → 종 특이적 퇴화",
              "- 0 근처면 전반적 신뢰도 이동일 뿐 → 임계값 재조정으로 해결 가능"]
        L += ["", "## 카테고리별", "| 카테고리 | n | 탐지율 전→후 | Δconf 평균 |", "|---|---|---|---|"]
        for cat in sorted({r["category"] for r in recs}):
            rs = [r for r in recs if r["category"] == cat]
            L.append(f"| {cat} | {len(rs)} | "
                     f"{sum(r['detected_pretrained'] for r in rs)/len(rs):.3f} → "
                     f"{sum(r['detected_finetuned'] for r in rs)/len(rs):.3f} | "
                     f"{float(np.mean([r['delta_conf'] for r in rs])):+.4f} |")
    (ck / "mammal_check.md").write_text("\n".join(L), encoding="utf-8")

    # ---- HTML --------------------------------------------------------------
    H = ["""<!doctype html><meta charset="utf-8"><title>포유류 퇴화 검증</title><style>
body{font-family:system-ui,-apple-system,'Malgun Gothic',sans-serif;margin:24px;background:#fafafa}
h1{margin:0 0 4px}.sub{color:#666;margin-bottom:14px}
table.s{border-collapse:collapse;margin:12px 0;background:#fff}
table.s td,table.s th{border:1px solid #ddd;padding:6px 12px;font-size:14px}
table.s th{background:#eee}
.card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:12px;margin:12px 0}
.hd{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}
.clip{font-weight:700;font-size:16px}.meta{color:#555;font-size:13px}
.tag{display:inline-block;border-radius:4px;padding:2px 9px;font-size:12px;color:#fff;margin-right:6px}
.t-잃음{background:#d9534f}.t-얻음{background:#5cb85c}.t-동일{background:#888}
.grp{background:#337ab7}
.pair{display:flex;gap:10px;flex-wrap:wrap;margin-top:8px}
figure{margin:0}figcaption{font-size:13px;color:#444;text-align:center;padding-top:4px}
img{border:1px solid #ccc;border-radius:5px}
button{margin:0 6px 8px 0;padding:6px 12px;border:1px solid #bbb;background:#fff;border-radius:4px;cursor:pointer}
</style><h1>포유류 퇴화 검증 — 파인튜닝 전/후 대응 비교</h1>"""]
    H.append(f'<div class="sub">표본 {len(recs)}편 · 전부 골드셋 밖 · 표시 conf ≥ {thr} · '
             '<span style="color:#ff8c00">주황 = 사전학습</span> / '
             '<span style="color:red">빨강 = 파인튜닝</span></div>')
    H.append('<table class="s"><tr><th>집단</th><th>n</th><th>영상탐지율 전→후</th>'
             '<th>Δ</th><th>평균 최대conf 전→후</th><th>Δ평균</th><th>잃음</th><th>얻음</th></tr>')
    for g, s in S.items():
        if not s:
            continue
        H.append(f"<tr><td><b>{g}</b></td><td>{s['n']}</td>"
                 f"<td>{s['det_pre']} → {s['det_ft']}</td><td><b>{s['det_delta']:+.4f}</b></td>"
                 f"<td>{s['conf_pre']} → {s['conf_ft']}</td>"
                 f"<td><b>{s['conf_delta_mean']:+.4f}</b></td>"
                 f"<td>{s['lost']}</td><td>{s['gained']}</td></tr>")
    H.append("</table>")
    H.append('<div><button onclick="f(\'\',\'\')">전체</button>'
             '<button onclick="f(\'포유류\',\'\')">포유류만</button>'
             '<button onclick="f(\'\',\'파인튜닝이 잃음\')">잃은 것만</button>'
             '<button onclick="f(\'\',\'파인튜닝이 얻음\')">얻은 것만</button></div>')
    for r, p64, f64 in sorted(cards, key=lambda x: x[0]["delta_conf"]):
        H.append(f'<div class="card" data-g="{r["group"]}" data-v="{r["verdict"]}">'
                 f'<div class="hd"><span class="clip">{r["clip"]}</span>'
                 f'<span class="meta">{r["site"]} · {r["category"]} · {r["day_night"]} · '
                 f'Count={r["manifest_count"]} · t≈{r["best_frame_sec"]}s</span></div>'
                 f'<div><span class="tag grp">{r["group"]}</span>'
                 f'<span class="tag t-{r["verdict"].replace("파인튜닝이 ","")}">{r["verdict"]}</span>'
                 f'<span class="meta">Δconf {r["delta_conf"]:+.3f}</span></div>'
                 f'<div class="pair">'
                 f'<figure><img src="data:image/jpeg;base64,{p64}" width="580">'
                 f'<figcaption>사전학습 · conf {r["maxconf_pretrained"]} · '
                 f'박스 {r["ndet_pretrained"]} · 중앙크기 {r["median_size_pretrained"]}px</figcaption></figure>'
                 f'<figure><img src="data:image/jpeg;base64,{f64}" width="580">'
                 f'<figcaption>파인튜닝 · conf {r["maxconf_finetuned"]} · '
                 f'박스 {r["ndet_finetuned"]} · 중앙크기 {r["median_size_finetuned"]}px</figcaption></figure>'
                 f'</div></div>')
    H.append("""<script>
function f(g,v){document.querySelectorAll('.card').forEach(c=>{
 c.style.display=((!g||c.dataset.g===g)&&(!v||c.dataset.v===v))?'':'none';});}
</script>""")
    (ck / "mammal_check.html").write_text("\n".join(H), encoding="utf-8")

    print("\n" + "=" * 66)
    for g, s in S.items():
        if s:
            print(f"  {g:10} n={s['n']:3d}  탐지율 {s['det_pre']:.3f} → {s['det_ft']:.3f} "
                  f"({s['det_delta']:+.3f})  Δconf평균 {s['conf_delta_mean']:+.4f}  "
                  f"잃음 {s['lost']} / 얻음 {s['gained']}")
    if S["포유류"] and S["조류(대조)"]:
        print(f"\n  차이-of-차이 = "
              f"{S['포유류']['conf_delta_mean'] - S['조류(대조)']['conf_delta_mean']:+.4f}")
        print("   음수 → 포유류가 조류보다 더 떨어짐(종 특이적 퇴화)")
        print("   0 근처 → 전반적 신뢰도 이동일 뿐(임계값 재조정으로 해결 가능)")
    print(f"\n산출물 → {ck}\n  ★ {ck/'mammal_check.html'}")


if __name__ == "__main__":
    main()
