"""(a) 배경 하드네거티브 수확 → 벡터DB 강화.

흐름: 학습사이트 빈영상(is_animal=0) 프레임에 finetuned MD 추론 → 나온 박스(=전부 오탐)를 크롭
     → DINOv3 임베딩 → KMeans 로 N개 배경 서브타입으로 군집 → 서브타입별 중복제거·상한
     → 기존 벡터DB(dino_emb/label/meta)에 **비파괴로 새 버전(_v2)** 으로 append.

설계 근거(HANDOFF·상담 내역):
  · 배경 FP 분포는 검출기마다 다르다 → **바로 그 finetuned MD** 의 오탐을 써야 한다.
  · 누수 방지: 학습사이트(=fold 의 test 가 아닌 사이트)에서만 수확. test 사이트 제외.
  · 서브타입(background_00..)은 모두 '동물 없음'으로 매핑(label_map). kNN 은 배경 prefix 로 인식.
  · 중복제거: 같은 물웅덩이 연속 프레임을 다 넣으면 처리량만 깎이고 투표만 편향된다.
    → 군집별 centroid 근접 상한으로 대표만 남긴다.

재현성: config·git·환경을 run_meta 로 저장. 경로 하드코딩 금지(--weights, env).

사용:
  python -m camtrap.classify.harvest_bg --config configs/exp/bg_binary_v1.yaml \
      --weights <finetuned MD best.pt> --set run.fold=fold_A
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from camtrap.classify.crops import CropSpec
from camtrap.classify.dino_knn import _l2norm, load_vector_db
from camtrap.classify.embedding import build_embedder, embed_stream_cached
from camtrap.data.crop_sources import (
    camouflage_clips, iter_md_fp_crops, load_manifest_rows, train_test_sites)
from camtrap.utils.common import load_config, resolve, set_seed, write_run_meta


def _kmeans_subtypes(embn: np.ndarray, k: int, seed: int):
    """L2정규화 임베딩 → KMeans 라벨. sklearn 있으면 그걸, 없으면 numpy Lloyd 폴백."""
    k = max(1, min(k, len(embn)))
    try:
        from sklearn.cluster import KMeans
        km = KMeans(n_clusters=k, random_state=seed, n_init=10)
        lab = km.fit_predict(embn)
        cent = km.cluster_centers_
    except Exception:
        rng = np.random.default_rng(seed)
        cent = embn[rng.choice(len(embn), k, replace=False)].copy()
        lab = np.zeros(len(embn), int)
        for _ in range(25):
            d = ((embn[:, None, :] - cent[None]) ** 2).sum(-1)
            lab = d.argmin(1)
            for c in range(k):
                m = lab == c
                if m.any():
                    cent[c] = embn[m].mean(0)
    return lab, cent


def _select_per_cluster(embn, lab, cent, max_per: int) -> np.ndarray:
    """군집별 centroid 에 가까운 순으로 max_per 개만 남긴다(대표 선별+중복제거+상한)."""
    keep = []
    for c in range(len(cent)):
        idx = np.where(lab == c)[0]
        if len(idx) == 0:
            continue
        sims = embn[idx] @ cent[c]              # centroid 유사도
        order = idx[np.argsort(-sims)]
        keep.extend(order[:max_per] if max_per > 0 else order)
    return np.array(sorted(keep), dtype=int)


def _save_subtype_gallery(out_dir: Path, meta_keep: list[dict], sub_keep,
                          spec, per: int = 40):
    """서브타입별 대표 크롭을 재크롭해 HTML 갤러리로 저장(직접 눈으로 확인용).

    수확 때 크롭 이미지는 버렸으므로, 저장해 둔 (프레임 path, box) 로 다시 크롭한다.
    표시용 소수(서브타입당 per장)만 base64 임베드 → 파일이 가볍다.
    """
    import base64
    import html as _html
    from collections import defaultdict

    import cv2
    from camtrap.classify.crops import crop_one

    by_sub = defaultdict(list)
    for m, s in zip(meta_keep, sub_keep):
        by_sub[int(s)].append(m)

    blocks = []
    for s in sorted(by_sub):
        thumbs = []
        for m in by_sub[s][:per]:
            img = cv2.imread(m.get("path", ""))
            if img is None:
                continue
            crop = crop_one(img, np.asarray(m["box"], float), spec)
            if crop is None:
                continue
            crop = cv2.resize(crop, (96, 96))
            ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if ok:
                thumbs.append(f"<img src='data:image/jpeg;base64,{base64.b64encode(buf).decode()}'"
                              f" title='{_html.escape(m['clip'])} k={m['k']}'/>")
        blocks.append(f"<h3>background_{s:02d} · {len(by_sub[s])}개 (표시 {len(thumbs)})</h3>"
                      f"<div class='row'>{''.join(thumbs)}</div>")
    doc = ("<!doctype html><meta charset='utf-8'><style>"
           "body{font-family:system-ui,'Malgun Gothic';margin:16px}"
           "img{width:96px;height:96px;margin:2px;border:1px solid #ccc;border-radius:3px}"
           ".row{display:flex;flex-wrap:wrap;margin-bottom:14px}</style>"
           "<h1>수확한 배경 서브타입 갤러리 (exp-002 오탐)</h1>"
           "<p>각 background_NN 은 시각적으로 비슷한 오탐끼리 자동 군집한 것. "
           "동물이 섞여 있으면 그 군집은 오염 — max_per_subtype/n_subtypes 를 조정하거나 제외.</p>"
           + "".join(blocks))
    p = out_dir / "subtypes_gallery.html"
    p.write_text(doc, encoding="utf-8")
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--weights", required=True, help="finetuned MD 가중치(.pt)")
    ap.add_argument("--set", nargs="*", default=[], dest="overrides")
    ap.add_argument("--limit-clips", type=int, default=0, help="테스트용 빈영상 클립 수 제한")
    args = ap.parse_args()

    cfg = load_config(args.config, args.overrides)
    set_seed(int(cfg["run"]["seed"]), bool(cfg["run"].get("deterministic", True)))
    H = cfg.get("harvest", {}) or {}
    fold = cfg["run"]["fold"]
    train_sites, test_sites = train_test_sites(cfg, fold)
    print(f"[harvest] fold={fold} · 학습사이트(수확대상)={train_sites} · 제외(test)={test_sites}")

    data_root = Path(cfg["paths"]["data_root"])
    out_root = Path(cfg["paths"]["output_root"])
    out_dir = out_root / "bg_harvest" / cfg["run"]["name"] / fold
    cache_dir = out_dir / "_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    spec = CropSpec.from_cfg(cfg)
    embedder = build_embedder(cfg)
    manifest = load_manifest_rows(cfg)
    camo = camouflage_clips(cfg, manifest)   # 빈영상엔 위장 없음이지만 규약 통일

    # 1) MD 오탐 크롭 스트림 → 임베딩 (★ 재개형: 중단해도 이어서 임베딩)
    crop_iter = iter_md_fp_crops(cfg, train_sites, args.weights, spec, cache_dir,
                                 camo, limit_clips=args.limit_clips)
    emb, metas = embed_stream_cached(
        embedder, crop_iter, cache_dir, tag="mdfp",
        batch=int(cfg["classifier"]["dino"].get("embed_batch", 32)),
        flush_every=int(H.get("embed_flush_every", 1000)))
    print(f"\n[harvest] 수확한 오탐 크롭(임베딩) {len(emb)}개")
    if len(emb) == 0:
        raise SystemExit("오탐 크롭이 0개입니다. 빈영상 프레임 추출/사이트/가중치를 확인하세요.")

    # 2) KMeans 서브타입 + 군집별 대표 선별(중복제거·상한)
    embn = _l2norm(emb)
    k = int(H.get("n_subtypes", 12))
    lab, cent = _kmeans_subtypes(embn, k, int(cfg["run"]["seed"]))
    keep = _select_per_cluster(embn, lab, cent, int(H.get("max_per_subtype", 300)))
    emb_keep, sub_keep = emb[keep], lab[keep]
    meta_keep = [metas[i] for i in keep]
    uniq, cnt = np.unique(sub_keep, return_counts=True)
    print(f"[harvest] 서브타입 {len(uniq)}개 · 선별 후 {len(keep)}개 "
          f"(군집별 {dict(zip(uniq.tolist(), cnt.tolist()))})")

    # 2-b) 서브타입 갤러리(눈으로 확인) + 선별 레코드 저장
    records = [{"subtype": int(s), "clip": m["clip"], "k": m["k"], "site": m["site"],
                "box": m["box"], "path": m.get("path", ""), "det_conf": m.get("det_conf")}
               for m, s in zip(meta_keep, sub_keep)]
    (out_dir / "harvest_records.json").write_text(
        json.dumps(records, ensure_ascii=False), encoding="utf-8")
    if H.get("save_subtype_gallery", True):
        gpath = _save_subtype_gallery(out_dir, meta_keep, sub_keep, spec,
                                      per=int(H.get("gallery_per_subtype", 40)))
        print(f"[harvest] 서브타입 갤러리: {gpath}  ← Drive 에서 브라우저로 열어 눈으로 확인")

    # 3) 기존 벡터DB 로드 → 새 버전으로 append (비파괴)
    vd = cfg["classifier"]["dino"]
    base_vec, base_lab, base_meta = load_vector_db(
        vd["vector_db"], vd.get("labels_path"), vd.get("meta_path"))
    base_classes = list(base_meta.get("classes") or sorted(set(base_lab)))
    # 서브타입 이름
    sub_names = [f"background_{int(s):02d}" for s in sub_keep]
    for nm in sorted(set(sub_names)):
        if nm not in base_classes:
            base_classes.append(nm)
    name2idx = {c: i for i, c in enumerate(base_classes)}
    base_lab_int = np.array([name2idx[l] if l in name2idx else _idx_of(base_classes, l)
                             for l in base_lab], dtype=np.int64)
    new_lab_int = np.array([name2idx[nm] for nm in sub_names], dtype=np.int64)

    out_emb = np.concatenate([base_vec.astype(np.float32), emb_keep.astype(np.float32)], 0)
    out_lab = np.concatenate([base_lab_int, new_lab_int], 0)
    # 원본 provenance(paths)를 보존해 누수 점검이 계속 되게 한다.
    prov = []
    if vd.get("meta_path") and Path(vd["meta_path"]).exists():
        prov = json.loads(Path(vd["meta_path"]).read_text(encoding="utf-8")).get("paths", [])
    new_prov = [f"HARVEST/{m['site']}/{m['clip']}/k{m['k']}" for m in meta_keep]
    out_meta = {
        "classes": base_classes,
        "model": base_meta.get("db_model") or vd.get("model"),
        "paths": list(prov) + new_prov,
        "harvest_note": {
            "fold": fold, "train_sites": train_sites, "weights": args.weights,
            "n_added": int(len(keep)), "n_subtypes": int(len(uniq)),
            "crop_spec": spec.__dict__,
        },
    }

    # 저장 (dino_emb_v2.npy / dino_label_v2.npy / dino_meta_v2.json — vectordb 폴더 옆에)
    dst_dir = Path(vd["vector_db"]).parent
    ver = H.get("output_suffix", "_v2")
    p_emb = dst_dir / f"dino_emb{ver}.npy"
    p_lab = dst_dir / f"dino_label{ver}.npy"
    p_meta = dst_dir / f"dino_meta{ver}.json"
    np.save(p_emb, out_emb)
    np.save(p_lab, out_lab)
    p_meta.write_text(json.dumps(out_meta, ensure_ascii=False), encoding="utf-8")

    write_run_meta(cfg, out_dir, extra={
        "step": "bg_harvest", "added": int(len(keep)),
        "base_db": base_meta, "out_db": {"emb": str(p_emb), "n": int(len(out_emb))},
        "weights": args.weights})
    print(f"[harvest] 완료 — 벡터DB {len(base_vec)} → {len(out_emb)} "
          f"(배경 {len(keep)}개 추가)")
    print(f"  새 DB: {p_emb}\n         {p_lab}\n         {p_meta}")
    print("  → config.classifier.dino.vector_db/labels_path/meta_path 를 _v2 로 바꿔 쓰세요.")


def _idx_of(classes, label):
    """base_lab 가 이미 이름 문자열이거나 정수일 때 안전하게 인덱스 해석."""
    if label in classes:
        return classes.index(label)
    try:
        return int(label)
    except (ValueError, TypeError):
        classes.append(str(label))
        return len(classes) - 1


if __name__ == "__main__":
    main()
