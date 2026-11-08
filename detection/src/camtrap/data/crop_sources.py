"""GT 동물박스 크롭 / MD 오탐(FP) 배경 크롭 — (a)(b)(c) 공용 크롭 소스 (스트리밍).

두 소스를 **제너레이터**로 흘려보내 메모리 폭발을 막는다(크롭은 크지만 임베딩은 작다).

  iter_gt_animal_crops(cfg, sites, spec, camo_clips)
      merged_coco.json 의 동물 박스를 frames_gtgrid/{site}/{clip}/{clip}_{k:04d}.jpg 에서 크롭.
      (clip, k) 매칭은 prepare.py 와 동일 규약: k = parse_gt_frame(file_name, source, offset).
      COCO bbox 는 [x,y,w,h] 픽셀. 프레임은 원본 해상도(width,height)와 동일.

  iter_md_fp_crops(cfg, sites, weights, spec, cache_dir, camo_clips)
      매니페스트 is_animal=0(빈영상) 클립의 프레임에 finetuned MD 를 돌려 나온 박스를 크롭.
      영상 단위 정답이 '동물 없음'이라 이 박스들은 **전부 오탐(배경)**이다(라벨 불필요).
      검출은 evaluate.predict_all 를 재사용 → .npz 프레임 캐시로 중단·재개 가능.

각 원소: (crop_bgr: np.ndarray, meta: dict)
  meta = {clip, k, site, day_night, box(xyxy px), area_sqrt(px), is_camo(bool),
          det_conf(FP만), source(GT만)}

⚠️ 누수 방지: 호출자가 sites 를 사이트 홀드아웃에 맞게 준다(학습용=비-test, 평가용=test).
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from camtrap.classify.crops import crop_one
from camtrap.utils.common import parse_gt_frame, resolve

ALL_SITES = ["평두메1", "평두메2", "평두메3", "평두메4", "평두메5", "평두메6"]


# --------------------------------------------------------------------------- #
def train_test_sites(cfg: dict, fold: str | None = None) -> tuple[list[str], list[str]]:
    """fold 의 test 사이트와 나머지(train) 사이트. 사이트 홀드아웃 유지용."""
    fold = fold or cfg["run"]["fold"]
    test = list(cfg["data"]["split"]["folds"][fold]["test"])
    train = [s for s in ALL_SITES if s not in set(test)]
    return train, test


def load_manifest_rows(cfg: dict) -> list[dict]:
    p = resolve(Path(cfg["paths"]["data_root"]), cfg["paths"]["manifest_csv"])
    with open(p, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def camouflage_clips(cfg: dict, manifest_rows: list[dict]) -> set[str]:
    """위장 클립 집합. 사용자 규칙: rel_path 가 특정 접두(예: '평두메1/조류/day')로 시작하면 위장.

    config.eval_binary.camouflage_rel_path_prefixes 로 노출. 없으면 기본 ['평두메1/조류/day'].
    (풀숲 위장 오리는 한 영상에 섞여 있어 자동 분리 불가 → 이 알려진 집합만 위장 양성으로 본다.)
    """
    prefixes = (cfg.get("eval_binary", {}) or {}).get(
        "camouflage_rel_path_prefixes", ["평두메1/조류/day"])
    prefixes = [p.replace("\\", "/") for p in prefixes]
    out = set()
    for r in manifest_rows:
        rel = (r.get("rel_path") or "").replace("\\", "/")
        if any(rel.startswith(pre) or ("/" + pre) in ("/" + rel) for pre in prefixes):
            out.add(Path(r["File_Name"]).stem)
    return out


def _index_frames_for_sites(frames_root: Path, sites: set[str]
                            ) -> dict[tuple[str, int], Path]:
    """(clip, k) → frame path. frames_root/{site}/{clip}/{clip}_{k:04d}.jpg 만 훑는다."""
    grid: dict[tuple[str, int], Path] = {}
    for site in sites:
        sdir = frames_root / site
        if not sdir.is_dir():
            continue
        for p in sdir.rglob("*.jpg"):
            stem = p.stem
            clip, _, kk = stem.rpartition("_")
            if clip and kk.isdigit():
                grid[(clip, int(kk))] = p
    return grid


# --------------------------------------------------------------------------- #
def iter_gt_animal_crops(cfg: dict, sites: list[str], spec, camo_clips: set[str]):
    """GT 동물 박스 크롭 스트림."""
    droot = Path(cfg["paths"]["data_root"])
    coco = json.loads(resolve(droot, cfg["paths"]["coco_json"]).read_text(encoding="utf-8"))
    offset = cfg["data"]["frame_index"]["offset"]
    site_set = set(sites)

    images = [im for im in coco["images"] if im.get("site") in site_set]
    keep_ids = {im["id"] for im in images}
    by_img = defaultdict(list)
    for a in coco["annotations"]:
        if a["image_id"] in keep_ids:
            by_img[a["image_id"]].append(a)

    frames_root = resolve(droot, cfg["paths"]["frames_dir"])
    grid = _index_frames_for_sites(frames_root, site_set)

    for im in images:
        anns = by_img.get(im["id"])
        if not anns:
            continue
        k = parse_gt_frame(im["file_name"], im["source"], offset)
        if k is None:
            continue
        fp = grid.get((im["clip"], k))
        if fp is None:
            continue
        frame = cv2.imread(str(fp))
        if frame is None:
            continue
        H, W = frame.shape[:2]
        for a in anns:
            x, y, w, h = a["bbox"]
            box = np.array([x, y, x + w, y + h], dtype=float)
            crop = crop_one(frame, box, spec)
            if crop is None:
                continue
            yield crop, {
                "clip": im["clip"], "k": int(k), "site": im["site"],
                "day_night": im.get("day_night", ""), "path": str(fp),
                "box": [float(v) for v in box],
                "area_sqrt": float(np.sqrt(max(w, 0.0) * max(h, 0.0))),
                "is_camo": im["clip"] in camo_clips,
                "source": im.get("source", ""), "label": "animal",
            }


# --------------------------------------------------------------------------- #
def _run_md(weights: str, frame_paths: list[Path], cfg: dict, cache_dir: Path | None):
    """finetuned MD 추론(evaluate.predict_all 재사용, 프레임 캐시로 재개)."""
    from camtrap.eval.evaluate import cache_tag, predict_all
    from ultralytics import RTDETR, YOLO
    Cls = RTDETR if cfg["model"]["family"].lower() == "rtdetr" else YOLO
    imgsz = int(cfg["train"]["imgsz"])
    max_det = int(cfg["val"]["max_det"])
    det_conf = float(cfg.get("harvest", {}).get("det_conf",
                     cfg.get("pipeline", {}).get("det_conf", 0.10)))
    fp = (cache_dir / f"mdfp_{cache_tag(weights, imgsz)}.npz") if cache_dir else None
    return predict_all(weights, [str(p) for p in frame_paths], imgsz, max_det, Cls,
                       cache_fp=fp, batch=int(cfg.get("harvest", {}).get("det_batch", 8)),
                       conf_floor=det_conf)


def iter_md_fp_crops(cfg: dict, sites: list[str], weights: str, spec,
                     cache_dir: Path | None, camo_clips: set[str], limit_clips: int = 0):
    """빈영상(is_animal=0) 프레임의 MD 검출 = 전부 오탐(배경) 크롭 스트림."""
    droot = Path(cfg["paths"]["data_root"])
    frames_root = resolve(droot, cfg["paths"]["frames_dir"])
    animal_ids = set(cfg["eval"].get("animal_class_ids", [0]))
    site_set = set(sites)
    rows = [r for r in load_manifest_rows(cfg)
            if r.get("is_animal") == "0" and r.get("Folder") in site_set]
    if limit_clips:
        rows = rows[:limit_clips]

    # 프레임 경로 수집(존재하는 것만)
    clip_meta = {}
    all_frames: list[Path] = []
    for r in rows:
        clip = Path(r["File_Name"]).stem
        cdir = frames_root / r["Folder"] / clip
        if not cdir.is_dir():
            continue
        fs = sorted(cdir.glob("*.jpg"))
        if not fs:
            continue
        clip_meta[clip] = {"site": r["Folder"], "day_night": r.get("DayNight", "")}
        all_frames += fs
    if not all_frames:
        return

    det = _run_md(weights, all_frames, cfg, cache_dir)  # {stem:(xyxy,conf,cls)}

    for fp in all_frames:
        stem = fp.stem
        rec = det.get(stem)
        if not rec:
            continue
        xyxy, conf, cls = rec
        keep = [i for i in range(len(xyxy)) if int(cls[i]) in animal_ids] if len(xyxy) else []
        if not keep:
            continue
        clip, _, kk = stem.rpartition("_")
        cm = clip_meta.get(clip, {"site": "?", "day_night": ""})
        frame = cv2.imread(str(fp))
        if frame is None:
            continue
        for i in keep:
            b = np.asarray(xyxy[i], dtype=float)
            crop = crop_one(frame, b, spec)
            if crop is None:
                continue
            w, h = b[2] - b[0], b[3] - b[1]
            yield crop, {
                "clip": clip, "k": int(kk) if kk.isdigit() else -1, "site": cm["site"],
                "day_night": cm["day_night"], "path": str(fp), "box": [float(v) for v in b],
                "area_sqrt": float(np.sqrt(max(w, 0.0) * max(h, 0.0))),
                "is_camo": clip in camo_clips, "det_conf": float(conf[i]), "label": "background",
            }
