"""(b) box단위 이진 평가 — "동물 vs 배경"을 실측한다 (박스단위 종 GT 0개여도 가능).

양성 = GT 동물 박스 (test 사이트 골드 클립). 음성 = finetuned MD 가 빈영상(is_animal=0)에서 낸
       박스 = 전부 오탐(배경). 둘 다 test 사이트에서 → 사이트 홀드아웃 유지.

측정: 각 박스에 '동물 점수'(높을수록 동물)를 매기고,
  · AUROC / AP
  · 목표 동물 recall(0.90/0.95/0.99/1.0)별 임계값과 그때의 **배경 제거율(TNR)**
  · 크기 bin·주야·**위장**별 동물 recall (위장 recall 이 핵심 판정)
점수 소스(scorer):
  · knn  : 벡터DB kNN 의 배경 득표율 → animal_score = 1 - bg_share
  · gate : (c) 지도 이진 게이트의 P(animal)

⚠️ 누수: gate/DB 는 test 사이트를 빼고 만든 것이어야 한다(예: 위장(평두메1) 평가는 fold_C 로).

사용:
  python -m camtrap.eval.eval_binary --config <cfg> --weights <MD.pt> \
      --set run.fold=fold_C --scorer knn
  python -m camtrap.eval.eval_binary --config <cfg> --weights <MD.pt> \
      --scorer gate --gate <gate.pt> --set run.fold=fold_C
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

import numpy as np

from camtrap.classify.crops import CropSpec
from camtrap.classify.dino_knn import _l2norm, load_vector_db
from camtrap.classify.embedding import build_embedder, embed_stream_cached
from camtrap.data.crop_sources import (
    camouflage_clips, iter_gt_animal_crops, iter_md_fp_crops, load_manifest_rows,
    train_test_sites)
from camtrap.utils.common import load_config, resolve, set_seed, write_run_meta


def _is_bg_label(lbl: str, bg_labels: set[str]) -> bool:
    l = str(lbl)
    return (l in bg_labels) or l.startswith("background") or l.startswith("bg_")


# --------------------------------------------------------------------------- #
# scorer: 임베딩 → 동물 점수(0~1, 높을수록 동물)
# --------------------------------------------------------------------------- #
def knn_animal_scores(cfg: dict, emb: np.ndarray) -> np.ndarray:
    vd = cfg["classifier"]["dino"]
    vecs, labels, _ = load_vector_db(vd["vector_db"], vd.get("labels_path"), vd.get("meta_path"))
    vecs = _l2norm(vecs)
    lab = np.asarray(labels)
    k = int(cfg["classifier"].get("knn", {}).get("k", 10))
    bg_labels = set(cfg["classifier"].get("knn", {}).get(
        "background_labels", ["background", "heron_reflection"]))
    is_bg = np.array([_is_bg_label(l, bg_labels) for l in lab])
    q = _l2norm(emb)
    scores = np.zeros(len(q), dtype=float)
    for i in range(len(q)):
        sims = vecs @ q[i]
        idx = np.argpartition(-sims, min(k, len(sims) - 1))[:k]
        s = np.clip(sims[idx], 1e-6, None)          # 유사도 가중
        bg_w = s[is_bg[idx]].sum()
        scores[i] = 1.0 - bg_w / (s.sum() + 1e-9)   # 배경 득표율의 여집합
    return scores


def gate_animal_scores(cfg: dict, gate_path: str, emb: np.ndarray) -> np.ndarray:
    from camtrap.classify.binary_gate import BinaryGate
    gate = BinaryGate.load(gate_path)
    return gate.score(emb)


# --------------------------------------------------------------------------- #
def _size_bin(a_sqrt: float, edges: list[int]) -> str:
    lo = 0
    for e in edges:
        if a_sqrt < e:
            return f"{lo:>3}-{e}px"
        lo = e
    return f"{edges[-1]}+px"


def _roc_ap(y: np.ndarray, s: np.ndarray) -> tuple[float, float]:
    """AUROC 와 AP(평균정밀도) — sklearn 있으면 그걸, 없으면 근사."""
    try:
        from sklearn.metrics import average_precision_score, roc_auc_score
        return float(roc_auc_score(y, s)), float(average_precision_score(y, s))
    except Exception:
        order = np.argsort(-s)
        yy = y[order]
        P, N = yy.sum(), (1 - yy).sum()
        if P == 0 or N == 0:
            return float("nan"), float("nan")
        tp = np.cumsum(yy); fp = np.cumsum(1 - yy)
        tpr = tp / P; fpr = fp / N
        auroc = float(np.trapz(tpr, fpr))
        prec = tp / (tp + fp); rec = tpr
        ap = float(np.sum((rec[1:] - rec[:-1]) * prec[1:]))
        return auroc, ap


def _thr_for_recall(y, s, target_recall: float) -> float:
    """동물 recall >= target 을 만족하는 **가장 높은** 임계값(배경을 가장 많이 거르는 점)."""
    pos = s[y == 1]
    if len(pos) == 0:
        return float("nan")
    pos_sorted = np.sort(pos)                 # 오름차순
    # recall = (동물 점수 >= thr 비율). thr 를 pos 의 하위 (1-target) 분위로.
    q = max(0.0, 1.0 - target_recall)
    idx = int(math.floor(q * (len(pos_sorted) - 1)))
    return float(pos_sorted[idx])


def _rates_at(y, s, meta, thr) -> dict:
    pred = s >= thr
    ya = y == 1
    yb = y == 0
    tp = int((pred & ya).sum()); fn = int((~pred & ya).sum())
    tn = int((~pred & yb).sum()); fp = int((pred & yb).sum())
    rec = tp / (tp + fn) if tp + fn else float("nan")       # 동물 recall(TPR)
    rej = tn / (tn + fp) if tn + fp else float("nan")       # 배경 제거율(TNR)
    return {"thr": thr, "animal_recall": rec, "bg_rejection": rej,
            "tp": tp, "fn": fn, "tn": tn, "fp": fp}


def _subgroup_recall(y, s, metas, thr, keyfn) -> dict:
    """동물 박스만 대상으로 subgroup 별 recall."""
    out = {}
    for i in range(len(y)):
        if y[i] != 1:
            continue
        g = keyfn(metas[i])
        d = out.setdefault(g, [0, 0])
        d[1] += 1
        if s[i] >= thr:
            d[0] += 1
    return {g: {"recall": v[0] / v[1] if v[1] else float("nan"), "n": v[1]}
            for g, v in sorted(out.items())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--weights", required=True, help="finetuned MD 가중치(.pt) — 음성(FP) 생성용")
    ap.add_argument("--scorer", choices=["knn", "gate"], default="knn")
    ap.add_argument("--gate", default=None, help="scorer=gate 일 때 게이트 .pt 경로")
    ap.add_argument("--set", nargs="*", default=[], dest="overrides")
    ap.add_argument("--limit-clips", type=int, default=0)
    args = ap.parse_args()

    cfg = load_config(args.config, args.overrides)
    set_seed(int(cfg["run"]["seed"]), bool(cfg["run"].get("deterministic", True)))
    fold = cfg["run"]["fold"]
    _, test_sites = train_test_sites(cfg, fold)
    print(f"[eval_binary] fold={fold} · 평가 사이트(test)={test_sites} · scorer={args.scorer}")

    out_dir = Path(cfg["paths"]["output_root"]) / "eval_binary" / cfg["run"]["name"] / fold
    cache_dir = out_dir / "_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    spec = CropSpec.from_cfg(cfg)
    embedder = build_embedder(cfg)
    manifest = load_manifest_rows(cfg)
    camo = camouflage_clips(cfg, manifest)

    # 양성 = GT 동물박스, 음성 = MD 오탐(빈영상). ★ 재개형 임베딩(중단해도 이어감)
    eb = int(cfg["classifier"]["dino"].get("embed_batch", 32))
    fe = int(cfg.get("eval_binary", {}).get("embed_flush_every", 1000))
    emb_pos, meta_pos = embed_stream_cached(
        embedder, iter_gt_animal_crops(cfg, test_sites, spec, camo),
        cache_dir, tag="eval_pos", batch=eb, flush_every=fe)
    emb_neg, meta_neg = embed_stream_cached(
        embedder, iter_md_fp_crops(cfg, test_sites, args.weights, spec, cache_dir, camo,
                                   limit_clips=args.limit_clips),
        cache_dir, tag="eval_neg", batch=eb, flush_every=fe)
    print(f"\n[eval_binary] 양성(GT 동물박스) {len(emb_pos)} · 음성(MD 오탐) {len(emb_neg)}")
    if len(emb_pos) == 0 or len(emb_neg) == 0:
        raise SystemExit("양성 또는 음성이 0개입니다. 사이트/프레임/가중치를 확인하세요.")

    emb = np.concatenate([emb_pos, emb_neg], 0)
    metas = meta_pos + meta_neg
    y = np.array([1] * len(emb_pos) + [0] * len(emb_neg))

    if args.scorer == "knn":
        s = knn_animal_scores(cfg, emb)
    else:
        if not args.gate:
            raise SystemExit("scorer=gate 는 --gate <gate.pt> 가 필요합니다.")
        s = gate_animal_scores(cfg, args.gate, emb)

    auroc, apv = _roc_ap(y, s)
    edges = list(cfg["eval"].get("size_bins", [32, 64, 96, 192]))
    targets = cfg.get("eval_binary", {}).get("target_recalls", [0.90, 0.95, 0.99, 1.0])

    # 운영점: 목표 recall 별 임계값 + 배경 제거율 + 위장 recall
    rows = []
    camo_n = sum(1 for i, m in enumerate(metas) if y[i] == 1 and m["is_camo"])
    for tr in targets:
        thr = _thr_for_recall(y, s, tr)
        r = _rates_at(y, s, metas, thr)
        camo_rec = _subgroup_recall(y, s, metas, thr, lambda m: "위장" if m["is_camo"] else "일반")
        rows.append({**r, "target_recall": tr,
                     "위장_recall": camo_rec.get("위장", {}).get("recall", float("nan")),
                     "위장_n": camo_rec.get("위장", {}).get("n", 0)})

    # CSV
    with open(out_dir / "eval_binary_operating.csv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)

    # 대표 임계값(목표 0.99)에서의 분해표
    thr99 = _thr_for_recall(y, s, 0.99)
    by_size = _subgroup_recall(y, s, metas, thr99, lambda m: _size_bin(m["area_sqrt"], edges))
    by_dn = _subgroup_recall(y, s, metas, thr99, lambda m: m.get("day_night", "?"))
    by_camo = _subgroup_recall(y, s, metas, thr99, lambda m: "위장" if m["is_camo"] else "일반")

    lines = [f"# box단위 이진 평가 — {cfg['run']['name']}/{fold} (scorer={args.scorer})", "",
             f"- 양성(GT 동물박스) {len(emb_pos)} · 음성(MD 오탐) {len(emb_neg)} · 위장 양성 {camo_n}",
             f"- **AUROC {auroc:.4f} · AP {apv:.4f}**", "",
             "## 목표 동물 recall 별 운영점 (배경 제거율·위장 recall)",
             "| 목표recall | 임계값 | 실동물recall | 배경제거율 | 위장recall(n) |",
             "|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['target_recall']} | {r['thr']:.3f} | {r['animal_recall']:.3f} "
                     f"| {r['bg_rejection']:.3f} | {r['위장_recall']:.3f}({r['위장_n']}) |")
    lines += ["", "## 대표점(목표 recall 0.99) 분해", "",
              "### 크기 bin 별 동물 recall"] + \
             [f"- {g}: {d['recall']:.3f} (n={d['n']})" for g, d in by_size.items()] + \
             ["", "### 주야별 동물 recall"] + \
             [f"- {g}: {d['recall']:.3f} (n={d['n']})" for g, d in by_dn.items()] + \
             ["", "### 위장/일반 동물 recall  ← 핵심 판정"] + \
             [f"- {g}: {d['recall']:.3f} (n={d['n']})" for g, d in by_camo.items()]
    (out_dir / "eval_binary_summary.md").write_text("\n".join(lines), encoding="utf-8")

    write_run_meta(cfg, out_dir, extra={
        "step": "eval_binary", "scorer": args.scorer, "gate": args.gate,
        "n_pos": len(emb_pos), "n_neg": len(emb_neg), "auroc": auroc, "ap": apv,
        "weights": args.weights})
    print(f"[eval_binary] AUROC {auroc:.4f} · AP {apv:.4f}")
    print(f"  위장 recall @목표0.99: {by_camo.get('위장', {}).get('recall', float('nan'))}")
    print(f"  요약: {out_dir/'eval_binary_summary.md'}")


if __name__ == "__main__":
    main()
