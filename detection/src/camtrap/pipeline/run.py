"""STEP3 엔드투엔드: 검출 → 크롭 → 분류 → 클립 집계 → 표준야장 CSV.

설계 제약 반영:
  · 검출 임계값과 분류를 분리한다. 크롭 추출 conf 는 운영점(0.45)보다 낮게(기본 0.10)
    잡아 놓치지 않고, 배경/미학습은 분류기가 거른다(우선순위 1).
  · Colab 세션 끊김 전제: 검출은 evaluate.predict_all 의 .npz 캐시를 재사용하고,
    분류는 **클립 단위 JSON 캐시**로 이어받는다.
  · 검출 평가 자산(evaluate.py)은 건드리지 않고 import 만 한다.
  · 재현성 3종: config·git·환경을 run_meta.json 에 저장(write_run_meta).

사용:
  python -m camtrap.pipeline.run --config configs/exp/pipeline_dino_knn_v1.yaml \
         --weights <exp002 best.pt> --set run.fold=fold_A
  # 외부 결과 채점: classifier.type=external_csv 이면 검출을 건너뛴다.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from camtrap.classify import build_classifier
from camtrap.classify.base import BACKGROUND, UNKNOWN
from camtrap.classify.crops import CropSpec, crop_boxes
from camtrap.label_map import LabelMapper
from camtrap.pipeline.aggregate import Aggregator, BoxPred, ClipResult
from camtrap.pipeline.export import write_details_json, write_standard_csv
from camtrap.utils.common import load_config, resolve, set_seed, write_run_meta


# --------------------------------------------------------------------------- #
# 매니페스트 → 클립 메타 / 테스트 클립 선정 (사이트 홀드아웃)
# --------------------------------------------------------------------------- #
def read_manifest(path: Path) -> dict[str, dict]:
    import csv
    out: dict[str, dict] = {}
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            fn = (row.get("File_Name") or "").strip()
            if not fn:
                continue
            clip = Path(fn).stem
            out[clip] = {
                "site": (row.get("Folder") or "").strip(),
                "category": (row.get("Category") or "").strip(),
                "day_night": (row.get("DayNight") or "").strip(),
                "is_animal": str(row.get("is_animal", "")).strip() in ("1", "True", "true"),
                "count_gt": row.get("Count"),
                "rel_path": (row.get("rel_path") or "").strip(),
            }
    return out


def test_clips_for_fold(cfg: dict, manifest: dict[str, dict]) -> list[str]:
    fold = cfg["run"]["fold"]
    sites = cfg["data"]["split"]["folds"][fold]["test"]
    sites = set(sites)
    return sorted(c for c, m in manifest.items() if m["site"] in sites)


def _frame_key(stem: str) -> int | None:
    """프레임 파일명에서 정렬용 정수 키를 뽑는다. 두 명명 규약을 모두 지원한다.

      gt_grid : {clip}_{k:04d}.jpg      → k (1fps 격자 인덱스)
      policy  : {clip}_t{ms:07d}.jpg     → ms (밀리초 타임스탬프; 5fps head + 1fps tail)
    """
    tail = stem.rsplit("_", 1)[-1] if "_" in stem else ""
    if tail[:1] == "t" and tail[1:].isdigit():
        return int(tail[1:])          # policy: 밀리초
    if tail.isdigit():
        return int(tail)              # gt_grid: 격자 인덱스
    return None


def index_frames_nested(frames_root: Path, sites: list[str]
                        ) -> tuple[dict[str, list[tuple[int, Path]]], dict[str, str]]:
    """프레임을 clip → [(k, path), ...] 로 묶는다 (evaluate.py 와 동일 중첩 구조).

    ★ 저장 구조: frames_root/{사이트}/{클립}/{clip}_*.jpg
      (extract_frames: out_dir = out_root / Folder / clip). gt_grid·policy 둘 다 지원.
    반환: (clip→frames, clip→site). 주어진 test 사이트만 훑는다.
    """
    by_clip: dict[str, list[tuple[int, Path]]] = defaultdict(list)
    clip_site: dict[str, str] = {}
    for site in sites:
        site_dir = frames_root / site
        if not site_dir.is_dir():
            continue
        for clip_dir in sorted(site_dir.iterdir()):
            if not clip_dir.is_dir():
                continue
            for p in sorted(clip_dir.glob("*.jpg")):
                k = _frame_key(p.stem)
                if k is not None:
                    by_clip[clip_dir.name].append((k, p))
            if clip_dir.name in by_clip:
                clip_site[clip_dir.name] = site
    for c in by_clip:
        by_clip[c].sort()
    return by_clip, clip_site


# --------------------------------------------------------------------------- #
# 검출 (evaluate.predict_all 재사용) — 크롭 추출용 낮은 conf
# --------------------------------------------------------------------------- #
def run_detection(weights: str, frame_paths: list[Path], cfg: dict, cache_dir: Path | None):
    from camtrap.eval.evaluate import cache_tag, predict_all  # ultralytics 는 내부에서 로드
    from ultralytics import RTDETR, YOLO
    Cls = RTDETR if cfg["model"]["family"].lower() == "rtdetr" else YOLO
    imgsz = int(cfg["train"]["imgsz"])
    max_det = int(cfg["val"]["max_det"])
    det_conf = float(cfg["pipeline"]["det_conf"])
    fp = (cache_dir / f"det_{cache_tag(weights, imgsz)}.npz") if cache_dir else None
    preds = predict_all(weights, [str(p) for p in frame_paths], imgsz, max_det, Cls,
                        cache_fp=fp, batch=int(cfg["pipeline"].get("det_batch", 8)),
                        flush_every=int(cfg["eval"].get("cache", {}).get("flush_every", 500)),
                        conf_floor=det_conf)
    return preds  # {stem: (xyxy[N,4], conf[N], cls[N])}


# --------------------------------------------------------------------------- #
# 한 클립 처리 → ClipResult (+ 프레임 상세). 클립 캐시로 재개.
# --------------------------------------------------------------------------- #
def _sat_mean(img: np.ndarray) -> float:
    """프레임 채도(HSV S) 평균. 주야 판정용 (프로젝트 확정: sat_mean<15 → Night)."""
    return float(cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[:, :, 1].mean())


def process_clip(clip: str, frames: list[tuple[int, Path]], det: dict, clf,
                 spec: CropSpec, agg: Aggregator, animal_ids: set[int],
                 night_cfg: dict | None = None
                 ) -> tuple[ClipResult, list[dict]]:
    night_cfg = night_cfg or {}
    sat_thr = float(night_cfg.get("sat_mean_threshold", 15))
    remap = dict(night_cfg.get("night_only_remap", {}) or {})
    bg_labels = set(getattr(clf, "background_labels", set())) | {"background", BACKGROUND}
    boxpreds: list[BoxPred] = []
    frame_details: list[dict] = []
    for k, path in frames:
        stem = path.stem
        if stem not in det:
            continue
        xyxy, conf, cls = det[stem]
        # animal 클래스만(person/vehicle 헤드 오탐 제외 — evaluate 규약과 동일)
        keep = [i for i in range(len(xyxy)) if int(cls[i]) in animal_ids] if len(xyxy) else []
        img = cv2.imread(str(path))
        if img is None:
            continue
        H, W = img.shape[:2]
        sat = _sat_mean(img)
        is_night = sat < sat_thr
        dn = {"sat_mean": round(sat, 1), "day_night": "night" if is_night else "day"}
        if not keep:
            frame_details.append({"k": k, "path": str(path), "boxes": [], **dn})
            continue
        kept_boxes = np.asarray([xyxy[i] for i in keep], dtype=float)
        crops, alive = crop_boxes(img, kept_boxes, spec)
        preds = clf.predict(crops) if crops else []
        fdet_boxes = []
        for j, ai in enumerate(alive):
            gi = keep[ai]
            b = kept_boxes[ai]
            pr = preds[j]
            # ★ 주간이면 야간전용 클래스(night_duck 등)를 remap.
            #   타깃이 background 계열이면 배경으로 처리한다(사용자 요청: 주간 night_duck→배경).
            if (not is_night) and (pr.label in remap):
                orig, tgt = pr.label, remap[pr.label]
                pr.extra = dict(pr.extra)
                if tgt in bg_labels:
                    pr.is_background, pr.label = True, BACKGROUND
                    pr.extra["night_remap"] = f"{orig}→배경 (주간 sat={sat:.1f})"
                else:
                    pr.label = tgt
                    pr.extra["night_remap"] = f"{orig}→{tgt} (주간 sat={sat:.1f})"
            area_frac = float((b[2] - b[0]) * (b[3] - b[1]) / (W * H + 1e-9))
            boxpreds.append(BoxPred(
                k=k, box=[float(x) for x in b], det_conf=float(conf[gi]),
                label=pr.label, prob=float(pr.prob),
                is_background=pr.is_background, is_unknown=pr.is_unknown,
                area_frac=area_frac))
            fdet_boxes.append({
                "box": [float(x) for x in b], "det_conf": round(float(conf[gi]), 4),
                "label": pr.label, "prob": round(float(pr.prob), 4),
                "is_background": pr.is_background, "is_unknown": pr.is_unknown,
                "topk": [[l, round(float(s), 4)] for l, s in pr.topk],
                "extra": pr.extra})
        frame_details.append({"k": k, "path": str(path), "boxes": fdet_boxes, **dn})
    res = agg.aggregate(clip, boxpreds, n_frames=len(frames))
    return res, frame_details


# --------------------------------------------------------------------------- #
# 외부 CSV 모드 — 검출·분류를 건너뛰고 영상단위 예측을 그대로 채점 대상으로
# --------------------------------------------------------------------------- #
def external_results(clf, clips: list[str]) -> list[ClipResult]:
    out = []
    for clip in clips:
        rec = clf.table.get(clip) or clf.table.get(clip + ".MP4") or {}
        sp = rec.get("species") or BACKGROUND
        is_empty = sp in (BACKGROUND, "동물 없음", "", "empty")
        out.append(ClipResult(
            clip=clip, species=(BACKGROUND if is_empty else sp),
            confidence=float(rec.get("conf") or 0.0),
            count=rec.get("count"), status=rec.get("status") or "",
            is_empty=is_empty, n_frames=0))
    return out


# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--weights", default=None, help="검출 가중치(.pt). external 모드면 불필요")
    ap.add_argument("--set", nargs="*", default=[], dest="overrides")
    ap.add_argument("--limit", type=int, default=0, help="테스트용: 처리 클립 수 제한")
    args = ap.parse_args()

    cfg = load_config(args.config, args.overrides)
    set_seed(int(cfg["run"]["seed"]), bool(cfg["run"].get("deterministic", True)))

    data_root = Path(cfg["paths"]["data_root"])
    out_root = Path(cfg["paths"]["output_root"])
    exp = cfg["run"]["name"]
    fold = cfg["run"]["fold"]
    out_dir = out_root / "pipeline" / exp / fold
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = out_dir / "_cache"
    cache_dir.mkdir(exist_ok=True)
    clip_cache = out_dir / "clips"
    clip_cache.mkdir(exist_ok=True)

    manifest = read_manifest(resolve(data_root, cfg["paths"]["manifest_csv"]))
    test_sites = cfg["data"]["split"]["folds"][fold]["test"]

    clf = build_classifier(cfg)
    mapper = LabelMapper(cfg)

    # ---- 외부 CSV 모드 ---------------------------------------------------- #
    if getattr(clf, "is_external", False):
        clips = test_clips_for_fold(cfg, manifest)
        if args.limit:
            clips = clips[:args.limit]
        print(f"[run] {exp}/{fold} — (external) 클립 {len(clips)}편")
        results = external_results(clf, clips)
        per_clip_frames = {}
    else:
        spec = CropSpec.from_cfg(cfg)
        agg = Aggregator(cfg)
        animal_ids = set(cfg["eval"].get("animal_class_ids", [0]))
        # ★ 프레임 소스 선택: policy(0~3s 5fps+1fps, 운영 추론) | gt_grid(1fps 전구간, 평가)
        fsrc = cfg["pipeline"].get("frames_source", "policy")
        frames_key = "frames_policy_dir" if fsrc == "policy" else "frames_dir"
        frames_root = resolve(data_root, cfg["paths"][frames_key])
        # ★ 실제 저장 구조 frames_root/<사이트>/<클립>/ 를 훑어 test 사이트 클립을 찾는다.
        frame_index, clip_site = index_frames_nested(frames_root, test_sites)
        clips = sorted(frame_index)
        if not clips:
            sites_arg = " ".join(test_sites)
            if fsrc == "policy":
                cmd = (f"  extract_frames --mode policy --sites {sites_arg}\n"
                       f"  (0~3초 5fps + 이후 1fps. 동물·빈영상 전부 한 번에 추출)")
            else:
                cmd = (f"  동물: extract_frames --mode gt_grid --sites {sites_arg}\n"
                       f"  빈영상: extract_frames --mode eval_negatives --sites {sites_arg}")
            raise SystemExit(
                f"테스트 사이트({test_sites})의 프레임을 찾지 못했습니다 (frames_source={fsrc}).\n"
                f"  기대 구조: {frames_root}/<사이트>/<클립>/<클립>_*.jpg\n{cmd}")
        if args.limit:
            clips = clips[:args.limit]
        if args.weights is None:
            raise SystemExit("검출 가중치(--weights)가 필요합니다(external 모드가 아니면).")
        n_gt = sum(1 for c in clips if c in manifest)
        print(f"[run] {exp}/{fold} — 테스트 클립 {len(clips)}편 "
              f"(매니페스트 매칭 {n_gt}) · 사이트 {test_sites}")

        # 이 fold 의 모든 프레임을 한 번에 검출(캐시 효율)
        all_frames = [p for c in clips for _, p in frame_index.get(c, [])]
        print(f"[run] 검출 대상 프레임 {len(all_frames)}장 (conf≥{cfg['pipeline']['det_conf']})")
        det = run_detection(args.weights, all_frames, cfg, cache_dir)

        results, per_clip_frames = [], {}
        for i, clip in enumerate(clips):
            cf = clip_cache / f"{clip}.json"
            if cf.exists() and not cfg["pipeline"].get("force", False):
                d = json.loads(cf.read_text(encoding="utf-8"))
                res = ClipResult(**{k: v for k, v in d["result"].items()})
                per_clip_frames[clip] = d["frames"]
                results.append(res)
                continue
            frames = frame_index.get(clip, [])
            res, fdet = process_clip(clip, frames, det, clf, spec, agg, animal_ids,
                                     night_cfg=cfg["pipeline"].get("day_night"))
            # label_map 적용
            res.canonical, res.canonical_mapped = mapper.to_canonical(res.species)
            per_clip_frames[clip] = fdet
            cf.write_text(json.dumps(
                {"result": res.__dict__, "frames": fdet}, ensure_ascii=False),
                encoding="utf-8")
            results.append(res)
            if (i + 1) % 20 == 0:
                print(f"    {i+1}/{len(clips)} 클립 처리")

    # ---- 산출물 ----------------------------------------------------------- #
    csv_path = write_standard_csv(results, out_dir / "standard_field_sheet.csv")
    details_path = write_details_json(results, per_clip_frames, out_dir / "details.json")

    # GT(매니페스트 범주) 부착 — 채점·HTML 용
    gt = {c: manifest[c]["category"] for c in clips if c in manifest}
    (out_dir / "gt_categories.json").write_text(
        json.dumps(gt, ensure_ascii=False), encoding="utf-8")

    write_run_meta(cfg, out_dir, extra={
        "step": "STEP3_pipeline",
        "n_clips": len(results),
        "classifier": clf.fingerprint(),
        "label_map": mapper.fingerprint(),
        "detector_weights": args.weights,
    })
    n_empty = sum(1 for r in results if r.is_empty)
    print(f"[run] 완료 — 클립 {len(results)}편 "
          f"(배경판정 {n_empty} / 종판정 {len(results)-n_empty})")
    print(f"  야장 CSV : {csv_path}")
    print(f"  상세     : {details_path}")
    print(f"  다음     : eval_species 로 채점 + HTML 리포트 생성")


if __name__ == "__main__":
    main()
