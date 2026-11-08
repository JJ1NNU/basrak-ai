"""평가 하네스 v3 — 영상 / 프레임 / 박스 세 층위를 모두, 종 불균형까지 분해해서 측정한다.

v1 대비 바뀐 것
  1. ★ 박스 단위 매칭(IoU 기반). "한 마리도 놓치지 않기"를 위치까지 포함해 직접 측정한다.
     v1의 영상 단위 recall은 47마리 떼에서 1마리만 잡아도 1.0이라 포화됐다.
  2. ★ 진짜 음성(빈 영상) 투입. 매니페스트 is_animal=0 영상을 평가에 넣는다.
     v1 테스트셋은 58클립 전부가 조류 영상이라 precision·검토부담이 정의되지 않았다.
     ⚠️ 빈 영상은 **테스트 사이트에서만** 가져온다(사이트 홀드아웃 유지).
  3. ★ 사전학습 모델도 동일 지표로 계산. 파인튜닝이 실제로 뭘 바꿨는지 판정 가능.
  4. 목표 recall별 운영점 표: recall 0.95/0.99/1.00을 만족하는 최소 conf와
     그때의 빈영상 제거율·검토부담.
  5. GT 박스가 0개인 어노테이션 클립은 **영상 지표에서 제외**한다.
     "동물 없음"이 아니라 "어노테이션 누락"일 수 있기 때문이다(gt_audit.py 참조).

매칭 방식
  이미지별로 예측을 신뢰도 내림차순 정렬하고 IoU >= iou_thr 인 미매칭 GT에 탐욕 매칭한다.
  임계값 스윕은 정렬 리스트를 따라 내려가며 계산하므로 COCO 방식과 동일하고 정확하다.

산출물 (OUTPUT_ROOT/eval/<exp>/<fold>/)
  eval_summary.md         ★ 먼저 볼 것
  eval_box.csv            모델 × conf × 박스 지표 (recall/precision/F1/mIoU)
  eval_box_breakdown.csv  크기·주야·밀도·사이트별 박스 recall
  eval_clip.csv           모델 × conf × 영상 지표 (빈영상 포함, 특이도 포함)
  eval_operating.csv      목표 recall별 운영점
  eval_empty.csv          빈 영상별 결과 (어느 영상이 안 걸러졌는가)
  missed_boxes.json       놓친 개체 목록 — 사례 단위 점검
  run_meta.json           재현성 + known_gaps

사용:
    python -m camtrap.eval.evaluate --config <cfg> --weights <best.pt> --set run.fold=fold_A
    python -m camtrap.eval.evaluate --config <cfg> --weights <best.pt> --no-negatives
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

from camtrap.models.weights import resolve_weights
from camtrap.utils.common import load_config, resolve, set_seed, write_run_meta


def _clip_of(stem: str) -> str:
    return stem.split("__k")[0] if "__k" in stem else stem.rsplit("_", 1)[0]


def _k_of(stem: str) -> int:
    try:
        return int(stem.split("__k")[1].split("__")[0])
    except Exception:
        try:
            return int(stem.rsplit("_", 1)[1])
        except Exception:
            return -1


def _source_of(stem: str) -> str:
    parts = stem.split("__")
    return parts[-1] if len(parts) >= 3 else "?"


def iou_mat(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)), dtype=float)
    x0 = np.maximum(a[:, None, 0], b[None, :, 0])
    y0 = np.maximum(a[:, None, 1], b[None, :, 1])
    x1 = np.minimum(a[:, None, 2], b[None, :, 2])
    y1 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.clip(x1 - x0, 0, None) * np.clip(y1 - y0, 0, None)
    aa = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1])
    bb = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / (aa[:, None] + bb[None, :] - inter + 1e-9)


def size_bin(w: float, h: float, edges: list[int]) -> str:
    s = math.sqrt(max(w, 0.0) * max(h, 0.0))
    lo = 0
    for e in edges:
        if s < e:
            return f"{lo:>3}-{e}px"
        lo = e
    return f"{edges[-1]}+px"


# --------------------------------------------------------------------------- #
# 추론 결과 캐시 — 중간에 끊겨도 이어서 할 수 있게 한다.
#   test 1,586장 + 빈영상 5,300여장 × 모델 2개 ≒ 13,800회 추론(약 20분).
#   Colab Free 세션이 그 사이에 끊기는 일이 잦으므로 주기적으로 Drive에 저장한다.
#   캐시 키 = 가중치 파일명·크기·수정시각 + imgsz. 가중치가 바뀌면 자동으로 무효화된다.
# --------------------------------------------------------------------------- #
def cache_tag(model_path: str, imgsz: int) -> str:
    st = Path(model_path).stat()
    raw = f"{Path(model_path).name}|{st.st_size}|{int(st.st_mtime)}|{imgsz}"
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def load_cache(fp: Path) -> dict:
    if not fp.exists():
        return {}
    try:
        z = np.load(fp, allow_pickle=False)
        stems, counts = z["stems"], z["counts"]
        boxes, confs = z["boxes"], z["confs"]
        clss = z["clss"] if "clss" in z.files else np.zeros(len(confs), np.int16)
    except Exception as e:
        print(f"    ⚠️ 캐시 손상 → 무시하고 새로 추론: {e}")
        return {}
    out, off = {}, 0
    for s, c in zip(stems, counts):
        c = int(c)
        out[str(s)] = (boxes[off:off + c].astype(float), confs[off:off + c].astype(float),
                       clss[off:off + c].astype(int))
        off += c
    return out


def save_cache(fp: Path, d: dict) -> None:
    stems = list(d)
    counts = np.array([len(d[s][1]) for s in stems], np.int32)
    boxes = (np.concatenate([d[s][0] for s in stems], 0) if stems
             else np.zeros((0, 4), np.float32)).astype(np.float32)
    confs = (np.concatenate([d[s][1] for s in stems], 0) if stems
             else np.zeros((0,), np.float32)).astype(np.float32)
    clss = (np.concatenate([d[s][2] for s in stems], 0) if stems
            else np.zeros((0,), np.int16)).astype(np.int16)
    fp.parent.mkdir(parents=True, exist_ok=True)
    tmp = fp.with_suffix(".tmp.npz")          # 저장 중 끊겨도 기존 캐시가 깨지지 않게
    np.savez_compressed(tmp, stems=np.array(stems), counts=counts, boxes=boxes,
                        confs=confs, clss=clss)
    tmp.replace(fp)


def predict_all(model_path, img_paths, imgsz, max_det, Cls,
                cache_fp: Path | None = None, batch=8, flush_every=500,
                conf_floor=0.005):
    """이미지별 (xyxy, conf). conf=0.001 로 한 번만 추론하고 임계값은 사후 스윕.

    cache_fp 가 주어지면 이미 추론한 이미지는 건너뛰고, flush_every 장마다 저장한다.
    → 중간에 끊고 셀을 다시 실행하면 끝난 지점부터 이어진다.
    """
    out = load_cache(cache_fp) if cache_fp else {}
    todo = [p for p in img_paths if Path(p).stem not in out]
    if cache_fp and out:
        print(f"    캐시 재사용 {len(out)}장 / 남은 {len(todo)}장")
    if not todo:
        return out

    model = Cls(str(model_path))
    done_since_flush = 0
    try:
        for i in range(0, len(todo), batch):
            chunk = [str(p) for p in todo[i:i + batch]]
            res = model.predict(chunk, imgsz=imgsz, conf=conf_floor,
                                max_det=max_det, verbose=False)
            for p, r in zip(todo[i:i + batch], res):
                if len(r.boxes):
                    cl = (r.boxes.cls.cpu().numpy().astype(int)
                          if getattr(r.boxes, "cls", None) is not None
                          else np.zeros(len(r.boxes), int))
                    out[Path(p).stem] = (r.boxes.xyxy.cpu().numpy().astype(float),
                                         r.boxes.conf.cpu().numpy().astype(float), cl)
                else:
                    out[Path(p).stem] = (np.zeros((0, 4)), np.zeros((0,)), np.zeros((0,), int))
            done_since_flush += len(chunk)
            if cache_fp and done_since_flush >= flush_every:
                save_cache(cache_fp, out)
                done_since_flush = 0
            if i % (batch * 25) == 0:
                print(f"    {min(i + batch, len(todo))}/{len(todo)}", end="\r")
    except KeyboardInterrupt:
        if cache_fp:
            save_cache(cache_fp, out)
            print(f"\n    ⏸ 중단됨 — {len(out)}장까지 캐시에 저장했습니다. "
                  "셀을 다시 실행하면 이어서 진행합니다.")
        raise
    finally:
        if cache_fp:
            save_cache(cache_fp, out)
    print(" " * 50, end="\r")
    return out


def filter_class(PRED: dict, keep_ids: list[int]) -> dict:
    """animal 클래스만 남긴다.

    nc=3(animal/person/vehicle)로 학습하므로 사전학습 MDv6도 person·vehicle 을 낸다.
    그것을 animal GT와 대조하면 오탐으로 잘못 집계된다 → 여기서 걸러낸다.
    사람·차량 검출은 별도 집계 대상이지 검출 성능의 오탐이 아니다.
    """
    ks = set(int(x) for x in keep_ids)
    out = {}
    for k, v in PRED.items():
        b, c = v[0], v[1]
        cl = v[2] if len(v) > 2 else np.zeros(len(c), int)
        m = np.array([int(x) in ks for x in cl], bool) if len(c) else np.zeros(0, bool)
        out[k] = (b[m], c[m], cl[m]) if len(c) else (b, c, cl)
    return out


def count_nonanimal(PRED: dict, keep_ids: list[int], conf: float) -> dict:
    """사람·차량 검출 별도 집계 (STATUS §5-⑤)."""
    ks = set(int(x) for x in keep_ids)
    cnt = Counter()
    for v in PRED.values():
        c = v[1]
        cl = v[2] if len(v) > 2 else np.zeros(len(c), int)
        for x, cf in zip(cl, c):
            if int(x) not in ks and cf >= conf:
                cnt[int(x)] += 1
    return dict(cnt)


def match_boxes(preds, gts, iou_thr):
    """탐욕 매칭 → (예측별 (conf,is_tp,iou), GT별 matched_conf, GT별 matched_iou)"""
    pb, pc = preds
    if len(pc):
        o = np.argsort(-pc)
        pb, pc = pb[o], pc[o]
    M = iou_mat(pb, gts)
    used = np.zeros(len(gts), dtype=bool)
    gconf = np.zeros(len(gts))
    giou = np.zeros(len(gts))
    rec = []
    for i in range(len(pb)):
        j, best = -1, iou_thr
        for jj in range(len(gts)):
            if not used[jj] and M[i, jj] >= best:
                j, best = jj, M[i, jj]
        if j >= 0:
            used[j] = True
            gconf[j], giou[j] = pc[i], best
            rec.append((float(pc[i]), True, float(best)))
        else:
            rec.append((float(pc[i]), False, 0.0))
    return rec, gconf, giou


def nms_merge(b, c, thr=0.65):
    """union 변형용: 두 모델 예측을 합친 뒤 중복 억제."""
    if len(b) <= 1:
        return b, c
    o = np.argsort(-c)
    b, c = b[o], c[o]
    M = iou_mat(b, b)
    keep = []
    for i in range(len(b)):
        if all(M[i, j] < thr for j in keep):
            keep.append(i)
    return b[keep], c[keep]




# --------------------------------------------------------------------------- #
# 사례 점검 — 통계로 안 보이는 장단점을 눈으로 잡는다
# --------------------------------------------------------------------------- #
def build_cases(out_dir, variants, clip_meta, clip_frames, gt_by_img, img_path,
                clip_recall_all, cmax_all, missed_all, empty_rows, cat_rows, op,
                max_per_group=10):
    """4개 그룹을 뽑아 GT(초록)/예측(빨강)을 그린 HTML 리포트를 만든다.

      A 완전 미탐 클립      box recall 0 인데 GT가 많은 클립 — 가장 아픈 실패
      B 안 걸러진 빈 영상   오탐 원인(물결·바람·그림자)을 눈으로 확인
      C 희귀 카테고리       표본이 적어 통계가 무의미한 종 — 전수 점검
      D 놓친 작은 개체      크기 하한이 어디인지 감을 잡는다
    """
    ft = variants["finetuned"]
    cr = clip_recall_all["finetuned"]
    cmax = cmax_all["finetuned"]
    groups = []

    # A. 완전 미탐 / 최악 클립
    worst = sorted([c for c in cr if clip_meta[c]["gt_boxes"] > 0],
                   key=lambda c: (cr[c], -clip_meta[c]["gt_boxes"]))[:max_per_group]
    groups.append(("A. 최악 클립 (박스 recall 하위)", "worst", worst))

    # B. 안 걸러진 빈 영상
    unf = [r["clip"] for r in empty_rows if not r.get("filtered_finetuned", True)][:max_per_group]
    groups.append(("B. 안 걸러진 빈 영상 (오탐)", "fp", unf))

    # C. 희귀 카테고리 클립 전수
    # ⚠️ '동물 없음'(음성 카테고리)은 희귀종이 아니다. 전수 점검 대상에서 뺀다.
    neg_cats = {"동물 없음", "없음", "empty"}
    rare = {r["category"] for r in cat_rows
            if r["model"] == "finetuned" and not r["statistically_valid"]
            and r["category"] not in neg_cats}
    rc = [c for c, m in clip_meta.items()
          if m["category"] in rare and m["kind"] == "annotated"][:max_per_group * 2]
    groups.append((f"C. 희귀 카테고리 전수 점검 {sorted(rare)}", "rare", rc))

    # D. 놓친 작은 개체가 많은 클립
    small = defaultdict(int)
    for r in missed_all["finetuned"]:
        if r["size_bin"].strip().startswith(("0-", "32-")):
            small[r["clip"]] += 1
    dsm = [c for c, _ in sorted(small.items(), key=lambda x: -x[1])][:max_per_group]
    groups.append(("D. 소형 개체를 많이 놓친 클립", "small", dsm))

    H = ["""<!doctype html><meta charset="utf-8"><title>사례 점검</title><style>
body{font-family:system-ui,-apple-system,'Malgun Gothic',sans-serif;margin:24px;background:#fafafa}
h1{margin:0 0 4px}h2{margin:26px 0 8px;padding-bottom:6px;border-bottom:2px solid #ddd}
.sub{color:#666;margin-bottom:14px}
.legend{background:#fff;border:1px solid #ddd;border-radius:6px;padding:10px 14px;margin:12px 0;
 display:inline-block}
.g{display:inline-block;width:12px;height:12px;background:#00dc00;margin-right:6px}
.r{display:inline-block;width:12px;height:12px;background:#ff0000;margin:0 6px 0 16px}
.card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:12px;margin:12px 0}
.hd{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}
.clip{font-weight:700;font-size:16px}.meta{color:#555;font-size:13px}
.bad{color:#c00;font-weight:700}
.imgs{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}
figure{margin:0}figcaption{font-size:12px;color:#666;text-align:center}
img{border:1px solid #ccc;border-radius:5px}
</style><h1>사례 점검 리포트</h1>"""]
    H.append(f'<div class="sub">운영 conf {op} · 파인튜닝 모델 기준</div>')
    H.append('<div class="legend"><span class="g"></span>GT (정답)'
             '<span class="r"></span>모델 예측 (conf ≥ %.2f)</div>' % op)

    for title, key, clips in groups:
        H.append(f'<h2>{title} — {len(clips)}건</h2>')
        if not clips:
            H.append('<div class="sub">해당 사례 없음 ✅</div>')
            continue
        for c in clips:
            m = clip_meta[c]
            stems = clip_frames[c]
            # GT가 가장 많은 프레임 → 없으면 예측 conf 최대 프레임
            best = max(stems, key=lambda s: (len(gt_by_img.get(s, [])),
                                             float(ft[s][1].max())
                                             if s in ft and len(ft[s][1]) else 0.0))
            cand = [best]
            others = [s for s in stems if s != best]
            if others:
                cand.append(max(others, key=lambda s: float(ft[s][1].max())
                                if s in ft and len(ft[s][1]) else 0.0))
            figs = []
            for s in cand[:2]:
                p = img_path.get(s)
                if p is None:
                    continue
                _v = ft.get(s, (np.zeros((0, 4)), np.zeros((0,)), np.zeros((0,), int)))
                pb, pc = _v[0], _v[1]
                d = draw_case(p, gt_by_img.get(s, np.zeros((0, 4))), pb, pc, op)
                if d:
                    figs.append((s, len(gt_by_img.get(s, [])), int((pc >= op).sum()), d))
            rc_ = cr.get(c, float("nan"))
            H.append(f'<div class="card"><div class="hd">'
                     f'<span class="clip">{c}</span>'
                     f'<span class="meta">{m["site"]} · {m["category"]} · {m["day_night"]} · '
                     f'{m["source"]} · 매니페스트 Count={m["manifest_count"]} · '
                     f'GT박스 {m["gt_boxes"]} · 프레임 {len(stems)}</span></div>'
                     f'<div class="meta">박스 recall '
                     f'<span class="{"bad" if rc_ == 0 else ""}">{rc_:.3f}</span> · '
                     f'영상 최대 conf {cmax.get(c, 0.0):.3f}</div><div class="imgs">'
                     + "".join(f'<figure><img src="data:image/jpeg;base64,{d}" width="600">'
                               f'<figcaption>k={_k_of(s)} · GT {ng}개 · 예측 {npd}개</figcaption>'
                               f'</figure>' for s, ng, npd, d in figs)
                     + '</div></div>')

    # 놓친 개체 크기 히스토그램
    H.append('<h2>놓친 개체 크기 분포</h2><table border="1" cellpadding="6" '
             'style="border-collapse:collapse;background:#fff">'
             '<tr><th>크기 구간</th><th>놓친 개체</th></tr>')
    hist = Counter(r["size_bin"] for r in missed_all["finetuned"])
    for k in sorted(hist):
        H.append(f'<tr><td>{k}</td><td>{hist[k]}</td></tr>')
    H.append('</table>')

    (out_dir / "eval_cases.html").write_text("\n".join(H), encoding="utf-8")

    # 마크다운 요약도 함께
    M = ["# 사례 점검 요약", ""]
    for title, key, clips in groups:
        M.append(f"## {title} — {len(clips)}건")
        for c in clips:
            m = clip_meta[c]
            M.append(f"- `{c}` {m['site']} · {m['category']} · {m['day_night']} · "
                     f"GT {m['gt_boxes']}박스 · recall {cr.get(c, float('nan')):.3f} · "
                     f"최대conf {cmax.get(c, 0.0):.3f}")
        M.append("")
    (out_dir / "eval_cases.md").write_text("\n".join(M), encoding="utf-8")
    print(f"[eval] 사례 점검 → {out_dir/'eval_cases.html'}")
# --------------------------------------------------------------------------- #
# 외부 모델 예측 로더 — 어떤 모델이든 같은 잣대로 잰다
# --------------------------------------------------------------------------- #
def load_external_csv(fp: Path, stems: list[str], frame_offset: int = 1,
                      coord: str = "xywh", conf_col: str = "박스신뢰도"):
    """외부 모델 결과 CSV → {stem: (xyxy, conf)}

    필요한 컬럼 (한글/영문 모두 인식):
      영상파일 | video      : 확장자 포함/미포함 모두 허용
      프레임번호 | frame     : 0-based 기본 (frame_offset 으로 조정)
      x, y, w, h            : coord='xywh'(좌상단+크기) 또는 'xyxy'
      박스신뢰도 | conf | score

    ⚠️ **박스가 없는 프레임의 행이 없어도 된다.** 없으면 '검출 0'으로 처리한다.
       단 그 모델이 그 프레임에 실제로 구동되었는지는 CSV로 알 수 없으므로,
       구동 범위를 반드시 별도로 확인해야 한다(미실행을 미탐으로 세면 부당하다).
    """
    A = {"영상파일": "video", "video": "video", "video_file": "video",
         "프레임번호": "frame", "frame": "frame", "frame_id": "frame",
         "박스신뢰도": "conf", "conf": "conf", "score": "conf", "confidence": "conf",
         "종_영문": "species", "species": "species"}
    by_key = defaultdict(list)
    with open(fp, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            g = {A.get(k, k): v for k, v in r.items()}
            if conf_col in r:
                g["conf"] = r[conf_col]
            clip = str(g["video"]).rsplit(".", 1)[0]
            k = int(float(g["frame"])) + frame_offset
            x, y, a, b = (float(g[q]) for q in ("x", "y", "w", "h"))
            box = [x, y, x + a, y + b] if coord == "xywh" else [x, y, a, b]
            by_key[(clip, k)].append((box, float(g["conf"])))

    out, hit = {}, 0
    for st in stems:
        key = (_clip_of(st), _k_of(st))
        rows = by_key.get(key)
        if rows:
            hit += 1
            out[st] = (np.array([r[0] for r in rows], float),
                       np.array([r[1] for r in rows], float))
        else:
            out[st] = (np.zeros((0, 4)), np.zeros((0,)))
    print(f"    [external] CSV 행 {sum(len(v) for v in by_key.values())} / "
          f"매칭 프레임 {hit}/{len(stems)}")
    if hit == 0:
        print("    ⚠️ 매칭 0 — clip 이름 규약이나 --external-frame-offset 을 확인하세요.")
    return out


# --------------------------------------------------------------------------- #
# 지표 계산 헬퍼
# --------------------------------------------------------------------------- #
def ap50(preds_flat, n_gt):
    """PR 곡선 아래 면적 (COCO 101-point 보간)."""
    if not preds_flat or n_gt == 0:
        return float("nan")
    srt = sorted(preds_flat, key=lambda x: -x[0])
    tp = fp = 0
    rec, pre = [], []
    for _, is_tp in srt:
        tp += int(is_tp); fp += int(not is_tp)
        rec.append(tp / n_gt); pre.append(tp / (tp + fp))
    pre = np.maximum.accumulate(pre[::-1])[::-1]          # 단조 감소 보정
    grid = np.linspace(0, 1, 101)
    return float(np.mean(np.interp(grid, rec, pre, left=pre[0], right=0.0)))


def prf(tp, fp, fn, tn=None):
    r = tp / (tp + fn) if tp + fn else float("nan")
    p = tp / (tp + fp) if tp + fp else float("nan")
    f = 2 * r * p / (r + p) if (r + p) else float("nan")
    out = dict(tp=tp, fp=fp, fn=fn, recall=round(r, 4), precision=round(p, 4), f1=round(f, 4))
    if tn is not None:
        sp = tn / (tn + fp) if tn + fp else float("nan")
        out.update(tn=tn, specificity=round(sp, 4),
                   balanced_acc=round((r + sp) / 2, 4) if r == r and sp == sp else float("nan"))
    return out


def pct(vals, ps=(1, 5, 10, 25, 50)):
    if not vals:
        return {f"p{p}": float("nan") for p in ps}
    v = sorted(vals)
    return {f"p{p}": round(float(v[min(len(v) - 1, int(len(v) * p / 100))]), 4) for p in ps}


def draw_case(img_path, gts, preds, confs, thr, W0=1920, H0=1080, width=620):
    """GT(초록) + 예측(빨강)을 그려 base64 JPEG 로."""
    im = cv2.imread(str(img_path))
    if im is None:
        return ""
    sx, sy = im.shape[1] / W0, im.shape[0] / H0
    for b in gts:
        cv2.rectangle(im, (int(b[0] * sx), int(b[1] * sy)),
                      (int(b[2] * sx), int(b[3] * sy)), (0, 220, 0), 2)
    for b, c in zip(preds, confs):
        if c < thr:
            continue
        cv2.rectangle(im, (int(b[0] * sx), int(b[1] * sy)),
                      (int(b[2] * sx), int(b[3] * sy)), (0, 0, 255), 2)
        cv2.putText(im, f"{c:.2f}", (int(b[0] * sx), max(16, int(b[1] * sy) - 4)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1)
    h = int(im.shape[0] * width / im.shape[1])
    ok, buf = cv2.imencode(".jpg", cv2.resize(im, (width, h)), [cv2.IMWRITE_JPEG_QUALITY, 72])
    return base64.b64encode(buf).decode() if ok else ""


# --------------------------------------------------------------------------- #
def recommend_thresholds(video_rows, box_rows, model, targets=(1.0, 0.99, 0.98, 0.95)):
    """★ 운영 임계값 추천.

    이 프로젝트의 제약은 "영상 단위 recall 을 지키면서 빈영상을 최대한 거른다" 이다.
    recall 은 최적화 대상이 아니라 **제약조건**이므로, 목표 recall 마다
    그것을 만족하는 **가장 높은 conf**(= 빈영상을 가장 많이 거르는 지점)를 찾는다.
    """
    rows = sorted([r for r in video_rows if r["model"] == model], key=lambda r: r["conf"])
    box = {r["conf"]: r for r in box_rows if r["model"] == model}
    out = []
    for t in targets:
        ok = [r for r in rows if r["recall"] == r["recall"] and r["recall"] >= t]
        if not ok:
            out.append(dict(model=model, target_video_recall=t, feasible=False,
                            conf=float("nan"), video_recall=float("nan"),
                            empty_filter_rate=float("nan"), review_load=float("nan"),
                            box_recall=float("nan"), note="이 recall 을 만족하는 conf 없음"))
            continue
        best = max(ok, key=lambda r: r["conf"])       # 조건을 만족하는 가장 높은 임계값
        b = box.get(best["conf"], {})
        out.append(dict(model=model, target_video_recall=t, feasible=True,
                        conf=best["conf"], video_recall=best["recall"],
                        empty_filter_rate=best["empty_filter_rate"],
                        review_load=best["review_load"],
                        box_recall=b.get("recall", float("nan")),
                        box_precision=b.get("precision", float("nan")),
                        note=""))
    return out


# --------------------------------------------------------------------------- #
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--weights", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--split", default="test", choices=["test", "val", "train"])
    ap.add_argument("--no-negatives", action="store_true")
    ap.add_argument("--no-cache", action="store_true", help="추론 캐시를 쓰지 않는다")
    ap.add_argument("--skip-frame-map", action="store_true", help="프레임 mAP 생략(4분 절약)")
    ap.add_argument("--no-cases", action="store_true", help="사례 점검 HTML 생략")
    ap.add_argument("--exclude-sources", nargs="*", default=None,
                    help="이 소스의 프레임을 평가에서 제외한다 (예: boxes_csv). "
                         "학습 데이터는 그대로 두고 **평가만** 걸러낼 때 쓴다.")
    ap.add_argument("--external-csv", default=None,
                    help="외부 모델 결과 CSV. 우리 모델과 동일한 지표로 채점한다")
    ap.add_argument("--external-name", default="external")
    ap.add_argument("--external-frame-offset", type=int, default=1,
                    help="CSV 프레임번호 → 1fps 격자 k 변환값 (0-based면 1)")
    ap.add_argument("--external-coord", default="xywh", choices=["xywh", "xyxy"])
    ap.add_argument("--external-only", action="store_true",
                    help="우리 모델 추론을 건너뛰고 외부 CSV만 채점(GPU 불필요)")
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    R, P, E = cfg["run"], cfg["paths"], cfg["eval"]
    fold = R["fold"]
    set_seed(R["seed"], R["deterministic"])
    iou_thr = float(E.get("iou_thr", 0.5))
    edges = list(E.get("size_bins", [32, 64, 96, 192]))
    op = float(cfg["infer"]["conf"])
    sweep = sorted(set([float(x) for x in E["conf_sweep"]] + [op]))

    ds = Path(P["scratch"]) / "dataset" / f"{R['name']}_{fold}"
    img_dir, lab_dir = ds / "images" / args.split, ds / "labels" / args.split
    pos_imgs = sorted(p for p in img_dir.iterdir()
                      if p.suffix.lower() in {".jpg", ".jpeg", ".png"} and "__aug" not in p.name)
    # ★ 평가 전용 소스 필터 (2026-08-08)
    #   boxes_csv 는 GT 정렬이 어긋난 것이 육안으로 확인됐다(§9-E). 테스트 GT 의 85% 를
    #   차지해 지표를 크게 왜곡한다. 학습은 그대로 두고 평가에서만 뺄 수 있어야 한다.
    ex_src = set(args.exclude_sources or E.get("exclude_sources") or [])
    if ex_src:
        before = len(pos_imgs)
        pos_imgs = [p for p in pos_imgs if _source_of(p.stem) not in ex_src]
        print(f"[eval] 소스 제외 {sorted(ex_src)}: 프레임 {before} → {len(pos_imgs)}")
        if not pos_imgs:
            raise SystemExit("모든 프레임이 제외됐습니다. --exclude-sources 를 확인하세요.")
    if not pos_imgs:
        raise SystemExit(f"{img_dir} 가 비어 있습니다.")

    manifest = json.loads((ds / "split_manifest.json").read_text(encoding="utf-8"))
    test_sites = sorted({manifest["clip_site"][c] for c in manifest["clips"][args.split]})
    coco = json.loads(resolve(P["data_root"], P["coco_json"]).read_text(encoding="utf-8"))
    meta_by_clip = {}
    for im in coco["images"]:
        meta_by_clip.setdefault(im["clip"], im)
    man_rows = list(csv.DictReader(
        resolve(P["data_root"], P["manifest_csv"]).open(encoding="utf-8-sig")))
    man = {r["File_Name"].rsplit(".", 1)[0]: r for r in man_rows}

    # ---- GT ------------------------------------------------------------------
    gt_by_img: dict[str, np.ndarray] = {}
    clip_frames = defaultdict(list)
    for p in pos_imgs:
        lp = lab_dir / (p.stem + ".txt")
        rows = [ln.split() for ln in lp.read_text(encoding="utf-8").split("\n")
                if ln.strip()] if lp.exists() else []
        m = meta_by_clip.get(_clip_of(p.stem), {})
        Wi, Hi = m.get("width", 1920), m.get("height", 1080)
        if rows:
            a = np.array([[float(x) for x in r[1:]] for r in rows])
            xy = np.stack([(a[:, 0] - a[:, 2] / 2) * Wi, (a[:, 1] - a[:, 3] / 2) * Hi,
                           (a[:, 0] + a[:, 2] / 2) * Wi, (a[:, 1] + a[:, 3] / 2) * Hi], 1)
        else:
            xy = np.zeros((0, 4))
        gt_by_img[p.stem] = xy
        clip_frames[_clip_of(p.stem)].append(p.stem)

    img_path = {p.stem: p for p in pos_imgs}
    clip_meta = {}
    for c, stems in clip_frames.items():
        m = meta_by_clip.get(c, {})
        r = man.get(c, {})
        nb = sum(len(gt_by_img[s]) for s in stems)
        clip_meta[c] = dict(site=manifest["clip_site"].get(c, m.get("site", "?")),
                            day_night=m.get("day_night", "?"), source=_source_of(stems[0]),
                            category=r.get("Category", "미상"),
                            manifest_count=r.get("Count", ""),
                            gt_boxes=nb, has_gt_box=nb > 0, kind="annotated",
                            n_boxes_bin=("0" if nb == 0 else "1" if nb <= 1 else "2-9"
                                         if nb <= 9 else "10-29" if nb <= 29 else "30+"))
    n_gt_total = sum(len(v) for v in gt_by_img.values())
    n_zero = sum(1 for m in clip_meta.values() if not m["has_gt_box"])
    print(f"[eval] 어노테이션: 클립 {len(clip_frames)} / 프레임 {len(pos_imgs)} / "
          f"GT 박스 {n_gt_total}")
    if n_zero:
        print(f"       ℹ️ GT 0박스 클립 {n_zero}개는 영상 지표에서 제외 (누락 의심 → gt_audit)")

    # ---- 빈 영상 --------------------------------------------------------------
    neg_imgs: list[Path] = []
    neg_cfg = E.get("negatives", {}) or {}
    if neg_cfg.get("enabled", True) and not args.no_negatives:
        froot = resolve(P["data_root"], P["frames_dir"])
        want = set(neg_cfg.get("sites") or test_sites)
        gold = set(meta_by_clip)
        cand = [r for r in man_rows if r["is_animal"] == "0" and r["Folder"] in want
                and r["File_Name"].rsplit(".", 1)[0] not in gold]
        lim = int(neg_cfg.get("max_videos", 0) or 0)
        if lim:
            cand = cand[:lim]
        found = dup = 0
        for r in cand:
            c = r["File_Name"].rsplit(".", 1)[0]
            if c in clip_meta:
                dup += 1
                continue
            d = froot / r["Folder"] / c
            fs = sorted(d.glob("*.jpg")) if d.exists() else []
            if not fs:
                continue
            found += 1
            clip_meta[c] = dict(site=r["Folder"], day_night=r["DayNight"], source="empty_video",
                                category=r["Category"], manifest_count=r.get("Count", "0"),
                                gt_boxes=0, has_gt_box=False, kind="empty", n_boxes_bin="0")
            for f in fs:
                neg_imgs.append(f)
                gt_by_img[f.stem] = np.zeros((0, 4))
                clip_frames[c].append(f.stem)
                img_path[f.stem] = f
        print(f"[eval] 빈 영상: 대상 {len(cand)}편 / 프레임 확보 {found}편 / "
              f"프레임 {len(neg_imgs)} / 사이트 {sorted(want)}")
        if found < len(cand) - dup:
            print(f"       ⚠️ {len(cand)-dup-found}편 프레임 없음 → extract_frames "
                  f"--mode eval_negatives --sites {' '.join(sorted(want))}")
    all_imgs = pos_imgs + neg_imgs

    # ---- 추론 -------------------------------------------------------------------
    # ★ --external-only 는 GPU도 ultralytics도 필요 없다(예측 CSV만 채점).
    #   그 경우 import 자체를 건너뛰어 노트북/로컬 어디서나 돌아가게 한다.
    Cls = None
    if not args.external_only:
        from ultralytics import RTDETR, YOLO
        Cls = RTDETR if cfg["model"]["family"].lower() == "rtdetr" else YOLO
    imgsz, max_det = cfg["train"]["imgsz"], cfg["val"]["max_det"]
    cc = E.get("cache", {}) or {}
    conf_floor, flush_every = float(cc.get("conf_floor", 0.005)), int(cc.get("flush_every", 500))
    out_dir = resolve(P["output_root"], f"eval/{R['name']}/{fold}")
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = None if args.no_cache else out_dir / "_pred_cache"
    if cache_dir:
        cache_dir.mkdir(parents=True, exist_ok=True)
        print(f"[eval] 추론 캐시: {cache_dir} (중단해도 이어서 진행, {flush_every}장마다 저장)")

    variants, pre_path = {}, None
    if args.external_only:
        print("[eval] --external-only: 우리 모델 추론을 건너뜁니다 (GPU 불필요)")
    else:
        print(f"[eval] 파인튜닝 추론 ({len(all_imgs)}장)...")
        P_ft = predict_all(args.weights, all_imgs, imgsz, max_det, Cls,
                           cache_dir / f"ft_{cache_tag(args.weights, imgsz)}.npz" if cache_dir else None,
                           flush_every=flush_every, conf_floor=conf_floor)
        variants["finetuned"] = P_ft
        if E.get("union_with_pretrained"):
            pre_path = str(resolve_weights(E["pretrained_for_union"],
                                           resolve(P["data_root"], P["weights_cache"])))
            print(f"[eval] 사전학습 MDv6 추론 ({len(all_imgs)}장)...")
            P_pre = predict_all(pre_path, all_imgs, imgsz, max_det, Cls,
                                cache_dir / f"pre_{cache_tag(pre_path, imgsz)}.npz" if cache_dir else None,
                                flush_every=flush_every, conf_floor=conf_floor)
            variants["pretrained"] = P_pre
            variants["union"] = {}
            for k in P_ft:
                b, c = nms_merge(np.concatenate([P_ft[k][0], P_pre[k][0]], 0),
                                 np.concatenate([P_ft[k][1], P_pre[k][1]], 0))
                variants["union"][k] = (b, c, np.zeros(len(c), int))

    # ★ animal 클래스만 남긴다 (nc=3 학습). 사람·차량은 따로 센다.
    keep_ids = E.get("animal_class_ids", [0])
    nonanimal = {n: count_nonanimal(v, keep_ids, op) for n, v in variants.items()}
    variants = {n: filter_class(v, keep_ids) for n, v in variants.items()}
    if any(nonanimal.values()):
        print(f"[eval] 사람·차량 검출(별도 집계, conf≥{op}): {nonanimal}")

    if args.external_csv:
        print(f"[eval] 외부 모델 결과 로드: {args.external_csv}")
        ext = load_external_csv(Path(args.external_csv), list(gt_by_img),
                                args.external_frame_offset, args.external_coord)
        # 외부 CSV 는 이미 animal 만 담겨 있다고 본다 → 클래스 0으로 통일
        variants[args.external_name] = {k: (v[0], v[1], np.zeros(len(v[1]), int))
                                        for k, v in ext.items()}

    empt = [c for c, m in clip_meta.items() if m["kind"] == "empty"]
    scored_clips = [c for c, m in clip_meta.items() if m["kind"] == "empty" or m["has_gt_box"]]
    cats = sorted({clip_meta[c]["category"] for c in scored_clips})

    box_rows, frame_rows, video_rows, macro_rows = [], [], [], []
    break_rows, cat_rows, margin_rows, op_rows = [], [], [], []
    missed_all, clip_recall_all, cmax_all = {}, {}, {}

    # ---- 모델별 계산 --------------------------------------------------------------
    for name, PRED in variants.items():
        preds_flat, gt_recs, ious = [], [], []
        cmax = defaultdict(float)
        frame_stat = {conf: [0, 0, 0, 0] for conf in sweep}     # tp fn fp tn
        per_clip = defaultdict(lambda: [0, 0])                  # n_gt, hit@op

        for stem, gts in gt_by_img.items():
            v = PRED.get(stem, (np.zeros((0, 4)), np.zeros((0,)), np.zeros((0,), int)))
            pb, pc = v[0], v[1]
            c = _clip_of(stem)
            if len(pc):
                cmax[c] = max(cmax[c], float(pc.max()))
            rec, gconf, giou = match_boxes((pb, pc), gts, iou_thr)
            preds_flat.extend([(r[0], r[1]) for r in rec])
            ious.extend([r[2] for r in rec if r[1]])
            has_gt = len(gts) > 0
            mx = float(pc.max()) if len(pc) else 0.0
            for conf in sweep:
                s = frame_stat[conf]
                pred = mx >= conf
                s[0 if (has_gt and pred) else 1 if has_gt else 2 if pred else 3] += 1
            per_clip[c][0] += len(gts)
            per_clip[c][1] += int((gconf >= op).sum())
            for j in range(len(gts)):
                x0, y0, x1, y1 = gts[j]
                gt_recs.append(dict(clip=c, stem=stem, k=_k_of(stem),
                                    bbox=[round(float(v), 1) for v in gts[j]],
                                    size_bin=size_bin(x1 - x0, y1 - y0, edges),
                                    day_night=clip_meta[c]["day_night"],
                                    site=clip_meta[c]["site"],
                                    source=clip_meta[c]["source"],
                                    category=clip_meta[c]["category"],
                                    n_boxes_bin=clip_meta[c]["n_boxes_bin"],
                                    matched_conf=round(float(gconf[j]), 4),
                                    matched_iou=round(float(giou[j]), 3)))
        cmax_all[name] = dict(cmax)
        n_gt = len(gt_recs)

        # 박스 micro
        for conf in sweep:
            tp = sum(1 for c_, t in preds_flat if c_ >= conf and t)
            fp = sum(1 for c_, t in preds_flat if c_ >= conf and not t)
            box_rows.append(dict(model=name, conf=conf, n_gt=n_gt, **prf(tp, fp, n_gt - tp),
                                 mean_iou_tp=round(float(np.mean(ious)), 3) if ious else 0.0,
                                 AP50=round(ap50(preds_flat, n_gt), 4)))
        # 박스 macro (클립 평균) — 밀집 클립이 지표를 지배하지 않도록
        cr = {c: v[1] / v[0] for c, v in per_clip.items() if v[0] > 0}
        clip_recall_all[name] = cr
        vals = list(cr.values())
        macro_rows.append(dict(model=name, conf=op, n_clips=len(vals),
                               macro_recall=round(float(np.mean(vals)), 4) if vals else float("nan"),
                               median_recall=round(float(np.median(vals)), 4) if vals else float("nan"),
                               **{k: v for k, v in pct(vals, (5, 10, 25)).items()},
                               n_clip_recall0=sum(1 for v in vals if v == 0),
                               boxes_in_recall0=sum(per_clip[c][0] for c in cr if cr[c] == 0)))
        # 프레임
        for conf in sweep:
            tp, fn, fp, tn = frame_stat[conf]
            frame_rows.append(dict(model=name, conf=conf, **prf(tp, fp, fn, tn)))
        # 영상
        for conf in sweep:
            tp = fp = fn = tn = 0
            for c in scored_clips:
                pred = cmax.get(c, 0.0) >= conf
                pos = clip_meta[c]["kind"] == "annotated"
                if pos and pred: tp += 1
                elif pos: fn += 1
                elif pred: fp += 1
                else: tn += 1
            n = tp + fp + fn + tn
            video_rows.append(dict(model=name, conf=conf, **prf(tp, fp, fn, tn),
                                   empty_filter_rate=round(tn / (tn + fp), 4) if tn + fp else float("nan"),
                                   review_load=round((tp + fp) / n, 4) if n else float("nan")))
        # 영상 마진 — recall 이 포화될 때 유일한 판별력
        posc = [c for c in scored_clips if clip_meta[c]["kind"] == "annotated"]
        mv = [cmax.get(c, 0.0) for c in posc]
        margin_rows.append(dict(model=name, n_positive=len(mv), **pct(mv),
                                min=round(min(mv), 4) if mv else float("nan"),
                                n_below_op=sum(1 for v in mv if v < op),
                                max_conf_keeping_recall1=round(min(mv), 4) if mv else float("nan")))
        # 분해
        for dim in ["size_bin", "day_night", "site", "source", "n_boxes_bin", "category"]:
            g = defaultdict(list)
            for r in gt_recs:
                g[r[dim]].append(r)
            for val, rs in sorted(g.items(), key=lambda x: str(x[0])):
                hit = [r for r in rs if r["matched_conf"] >= op]
                sub = defaultdict(lambda: [0, 0])
                for r in rs:
                    sub[r["clip"]][0] += 1
                    sub[r["clip"]][1] += int(r["matched_conf"] >= op)
                mac = [v[1] / v[0] for v in sub.values() if v[0]]
                break_rows.append(dict(model=name, dim=dim, value=val, conf=op,
                                       n_gt=len(rs), n_clips=len(sub), detected=len(hit),
                                       missed=len(rs) - len(hit),
                                       recall_micro=round(len(hit) / len(rs), 4),
                                       recall_macro=round(float(np.mean(mac)), 4) if mac else float("nan"),
                                       mean_iou=round(float(np.mean([r["matched_iou"] for r in hit])), 3)
                                       if hit else 0.0))
        # 종별(카테고리) — 데이터 불균형 정면 대응
        for cat in cats:
            cl = [c for c in scored_clips if clip_meta[c]["category"] == cat]
            pos_cl = [c for c in cl if clip_meta[c]["kind"] == "annotated"]
            rs = [r for r in gt_recs if r["category"] == cat]
            hit = [r for r in rs if r["matched_conf"] >= op]
            mac = [cr[c] for c in cl if c in cr]
            det = sum(1 for c in pos_cl if cmax.get(c, 0.0) >= op)
            neg_cl = [c for c in cl if clip_meta[c]["kind"] == "empty"]
            filt = sum(1 for c in neg_cl if cmax.get(c, 0.0) < op)
            cat_rows.append(dict(
                model=name, category=cat, n_clips=len(cl), n_positive_clips=len(pos_cl),
                n_empty_clips=len(neg_cl),
                video_recall=round(det / len(pos_cl), 4) if pos_cl else float("nan"),
                empty_filter_rate=round(filt / len(neg_cl), 4) if neg_cl else float("nan"),
                n_gt_boxes=len(rs),
                box_recall_micro=round(len(hit) / len(rs), 4) if rs else float("nan"),
                box_recall_macro=round(float(np.mean(mac)), 4) if mac else float("nan"),
                # 양성 클립 5편 미만이면 통계로 다루지 않는다 — 사례 점검 대상
                statistically_valid=(len(pos_cl) >= 5)))
        # 목표 recall별 운영점
        srt = sorted([r["matched_conf"] for r in gt_recs], reverse=True)
        # ⚠️ 목표 recall이 conf 0에서도 달성 불가하면 min_conf 를 0.0 이 아니라
        #    'unreachable' 로 표기한다. 0.0 은 "임계값을 0으로 내리면 된다"로 오독된다.
        for target in E.get("target_recalls", [0.90, 0.95, 0.99, 1.0]):
            need = int(math.ceil(float(target) * n_gt))
            # 매칭된 GT(conf>0)만 도달 가능하다. 아예 매칭 안 된 GT는 임계값을 아무리
            # 내려도 못 찾는다 → 목표 recall 자체가 달성 불가.
            n_reach = sum(1 for v in srt if v > 0)
            reachable = need <= n_reach
            thr = float(srt[need - 1]) if reachable else 0.0
            tp = sum(1 for c_, t in preds_flat if c_ >= thr and t)
            fp = sum(1 for c_, t in preds_flat if c_ >= thr and not t)
            flg = {c for c, v in cmax.items() if v >= thr}
            rm = sum(1 for c in empt if c not in flg)
            op_rows.append(dict(model=name, target_box_recall=target,
                                reachable=reachable,
                                max_reachable_recall=round(n_reach / n_gt, 4) if n_gt else 0.0,
                                min_conf=(round(thr, 4) if reachable else "달성불가"),
                                achieved_recall=round(tp / n_gt, 4) if n_gt else float("nan"),
                                box_precision=round(tp / (tp + fp), 4) if tp + fp else float("nan"),
                                empty_videos=len(empt), empty_filtered=rm,
                                empty_filter_rate=round(rm / len(empt), 4) if empt else float("nan"),
                                review_load=round(sum(1 for c in scored_clips if c in flg)
                                                  / max(1, len(scored_clips)), 4)))
        missed_all[name] = sorted([r for r in gt_recs if r["matched_conf"] < op],
                                  key=lambda r: (r["bbox"][2] - r["bbox"][0]))

    # 빈 영상 상세
    empty_rows = []
    for c in empt:
        row = dict(clip=c, site=clip_meta[c]["site"], day_night=clip_meta[c]["day_night"],
                   n_frames=len(clip_frames[c]))
        for name in variants:
            row[f"maxconf_{name}"] = round(cmax_all[name].get(c, 0.0), 4)
            row[f"filtered_{name}"] = cmax_all[name].get(c, 0.0) < op
        empty_rows.append(row)
    empty_rows.sort(key=lambda r: -r.get("maxconf_finetuned", 0))

    # 클립별 상세
    clip_rows = []
    for c in scored_clips:
        m = clip_meta[c]
        row = dict(clip=c, kind=m["kind"], site=m["site"], day_night=m["day_night"],
                   source=m["source"], category=m["category"],
                   manifest_count=m["manifest_count"], gt_boxes=m["gt_boxes"],
                   n_frames=len(clip_frames[c]))
        for name in variants:
            row[f"maxconf_{name}"] = round(cmax_all[name].get(c, 0.0), 4)
            row[f"box_recall_{name}"] = round(clip_recall_all[name].get(c, float("nan")), 4)
        clip_rows.append(row)
    clip_rows.sort(key=lambda r: (r.get("box_recall_finetuned", 9), -r["gt_boxes"]))

    # ---- 프레임 mAP (참고) --------------------------------------------------------
    frame_map = {}
    for name, wp in [("finetuned", None if args.external_only else args.weights),
                     ("pretrained", pre_path)]:
        if not wp or args.skip_frame_map:
            continue
        try:
            v = Cls(wp).val(data=str(ds / "data.yaml"), split=args.split, imgsz=imgsz,
                            conf=cfg["val"]["conf"], max_det=max_det, plots=False, verbose=False)
            frame_map[name] = {"mAP50": round(float(v.box.map50), 4),
                               "mAP50_95": round(float(v.box.map), 4)}
        except Exception as e:
            print(f"[eval] {name} 프레임 mAP 실패(무시): {e}")

    # ---- 저장 ---------------------------------------------------------------------
    def dump(rows, fn):
        if rows:
            with open(out_dir / fn, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0]))
                w.writeheader(); w.writerows(rows)

    dump(box_rows, "eval_box.csv"); dump(macro_rows, "eval_box_macro.csv")
    dump(frame_rows, "eval_frame.csv"); dump(video_rows, "eval_video.csv")
    dump(margin_rows, "eval_video_margin.csv"); dump(break_rows, "eval_breakdown.csv")
    dump(cat_rows, "eval_category.csv"); dump(op_rows, "eval_operating.csv")
    dump(empty_rows, "eval_empty.csv"); dump(clip_rows, "eval_clip_detail.csv")

    # ★ 운영 임계값 추천
    thr_rows = []
    for name in variants:
        thr_rows += recommend_thresholds(video_rows, box_rows, name,
                                         tuple(E.get("target_video_recalls",
                                                     [1.0, 0.99, 0.98, 0.95])))
    dump(thr_rows, "eval_threshold.csv")
    (out_dir / "missed_boxes.json").write_text(
        json.dumps({k: v[: int(E["case_review"]["max_dump"])] for k, v in missed_all.items()},
                   indent=2, ensure_ascii=False), encoding="utf-8")

    # ---- 요약 ---------------------------------------------------------------------
    def at_op(rows, name):
        return next(r for r in rows if r["model"] == name and abs(r["conf"] - op) < 1e-9)

    L = [f"# 평가 요약 — {R['name']} / {fold} / split={args.split}", "",
         f"- 어노테이션 클립 {len(clip_frames)-len(empt)} (GT 0박스 {n_zero} 제외) / "
         f"빈 영상 {len(empt)}",
         f"- GT 박스 {n_gt_total} / IoU {iou_thr} / 운영 conf {op}", "",
         "## ① 영상 단위 — 산출물이자 검토예산 (1차)",
         "| model | recall | 빈영상 제거율 | precision | 검토부담 | 균형정확도 |",
         "|---|---|---|---|---|---|"]
    for name in variants:
        r = at_op(video_rows, name)
        L.append(f"| {name} | **{r['recall']}** | **{r['empty_filter_rate']}** | "
                 f"{r['precision']} | {r['review_load']} | {r['balanced_acc']} |")
    L += ["", "### 영상 신뢰도 마진 — recall 포화 시 유일한 판별력",
          "| model | 최소 | p1 | p5 | p10 | p50 | 운영conf 미만 |", "|---|---|---|---|---|---|---|"]
    for r in margin_rows:
        L.append(f"| {r['model']} | {r['min']} | {r['p1']} | {r['p5']} | {r['p10']} | "
                 f"{r['p50']} | {r['n_below_op']} |")
    L += ["", "## ② 박스(개체) 단위 — 하류 종분류·개체수에 직결 (2차)",
          "| model | micro recall | macro recall | precision | F1 | AP50 | mIoU | recall 0 클립 |",
          "|---|---|---|---|---|---|---|---|"]
    for name in variants:
        b = at_op(box_rows, name)
        m = next(r for r in macro_rows if r["model"] == name)
        L.append(f"| {name} | **{b['recall']}** | **{m['macro_recall']}** | {b['precision']} | "
                 f"{b['f1']} | {b['AP50']} | {b['mean_iou_tp']} | "
                 f"{m['n_clip_recall0']} ({m['boxes_in_recall0']}박스) |")
    L += ["", "> micro 는 밀집 클립이 지배한다. **macro(클립 평균)를 주 지표로** 보라.", "",
          "## ③ 프레임 단위 — 진단용 (3차)",
          "| model | recall | 특이도 | precision |", "|---|---|---|---|"]
    for name in variants:
        r = at_op(frame_rows, name)
        L.append(f"| {name} | {r['recall']} | {r['specificity']} | {r['precision']} |")
    L += ["", "## ④ 종(카테고리)별 — 데이터 불균형 정면 확인",
          "| model | 카테고리 | 양성클립 | 영상recall | GT박스 | 박스recall(micro/macro) | 통계유효 |",
          "|---|---|---|---|---|---|---|"]
    for r in cat_rows:
        if r["model"] != "finetuned":
            continue
        if r["n_positive_clips"] == 0:                     # 빈영상 전용 카테고리
            L.append(f"| {r['model']} | {r['category']} (음성) | 빈영상 {r['n_empty_clips']} | "
                     f"제거율 {r['empty_filter_rate']} | — | — | — |")
            continue
        L.append(f"| {r['model']} | {r['category']} | {r['n_positive_clips']} | "
                 f"{r['video_recall']} | {r['n_gt_boxes']} | "
                 f"{r['box_recall_micro']} / {r['box_recall_macro']} | "
                 f"{'O' if r['statistically_valid'] else '**X — 사례로 볼 것**'} |")
    L += ["", "## ⑤ 크기별 박스 recall", "| model | 크기 | GT | recall(micro/macro) | mIoU |",
          "|---|---|---|---|---|"]
    for r in break_rows:
        if r["dim"] == "size_bin" and r["model"] == "finetuned":
            L.append(f"| {r['model']} | {r['value']} | {r['n_gt']} | "
                     f"{r['recall_micro']} / {r['recall_macro']} | {r['mean_iou']} |")
    L += ["", "## ★ 운영 임계값 추천 — 영상 recall 을 제약조건으로 두고 빈영상 최대 제거",
          "| model | 목표 영상recall | conf | 실제 recall | 빈영상 제거율 | 검토부담 | 박스recall |",
          "|---|---|---|---|---|---|---|"]
    for r in thr_rows:
        if not r["feasible"]:
            L.append(f"| {r['model']} | {r['target_video_recall']} | — | — | — | — | {r['note']} |")
            continue
        L.append(f"| {r['model']} | {r['target_video_recall']} | **{r['conf']}** | "
                 f"{r['video_recall']} | **{r['empty_filter_rate']}** | "
                 f"{r['review_load']} | {r['box_recall']} |")
    L += ["", "> 검토부담 = 사람이 봐야 하는 영상 비율. 1.0 이면 아무것도 걸러주지 못한다.", "",
          "## ⑥ 목표 박스recall별 운영점",
          "| model | 목표 박스recall | 최소conf | 빈영상 제거율 | 검토부담 |", "|---|---|---|---|---|"]
    for r in op_rows:
        L.append(f"| {r['model']} | {r['target_box_recall']} | {r['min_conf']} | "
                 f"{r['empty_filter_rate']} | {r['review_load']} |")
    L += ["", f"## 프레임 mAP (참고, 4순위)", "", "```",
          json.dumps(frame_map, indent=2, ensure_ascii=False), "```", "",
          "## 이 결과가 주장할 수 없는 것"]
    L += [f"- ⚠️ {g}" for g in E["known_gaps"]]
    (out_dir / "eval_summary.md").write_text("\n".join(L), encoding="utf-8")

    write_run_meta(cfg, out_dir, extra={
        "fold": fold, "weights": args.weights, "split": args.split, "iou_thr": iou_thr,
        "operating_conf": op, "frame_mAP": frame_map, "n_gt_boxes": n_gt_total,
        "n_annotated_clips": len(clip_frames) - len(empt), "n_zero_gt_clips_excluded": n_zero,
        "n_empty_videos": len(empt), "negative_sites": test_sites,
        "categories": cats, "pred_conf_floor": conf_floor,
        "known_gaps": E["known_gaps"], "nonanimal_detections": nonanimal,
        "animal_class_ids": keep_ids})

    # ---- 사례 점검 HTML ------------------------------------------------------------
    if not args.no_cases and "finetuned" in variants:
        build_cases(out_dir, variants, clip_meta, clip_frames, gt_by_img, img_path,
                    clip_recall_all, cmax_all, missed_all, empty_rows, cat_rows, op)

    # ---- 콘솔 -----------------------------------------------------------------------
    print(f"\n{'='*70}\n① 영상 단위 @ conf {op}\n{'='*70}")
    for name in variants:
        r = at_op(video_rows, name)
        print(f"  {name:11} recall {r['recall']:.3f}  빈영상제거율 {r['empty_filter_rate']:.3f}  "
              f"검토부담 {r['review_load']:.3f}")
    for r in margin_rows:
        print(f"  {r['model']:11} 마진: 최소 {r['min']:.3f} / p1 {r['p1']:.3f} / p5 {r['p5']:.3f}")
    print(f"\n{'='*70}\n② 박스 단위 @ conf {op}\n{'='*70}")
    for name in variants:
        b = at_op(box_rows, name); m = next(r for r in macro_rows if r["model"] == name)
        print(f"  {name:11} micro {b['recall']:.3f}  macro {m['macro_recall']:.3f}  "
              f"AP50 {b['AP50']:.3f}  mIoU {b['mean_iou_tp']:.3f}  "
              f"recall0클립 {m['n_clip_recall0']}({m['boxes_in_recall0']}박스)")
    print(f"\n{'='*70}\n④ 종별 (finetuned)\n{'='*70}")
    for r in cat_rows:
        if r["model"] != "finetuned":
            continue
        if r["n_positive_clips"] == 0:
            print(f"  {r['category']:12} (음성) 빈영상 {r['n_empty_clips']:4d}  "
                  f"제거율 {r['empty_filter_rate']}")
            continue
        flag = "" if r["statistically_valid"] else "  ← 표본 부족, 사례로 볼 것"
        print(f"  {r['category']:12} 양성클립 {r['n_positive_clips']:4d}  "
              f"영상recall {r['video_recall']}  박스 {r['n_gt_boxes']:6d}  "
              f"macro {r['box_recall_macro']}{flag}")
    print(f"\n{'='*70}\n★ 운영 임계값 추천\n{'='*70}")
    print(f"{'model':12}{'목표recall':>10}{'conf':>8}{'실제recall':>11}"
          f"{'빈영상제거':>11}{'검토부담':>10}{'박스recall':>11}")
    for r in thr_rows:
        if not r["feasible"]:
            print(f"{r['model']:12}{r['target_video_recall']:>10}{'—':>8}   {r['note']}")
            continue
        print(f"{r['model']:12}{r['target_video_recall']:>10}{r['conf']:>8.2f}"
              f"{r['video_recall']:>11.4f}{r['empty_filter_rate']:>11.4f}"
              f"{r['review_load']:>10.4f}{r['box_recall']:>11.4f}")

    print(f"\n산출물 → {out_dir}\n  ★ eval_summary.md / eval_cases.html 를 먼저 보세요")


if __name__ == "__main__":
    main()
