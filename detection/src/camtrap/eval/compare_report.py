"""파인튜닝 전/후 육안 비교 HTML 리포트.

목적
  GT 박스가 없어 수치로 검증할 수 없는 영상들에서도 두 모델의 차이를 눈으로 본다.

표본 선정 (누수 없음)
  `video_index.csv` 에 없는 영상 = **골드셋에 아예 없는 영상**만 고른다.
  골드셋 클립만 학습·평가에 쓰였으므로 이 표본은 train/val/test 어디에도 포함되지 않는다.
  매니페스트 `is_animal` 로 층화 추출한다(동물있음 / 동물없음 절반씩, 사이트 분산).

  ⚠️ 표본에는 박스 GT가 없다. 다만 매니페스트의 **영상 단위 정답(is_animal)** 은 있으므로
     "영상에 동물이 있는가"에 대한 판정은 채점할 수 있다. 개체 수는 판단하지 않는다.

산출물
  OUTPUT_ROOT/checks/compare_pre_post.html   자체 완결 HTML (이미지 base64 내장)
  OUTPUT_ROOT/checks/compare_pre_post.csv    표본별 수치

사용:
    python -m camtrap.eval.compare_report --config <cfg> --weights <best.pt>
    python -m camtrap.eval.compare_report --config <cfg> --weights <best.pt> \
        --n 100 --sites 평두메1 평두메2 평두메3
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


def sample_frames(video: Path, fps: float = 1.0, cap: int = 30):
    """영상에서 1fps로 프레임을 뽑는다(최대 cap장). 반환: [(t_sec, frame)]"""
    c = cv2.VideoCapture(str(video))
    src = c.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(c.get(cv2.CAP_PROP_FRAME_COUNT))
    if total <= 0:
        c.release()
        return []
    step = max(1, int(round(src / fps)))
    want = list(range(0, total, step))[:cap]
    want_set = set(want)
    out = []
    for i in range(total):
        ok, fr = c.read()
        if not ok:
            break
        if i in want_set:
            out.append((i / src, fr))
    c.release()
    return out


def norm_boxes(boxes, confs, W, H, floor=0.02):
    """박스를 [0,1] 정규화해 브라우저로 넘긴다.

    ★ 이미지에 박스를 구워 넣지 않는다. 그러면 신뢰도 커트라인이 고정돼 버린다.
      좌표만 넘기고 **브라우저가 임계값·NMS 를 적용해 그린다** → 슬라이더로 바로 바꿔 볼 수 있다.
    """
    out = []
    for b, c in zip(boxes, confs):
        if c < floor:
            continue
        out.append([round(float(b[0]) / W, 4), round(float(b[1]) / H, 4),
                    round(float(b[2]) / W, 4), round(float(b[3]) / H, 4), round(float(c), 4)])
    out.sort(key=lambda x: -x[4])
    return out


def b64(img, w=640, q=70):
    h = int(img.shape[0] * w / img.shape[1])
    ok, buf = cv2.imencode(".jpg", cv2.resize(img, (w, h)), [cv2.IMWRITE_JPEG_QUALITY, q])
    return base64.b64encode(buf).decode() if ok else ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--weights", required=True, help="파인튜닝 best.pt")
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--sites", nargs="*", default=[])
    ap.add_argument("--conf", type=float, default=None, help="표시 임계값(기본 infer.conf)")
    ap.add_argument("--frames-per-video", type=int, default=30)
    ap.add_argument("--no-cache", action="store_true",
                    help="진행 캐시를 쓰지 않는다(항상 처음부터)")
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    P, E, R = cfg["paths"], cfg["eval"], cfg["run"]
    droot = P["data_root"]
    thr = args.conf if args.conf is not None else float(cfg["infer"]["conf"])
    rng = random.Random(R["seed"])

    # ---- 표본: 골드셋에 없는 영상만 -------------------------------------------
    with resolve(droot, P["video_index"]).open(encoding="utf-8-sig") as f:
        gold_clips = {r["clip"] for r in csv.DictReader(f)}
    rows = list(csv.DictReader(
        resolve(droot, P["manifest_csv"]).open(encoding="utf-8-sig")))
    pool = [r for r in rows if r["File_Name"].rsplit(".", 1)[0] not in gold_clips]
    if args.sites:
        pool = [r for r in pool if r["Folder"] in args.sites]
    if not pool:
        raise SystemExit("표본 후보가 없습니다. --sites 조건을 확인하세요.")

    # is_animal 층화 + 사이트 분산
    by = defaultdict(list)
    for r in pool:
        by[(r["is_animal"], r["Folder"])].append(r)
    for v in by.values():
        rng.shuffle(v)
    half = args.n // 2
    picked: list[dict] = []
    for want_animal, quota in (("1", half), ("0", args.n - half)):
        keys = [k for k in by if k[0] == want_animal]
        rng.shuffle(keys)
        i = 0
        while len([p for p in picked if p["is_animal"] == want_animal]) < quota and keys:
            k = keys[i % len(keys)]
            if by[k]:
                picked.append(by[k].pop())
            else:
                keys.remove(k)
                if not keys:
                    break
                continue
            i += 1
    rng.shuffle(picked)
    print(f"[compare] 중단해도 셀을 다시 실행하면 이어서 진행됩니다 (영상 1편마다 저장)")
    print(f"[compare] 표본 {len(picked)}편 "
          f"(동물있음 {sum(1 for p in picked if p['is_animal']=='1')} / "
          f"동물없음 {sum(1 for p in picked if p['is_animal']=='0')})")
    print(f"          사이트 {dict(Counter(p['Folder'] for p in picked))}")
    print("          ※ 전부 골드셋 밖 영상 → train/val/test 어디에도 쓰이지 않음")

    # ---- 모델 -------------------------------------------------------------------
    from ultralytics import RTDETR, YOLO
    Cls = RTDETR if cfg["model"]["family"].lower() == "rtdetr" else YOLO
    ft = Cls(args.weights)
    pre = Cls(str(resolve_weights(E["pretrained_for_union"],
                                  resolve(droot, P["weights_cache"]))))
    imgsz, max_det = cfg["train"]["imgsz"], cfg["val"]["max_det"]
    vroot = resolve(droot, P["videos_dir"])

    # --- 진행 캐시: 영상 100편 디코딩에 15~25분이 걸린다. 중단해도 이어서 진행. ------
    ck_dir = resolve(P["output_root"], "checks")
    ck_dir.mkdir(parents=True, exist_ok=True)
    # ⚠️ 캐시 키에 가중치 지문을 넣는다. 넣지 않으면 재학습 후에도 옛 결과를 재사용해
    #    "파인튜닝 전후 비교"가 조용히 거짓이 된다.
    tag = cache_tag(args.weights, cfg["train"]["imgsz"])
    cache_fp = ck_dir / f"_compare_cache_v2_{tag}.jsonl"   # v2: 좌표 저장 스키마
    done: dict[str, dict] = {}
    if not args.no_cache and cache_fp.exists():
        for line in cache_fp.read_text(encoding="utf-8").splitlines():
            try:
                o = json.loads(line)
                done[o["rec"]["rel_path"]] = o
            except Exception:
                continue
        print(f"[compare] 캐시 재사용 {len(done)}편  ({cache_fp.name})")
    cache_out = cache_fp.open("a", encoding="utf-8") if not args.no_cache else None

    cards, recs = [], []
    for idx, r in enumerate(picked, 1):
        clip = r["File_Name"].rsplit(".", 1)[0]
        if r["rel_path"] in done:                       # 이미 처리한 영상은 건너뛴다
            o = done[r["rel_path"]]
            if "img" not in o:          # 구버전 캐시(박스가 구워진 이미지) → 무시
                continue
            recs.append(o["rec"])
            cards.append((o["rec"], o["img"], o["bx_pre"], o["bx_ft"]))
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
            s = max(c1, c2)
            if s > best["score"]:
                best = dict(score=s, t=t, frame=fr, ft=b1, pre=b2)
        if best["score"] < 0:
            continue
        if best["score"] == 0:                       # 둘 다 무탐지 → 중간 프레임
            t, fr = frames[len(frames) // 2]
            best.update(t=t, frame=fr, ft=(np.zeros((0, 4)), np.zeros((0,))),
                        pre=(np.zeros((0, 4)), np.zeros((0,))))

        Hh, Ww = best["frame"].shape[:2]
        bx_pre = norm_boxes(*best["pre"], Ww, Hh)
        bx_ft = norm_boxes(*best["ft"], Ww, Hh)
        n_pre = sum(1 for b in bx_pre if b[4] >= thr)
        n_ft = sum(1 for b in bx_ft if b[4] >= thr)

        is_animal = r["is_animal"] == "1"
        d_ft, d_pre = mx_ft >= thr, mx_pre >= thr
        verdict = ("일치" if d_ft == is_animal else ("미탐" if is_animal else "오탐"))
        change = ("동일" if d_ft == d_pre else
                  ("파인튜닝만 탐지" if d_ft else "사전학습만 탐지"))

        recs.append(dict(clip=clip, site=r["Folder"], category=r["Category"],
                         day_night=r["DayNight"], manifest_is_animal=r["is_animal"],
                         manifest_count=r["Count"],
                         maxconf_pretrained=round(mx_pre, 4), maxconf_finetuned=round(mx_ft, 4),
                         ndet_pretrained=n_pre, ndet_finetuned=n_ft,
                         detected_pretrained=d_pre, detected_finetuned=d_ft,
                         verdict_finetuned=verdict, change=change,
                         best_frame_sec=round(best["t"], 1), rel_path=r["rel_path"]))
        frame_b64 = b64(best["frame"])          # 박스 없는 원본 프레임 한 장
        cards.append((recs[-1], frame_b64, bx_pre, bx_ft))
        if cache_out:
            cache_out.write(json.dumps(
                {"rec": recs[-1], "img": frame_b64, "bx_pre": bx_pre, "bx_ft": bx_ft},
                ensure_ascii=False) + "\n")
            cache_out.flush()
        if idx % 5 == 0:
            print(f"    {idx}/{len(picked)}", end="\r")
    if cache_out:
        cache_out.close()
    print(" " * 40, end="\r")

    out_dir = resolve(P["output_root"], "checks")
    out_dir.mkdir(parents=True, exist_ok=True)
    if recs:
        with open(out_dir / "compare_pre_post.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(recs[0]))
            w.writeheader(); w.writerows(recs)

    # ---- 요약 (매니페스트 영상단위 정답 기준) -------------------------------------
    def stat(key):
        pos = [r for r in recs if r["manifest_is_animal"] == "1"]
        neg = [r for r in recs if r["manifest_is_animal"] == "0"]
        rec_ = sum(1 for r in pos if r[key]) / len(pos) if pos else float("nan")
        spec = sum(1 for r in neg if not r[key]) / len(neg) if neg else float("nan")
        return len(pos), len(neg), rec_, spec

    n_pos, n_neg, rec_ft, spec_ft = stat("detected_finetuned")
    _, _, rec_pre, spec_pre = stat("detected_pretrained")
    print("\n=== 골드셋 밖 표본 (매니페스트 영상단위 정답 기준) ===")
    print(f"  표본: 동물있음 {n_pos} / 동물없음 {n_neg} / conf {thr}")
    print(f"  pretrained  영상recall {rec_pre:.3f}  빈영상제거율 {spec_pre:.3f}")
    print(f"  finetuned   영상recall {rec_ft:.3f}  빈영상제거율 {spec_ft:.3f}")

    ch = Counter(r["change"] for r in recs)
    vd = Counter(r["verdict_finetuned"] for r in recs)

    payload = [{"rec": r, "img": img, "pre": bp, "ft": bf} for r, img, bp, bf in cards]

    H = ["""<!doctype html><meta charset="utf-8"><title>파인튜닝 전후 비교</title>
<style>
body{font-family:system-ui,-apple-system,'Malgun Gothic',sans-serif;margin:24px;background:#fafafa}
h1{margin:0 0 4px}.sub{color:#666;margin-bottom:14px}
.note{background:#fff8e1;border-left:4px solid #f0ad4e;padding:12px 16px;margin:12px 0;border-radius:4px}
.panel{position:sticky;top:0;z-index:9;background:#fff;border:1px solid #ccc;border-radius:8px;
 padding:12px 16px;margin:12px 0;box-shadow:0 2px 8px rgba(0,0,0,.06)}
.panel .row{display:flex;gap:26px;align-items:center;flex-wrap:wrap}
.panel label{font-size:14px;display:flex;gap:8px;align-items:center}
.panel input[type=range]{width:190px}
.val{font-weight:700;color:#2b7cd3;min-width:44px;display:inline-block;text-align:right}
table.s{border-collapse:collapse;margin:10px 0}
table.s td,table.s th{border:1px solid #ddd;padding:6px 12px;font-size:14px}
table.s th{background:#eee}
.card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:14px;margin:14px 0}
.hd{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}
.clip{font-weight:700;font-size:17px}.meta{color:#555;font-size:13px}
.tag{display:inline-block;border-radius:4px;padding:2px 9px;font-size:12px;color:#fff;margin-right:6px}
.t-일치{background:#5cb85c}.t-미탐{background:#d9534f}.t-오탐{background:#f0ad4e}.c{background:#777}
.pair{display:flex;gap:12px;flex-wrap:wrap;margin-top:10px}
figure{margin:0}figcaption{font-size:13px;color:#444;text-align:center;padding-top:4px}
canvas{border:1px solid #ccc;border-radius:6px;display:block}
button{margin:0 6px 6px 0;padding:6px 12px;border:1px solid #bbb;background:#fff;
 border-radius:4px;cursor:pointer}
button.on{background:#2b7cd3;color:#fff;border-color:#2b7cd3}
</style>
<h1>파인튜닝 전후 비교 — 골드셋 밖 표본</h1>"""]
    H.append(f'<div class="sub">표본 {len(recs)}편 · '
             f'<span style="color:#ff8c00">주황 = 사전학습 MDv6</span> / '
             f'<span style="color:red">빨강 = 파인튜닝</span></div>')
    H.append('<div class="note"><b>이 표본은 학습·평가 어디에도 쓰이지 않았습니다.</b> '
             'video_index.csv 에 없는 영상만 골랐습니다.<br>'
             '박스 GT는 없습니다. 매니페스트의 <b>영상 단위 정답(동물 있음/없음)</b>만 있으므로 '
             '"영상에 동물이 있는가"만 채점합니다. '
             '<b>개체 수는 판단하지 않습니다</b> — 박스 개수로 실제 개체 수를 알 수 없습니다.</div>')

    # ── 조작 패널 ──────────────────────────────────────────────────────────
    H.append(f"""<div class="panel">
 <div class="row">
  <label>신뢰도 커트라인 <input type="range" id="conf" min="0.02" max="0.95" step="0.01"
      value="{thr}" oninput="render()"> <span class="val" id="confv">{thr:.2f}</span></label>
  <label><input type="checkbox" id="nms" checked onchange="render()"> 겹치는 박스 병합(NMS)</label>
  <label>병합 IoU <input type="range" id="niou" min="0.20" max="0.95" step="0.05"
      value="0.60" oninput="render()"> <span class="val" id="niouv">0.60</span></label>
  <label><input type="checkbox" id="cross" onchange="render()">
      두 모델 박스끼리도 병합</label>
 </div>
 <div class="row" style="margin-top:8px">
  <span id="summary" class="meta"></span>
 </div>
 <div class="row" style="margin-top:6px">
  <span>
   <button onclick="fv('')" class="on">전체</button>
   <button onclick="fv('미탐')">미탐만</button>
   <button onclick="fv('오탐')">오탐만</button>
   <button onclick="fc('파인튜닝만 탐지')">파인튜닝만 탐지</button>
   <button onclick="fc('사전학습만 탐지')">사전학습만 탐지</button>
  </span>
 </div>
</div>""")
    H.append('<div id="cards"></div>')
    H.append("<script>const DATA = " + json.dumps(payload, ensure_ascii=False) + ";</script>")
    H.append("""<script>
// ── 후처리: 임계값 + NMS 를 브라우저에서 적용한다 ────────────────────────────
// 박스를 이미지에 굽지 않고 좌표로 넘겼기 때문에, 커트라인을 바꾸면 즉시 다시 그린다.
function iou(a,b){
  const x0=Math.max(a[0],b[0]), y0=Math.max(a[1],b[1]);
  const x1=Math.min(a[2],b[2]), y1=Math.min(a[3],b[3]);
  const w=Math.max(0,x1-x0), h=Math.max(0,y1-y0), it=w*h;
  const aa=(a[2]-a[0])*(a[3]-a[1]), bb=(b[2]-b[0])*(b[3]-b[1]);
  return it/(aa+bb-it+1e-9);
}
function post(boxes, thr, useNms, nIou){
  let b = boxes.filter(x=>x[4]>=thr).slice().sort((p,q)=>q[4]-p[4]);
  if(!useNms) return b;
  const keep=[];
  for(const x of b){ if(keep.every(k=>iou(x,k)<nIou)) keep.push(x); }
  return keep;
}
function drawOn(cv, imgEl, boxes, color){
  const W=620, H=Math.round(imgEl.naturalHeight*W/imgEl.naturalWidth);
  cv.width=W; cv.height=H;
  const g=cv.getContext('2d');
  g.drawImage(imgEl,0,0,W,H);
  g.lineWidth=2; g.strokeStyle=color; g.fillStyle=color;
  g.font='13px sans-serif';
  for(const b of boxes){
    const x=b[0]*W, y=b[1]*H, w=(b[2]-b[0])*W, h=(b[3]-b[1])*H;
    g.strokeRect(x,y,w,h);
    g.fillText(b[4].toFixed(2), x, Math.max(12,y-3));
  }
}
const imgCache={};
function render(){
  const thr=parseFloat(document.getElementById('conf').value);
  const useNms=document.getElementById('nms').checked;
  const nIou=parseFloat(document.getElementById('niou').value);
  const cross=document.getElementById('cross').checked;
  document.getElementById('confv').textContent=thr.toFixed(2);
  document.getElementById('niouv').textContent=nIou.toFixed(2);

  let posN=0,negN=0,recF=0,recP=0,spF=0,spP=0;
  DATA.forEach((d,i)=>{
    const card=document.getElementById('card'+i);
    let bp=post(d.pre,thr,useNms,nIou), bf=post(d.ft,thr,useNms,nIou);
    if(cross){                     // 두 모델 박스를 합쳐 중복 제거한 결과를 각 패널에 반영
      const all=post(d.pre.concat(d.ft),thr,useNms,nIou);
      bp=all; bf=all;
    }
    const dF=d.rec.maxconf_finetuned>=thr, dP=d.rec.maxconf_pretrained>=thr;
    const isA=d.rec.manifest_is_animal==='1';
    if(isA){posN++; if(dF)recF++; if(dP)recP++;} else {negN++; if(!dF)spF++; if(!dP)spP++;}
    const verdict = dF===isA ? '일치' : (isA ? '미탐' : '오탐');
    const change  = dF===dP ? '동일' : (dF ? '파인튜닝만 탐지' : '사전학습만 탐지');
    card.dataset.v=verdict; card.dataset.c=change;
    card.querySelector('.jv').className='tag t-'+verdict; card.querySelector('.jv').textContent=verdict;
    card.querySelector('.jc').textContent=change;
    card.querySelector('.np').textContent=bp.length;
    card.querySelector('.nf').textContent=bf.length;
    const img=imgCache['i'+i];
    if(img && img.complete){
      drawOn(card.querySelector('.cvp'), img, bp, '#ff8c00');
      drawOn(card.querySelector('.cvf'), img, bf, '#ff0000');
    }
  });
  document.getElementById('summary').innerHTML =
    `<b>conf ${thr.toFixed(2)}</b> 기준 &nbsp;|&nbsp; 동물있음 ${posN}편 · 동물없음 ${negN}편 &nbsp;|&nbsp; `+
    `사전학습 recall ${(recP/Math.max(1,posN)).toFixed(3)} / 빈영상제거 ${(spP/Math.max(1,negN)).toFixed(3)}`+
    ` &nbsp;→&nbsp; <b>파인튜닝 recall ${(recF/Math.max(1,posN)).toFixed(3)} / `+
    `빈영상제거 ${(spF/Math.max(1,negN)).toFixed(3)}</b>`;
}
function fv(v){document.querySelectorAll('.card').forEach(c=>{
  c.style.display=(!v||c.dataset.v===v)?'':'none';});}
function fc(v){document.querySelectorAll('.card').forEach(c=>{
  c.style.display=(!v||c.dataset.c===v)?'':'none';});}

// 카드 생성
const box=document.getElementById('cards');
DATA.forEach((d,i)=>{
  const r=d.rec;
  const el=document.createElement('div');
  el.className='card'; el.id='card'+i;
  el.innerHTML=`<div class="hd"><span class="clip">${r.clip}</span>
    <span class="meta">${r.site} · ${r.category} · ${r.day_night} ·
    매니페스트 ${r.manifest_is_animal==='1'?'동물있음':'동물없음'}(Count=${r.manifest_count}) ·
    프레임 t≈${r.best_frame_sec}s</span></div>
    <div><span class="tag jv"></span><span class="tag c jc"></span></div>
    <div class="meta" style="margin-top:4px">경로: ${r.rel_path}</div>
    <div class="pair">
      <figure><canvas class="cvp"></canvas><figcaption>사전학습 MDv6 ·
        최대conf ${r.maxconf_pretrained} · 박스 <span class="np"></span></figcaption></figure>
      <figure><canvas class="cvf"></canvas><figcaption>파인튜닝 ·
        최대conf ${r.maxconf_finetuned} · 박스 <span class="nf"></span></figcaption></figure>
    </div>`;
  box.appendChild(el);
  const img=new Image();
  img.onload=()=>render();
  img.src='data:image/jpeg;base64,'+d.img;
  imgCache['i'+i]=img;
});
render();
</script>""")
    hp = out_dir / "compare_pre_post.html"
    hp.write_text("\n".join(H), encoding="utf-8")
    print(f"\n산출물 → {out_dir}\n  ★ {hp}  ({hp.stat().st_size/1e6:.1f} MB)")


if __name__ == "__main__":
    main()
