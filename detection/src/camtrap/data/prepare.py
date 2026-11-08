"""merged_coco.json → YOLO 데이터셋.

이 스크립트가 하는 일 (순서대로)
  1. 소스 필터 (boxes_csv 등 제외)
  2. ★ GT 이미지 ↔ 신규 추출 프레임 매칭
       파일명으로 매칭하지 않는다. bird(Roboflow) 소스는 재현 불가능한 해시가
       파일명에 박혀 있기 때문이다. **(clip, 1fps 격자 인덱스 k)** 로 매칭한다.
       k = GT파일명의 인덱스 + config.data.frame_index.offset[source]
  3. 클립별 정합성 검사 — GT가 가리키는 최대 k가 추출 프레임 수를 넘으면 그 클립 제외
  4. 클립 단위 train/val/test 분할 (프레임 랜덤 분할은 인접 프레임 누수를 만든다)
  5. YOLO 라벨 작성. 빈 이미지(hard negative)는 0바이트 라벨로 **반드시 보존**
  6. data.yaml + split_manifest.json 저장

사용:
    python -m camtrap.data.prepare --config <cfg> --set run.fold=fold_A
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import shutil
from collections import Counter, defaultdict
from pathlib import Path

import yaml

from camtrap.utils.common import grid_frame_name, load_config, parse_gt_frame, resolve


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--link", choices=["symlink", "copy"], default="symlink",
                    help="symlink는 디스크를 쓰지 않는다. tar 해제본이 로컬에 있을 때 권장.")
    ap.add_argument("--force", action="store_true", help="커버리지 경고를 무시하고 진행")
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    P, D = cfg["paths"], cfg["data"]
    droot, scratch = P["data_root"], Path(P["scratch"])
    fold = cfg["run"]["fold"]

    # ---- 1. COCO 로드 + 소스 필터 --------------------------------------------
    coco = json.loads(resolve(droot, P["coco_json"]).read_text(encoding="utf-8"))
    keep_src = {k for k, v in D["sources"].items() if v}
    drop_src = {k for k, v in D["sources"].items() if not v}
    print(f"[1/6] COCO: 이미지 {len(coco['images'])} / 박스 {len(coco['annotations'])}")
    print(f"      포함 {sorted(keep_src)} / 제외 {sorted(drop_src)}")

    images = [im for im in coco["images"] if im["source"] in keep_src]
    keep_ids = {im["id"] for im in images}
    anns = [a for a in coco["annotations"] if a["image_id"] in keep_ids]
    print(f"      필터 후: 이미지 {len(images)} / 박스 {len(anns)} / "
          f"클립 {len({im['clip'] for im in images})} / 사이트 {sorted({im['site'] for im in images})}")

    # ---- 2. GT ↔ 추출 프레임 매칭 (clip, 격자 k) -------------------------------
    frames_root = resolve(droot, P["frames_dir"])
    if not frames_root.exists():
        raise SystemExit(
            f"frames_dir 없음: {frames_root}\n"
            "  → 먼저 프레임을 추출하세요:\n"
            "     python -m camtrap.data.extract_frames --config <cfg> --mode gt_grid")

    print(f"[2/6] 프레임 인덱싱: {frames_root}")
    grid: dict[tuple[str, int], Path] = {}
    n_files = 0
    for p in frames_root.rglob("*.jpg"):
        n_files += 1
        stem = p.stem                     # {clip}_{k:04d}
        clip, _, kk = stem.rpartition("_")
        if clip and kk.isdigit():
            grid[(clip, int(kk))] = p
    print(f"      추출 프레임 {n_files}장 / 격자 엔트리 {len(grid)}")

    off = D["frame_index"]["offset"]
    tol = int(D["frame_index"].get("tail_tolerance", 0))
    per_clip_max = defaultdict(int)
    for (c, k) in grid:
        per_clip_max[c] = max(per_clip_max[c], k)

    # (a) GT 파일명 → 격자 인덱스 k
    parsed, unmatched = [], Counter()
    for im in images:
        k = parse_gt_frame(im["file_name"], im["source"], off)
        if k is None:
            unmatched[f"{im['source']}:파일명파싱실패"] += 1
            continue
        im["_k"] = k
        parsed.append(im)

    by_img_pre = defaultdict(list)
    for a in anns:
        by_img_pre[a["image_id"]].append(a)

    # (b) 클립별로 어떤 k가 비는지 모은다
    missing_by_clip = defaultdict(list)
    for im in parsed:
        if (im["clip"], im["_k"]) not in grid:
            missing_by_clip[im["clip"]].append(im["_k"])

    # (c) 꼬리 결손(경계 반올림) vs 진짜 정렬 오류를 구분한다
    #     ⚠️ implicit_empty_frames 소스(예: boxes_csv)는 애초에 프레임이 듬성듬성한 것이
    #        정상이므로 이 판정에서 제외한다.
    implicit = set(D["frame_index"].get("implicit_empty_frames", []) or [])
    clip_src = {im["clip"]: im["source"] for im in images}
    tail_clips, bad_clips = {}, {}
    for c, ks in missing_by_clip.items():
        if clip_src.get(c) in implicit:
            continue
        ks = sorted(ks)
        mx = per_clip_max.get(c, 0)
        if mx > 0 and tol > 0 and len(ks) <= tol and all(k > mx for k in ks):
            tail_clips[c] = ks          # 클립은 살리고 이 프레임만 뺀다
        else:
            where = "꼬리" if (mx > 0 and all(k > mx for k in ks)) else "중간/전체"
            bad_clips[c] = f"결손 {len(ks)}프레임({where}) k={ks[:5]}, 추출 최대 k={mx}"

    matched = []
    for im in parsed:
        if im["clip"] in bad_clips:
            continue
        real = grid.get((im["clip"], im["_k"]))
        if real is None:
            unmatched[f"{im['source']}:꼬리결손(허용)"] += 1
            continue
        im["_real"] = real
        matched.append(im)

    # (d) ★ 암묵적 빈 프레임 채우기
    #     boxes_csv 는 박스가 있는 프레임만 기록한다. 생략된 프레임은 '빈 프레임'이며,
    #     채워 넣지 않으면 ① hard negative 를 잃고 ② 오탐을 셀 수 없게 된다.
    n_implicit = 0
    if implicit:
        have = defaultdict(set)
        for im in parsed:
            have[im["clip"]].add(im["_k"])
        proto = {}
        for im in parsed:
            proto.setdefault(im["clip"], im)
        for c, src_ in clip_src.items():
            if src_ not in implicit or c in bad_clips:
                continue
            base = proto.get(c)
            if base is None:
                continue
            for k in range(1, per_clip_max.get(c, 0) + 1):
                if k in have[c] or (c, k) not in grid:
                    continue
                matched.append({**{q: base[q] for q in
                                   ("clip", "site", "day_night", "source", "width", "height")},
                                "id": f"implicit_{c}_{k}", "_k": k, "_has_box": False,
                                "file_name": grid_frame_name(c, k), "_real": grid[(c, k)]})
                n_implicit += 1
        print(f"      ℹ️ 암묵적 빈 프레임 {n_implicit}장 추가 "
              f"(소스 {sorted(implicit)} — 박스 없는 프레임은 CSV에 기록되지 않음)")

    cov = 100 * len(matched) / max(1, len(images) + n_implicit)
    print(f"      매칭 {len(matched)}/{len(images) + n_implicit} = {cov:.1f}%")
    if unmatched:
        print(f"      미매칭 내역: {dict(unmatched)}")
    if tail_clips:
        n_frames = sum(len(v) for v in tail_clips.values())
        print(f"      ℹ️ 꼬리 결손 허용: {len(tail_clips)}클립 / {n_frames}프레임 "
              f"(tail_tolerance={tol}). 클립은 유지, 해당 프레임만 제외.")
        print("         → 추출 경계 반올림으로 판단. offset 오류라면 결손이 "
              "머리쪽이거나 개수가 훨씬 많다.")
    if bad_clips:
        print(f"      ⚠️ 정렬 오류로 제외한 클립 {len(bad_clips)}개 (상위 5):")
        for c, why in list(bad_clips.items())[:5]:
            print(f"         {c}: {why}")
        if not D["frame_index"].get("strict", True):
            print("      strict=false → 제외하지 않고 진행합니다(권장하지 않음).")

    if not D["frame_index"].get("strict", True) and bad_clips:
        # strict=false면 되살린다 (해당 프레임만 빠진 상태로)
        for im in parsed:
            if im["clip"] in bad_clips and (im["clip"], im["_k"]) in grid:
                im["_real"] = grid[(im["clip"], im["_k"])]
                matched.append(im)
        cov = 100 * len(matched) / max(1, len(images))
        print(f"      → 재매칭 후 {len(matched)}/{len(images)} = {cov:.1f}%")

    if cov < 95 and not args.force:
        raise SystemExit(
            "\n⚠️⚠️ 커버리지 95% 미만입니다. 대개 원인은 둘 중 하나입니다:\n"
            "   ① 프레임을 아직 다 추출하지 않았다\n"
            "   ② data.frame_index.offset 이 틀렸다 (1초씩 밀림)\n"
            "   → scripts/offset_check.py 로 확인하세요.\n"
            "   그래도 진행하려면 --force")
    if not matched:
        raise SystemExit("매칭된 이미지가 0장입니다. 추출 모드(gt_grid)와 offset을 확인하세요.")

    # ---- 3. 빈영상 hard negative — 배포 코퍼스 비율에 맞춘 자동 주입 -------------
    #   배포 대상은 51.4%가 빈 영상인데, 어노테이션 골드셋은 빈 프레임이 12% 수준이다.
    #   그 격차가 2026-08-05 관측된 실패의 직접 원인이었다:
    #     빈 수면 위에 conf 0.85~0.91 로 오리를 그림 → 빈영상 제거율 0.000
    #   → 동물 프레임 대비 ratio 만큼 빈 영상 프레임을 **사이트 균등**으로 채운다.
    #   빈 영상은 박스가 없으므로 이미 라벨링 완료 상태다(0바이트 라벨).
    #   ⚠️ train/val 에만 넣는다. test 음성은 evaluate 가 별도로 붙인다(중복 방지).
    #   ⚠️ test 사이트는 제외한다(사이트 홀드아웃 유지).
    sp = D["split"]
    ev = D.get("empty_video_negatives", {}) or {}
    neg_pool_by_site = defaultdict(list)
    if ev.get("enabled"):
        froot = resolve(droot, P["frames_dir"])
        with resolve(droot, P["manifest_csv"]).open(encoding="utf-8-sig") as f:
            mrows = [r for r in csv.DictReader(f) if r["is_animal"] == "0"]
        gold_clips = {im["clip"] for im in coco["images"]}
        test_sites_ = set(sp["folds"][fold]["test"]) if ev.get("exclude_test_sites", True) else set()
        for r in mrows:
            c = r["File_Name"].rsplit(".", 1)[0]
            if (ev.get("exclude_gold_clips", True) and c in gold_clips) \
                    or r["Folder"] in test_sites_:
                continue
            d = froot / r["Folder"] / c
            fs = sorted(d.glob("*.jpg")) if d.exists() else []
            if fs:
                neg_pool_by_site[r["Folder"]].append((c, r, fs))
        tot = sum(len(v) for v in neg_pool_by_site.values())
        print(f"[3/6] 빈영상 후보 {tot}편 / 사이트 "
              f"{ {k: len(v) for k, v in neg_pool_by_site.items()} }")
        if tot == 0:
            print("      ⚠️ 후보 0편. 먼저 실행하세요:\n"
                  "      python -m camtrap.data.extract_frames --config <cfg> "
                  "--mode eval_negatives --sites <학습 사이트들>")
    else:
        print("[3/6] empty_video_negatives 비활성")

    # ---- 4. 클립 단위 분할 ------------------------------------------------------
    spec = sp["folds"][fold]
    clip2site, clip2imgs = {}, defaultdict(list)
    for im in matched:
        clip2site[im["clip"]] = im["site"]
        clip2imgs[im["clip"]].append(im)

    # ★ 학습 사이트별 양성 클립 상한 (test 사이트에는 적용하지 않는다)
    caps = sp.get("max_clips_per_site") or {}

    test_sites = set(spec["test"])
    test_clips = {c for c, s in clip2site.items() if s in test_sites}
    rest = sorted(set(clip2site) - test_clips)
    if caps:
        rng_cap = random.Random(int(sp.get("max_clips_seed", sp["seed"])))
        keep, dropped = [], Counter()
        by_site = defaultdict(list)
        for c in rest:
            by_site[clip2site[c]].append(c)
        for site_, cl in by_site.items():
            lim = int(caps.get(site_, 0) or 0)
            if lim and len(cl) > lim:
                cl = sorted(cl)
                rng_cap.shuffle(cl)
                dropped[site_] = len(cl) - lim
                cl = cl[:lim]
            keep.extend(cl)
        rest = sorted(keep)
        if dropped:
            print(f"      ℹ️ 사이트별 클립 상한 적용 → 제외 {dict(dropped)} "
                  f"(학습 후보 {len(rest)}클립)")
            print("         밀집 사이트가 학습 신호를 지배하는 것을 막는다. test에는 미적용.")
    if not rest:
        raise SystemExit(f"{fold}: train 클립이 0개입니다. fold 설정을 확인하세요.")

    # val은 train 사이트에서 클립 단위로 층화 추출 (사이트가 3개뿐이라 불가피)
    strat = sp.get("val_stratify_by", [])
    buckets = defaultdict(list)
    for c in rest:
        im0 = clip2imgs[c][0]
        buckets[tuple(im0.get(k, "?") for k in strat)].append(c)
    rng = random.Random(sp["seed"])
    val_clips = set()
    for _, cl in sorted(buckets.items()):
        cl = sorted(cl)
        rng.shuffle(cl)
        val_clips.update(cl[: max(1, round(len(cl) * sp["val_ratio"]))])
    train_clips = set(rest) - val_clips

    split_of = {c: "train" for c in train_clips}
    split_of.update({c: "val" for c in val_clips})
    split_of.update({c: "test" for c in test_clips})

    # --- 빈 영상 주입: train/val 의 동물 프레임 수에 비례, 사이트 라운드로빈 ---------
    n_injected = defaultdict(int)
    if ev.get("enabled") and neg_pool_by_site:
        ratio = float(ev.get("ratio", ev.get("ratio_to_animal_frames", 0.5)))
        rng2 = random.Random(int(ev.get("seed", sp["seed"])))
        order = sorted(neg_pool_by_site)
        for site_ in order:
            rng2.shuffle(neg_pool_by_site[site_])
        cursor = {s_: 0 for s_ in order}
        # 사이트별 상한: 양성 프레임이 적은 사이트에 음성만 쌓이면
        # "이 배경 = 동물 없음" shortcut 이 생긴다. 0이면 상한 없음(순수 라운드로빈).
        capmul = float(ev.get("site_cap_multiple", 0) or 0)
        pos_per_site = Counter(clip2site[c] for c in split_of
                               for im in clip2imgs[c] if im.get("_has_box"))
        site_cap = ({s_: int(round(pos_per_site.get(s_, 0) * ratio * capmul)) for s_ in order}
                    if capmul > 0 else {s_: 10 ** 9 for s_ in order})
        for tgt_split in (ev.get("splits") or ["train"]):
            n_animal = sum(1 for c in split_of if split_of[c] == tgt_split
                           for im in clip2imgs[c] if im.get("_has_box"))
            if n_animal == 0:
                n_animal = sum(len(clip2imgs[c]) for c in split_of if split_of[c] == tgt_split)
            target = int(round(ratio * n_animal))
            got, si = 0, 0
            while got < target:
                # 사이트 라운드로빈 — 한 사이트 배경에 쏠리지 않게
                avail = [s_ for s_ in order
                         if cursor[s_] < len(neg_pool_by_site[s_])
                         and n_injected[s_] < site_cap[s_]]
                if not avail:
                    break
                s_ = avail[si % len(avail)]
                si += 1
                c, r, fs = neg_pool_by_site[s_][cursor[s_]]
                cursor[s_] += 1
                cap = int(ev.get("max_frames_per_video", 0) or 0)
                use = fs[:cap] if cap else fs
                clip2site[c] = s_
                split_of[c] = tgt_split
                for f in use:
                    clip2imgs[c].append({"id": f"neg_{c}_{f.stem}", "clip": c, "site": s_,
                                         "day_night": r["DayNight"], "source": "empty_video",
                                         "width": 1920, "height": 1080,
                                         "file_name": f.name, "_real": f, "_has_box": False})
                got += len(use)
                n_injected[s_] += len(use)
            print(f"      빈영상 주입[{tgt_split}]: 동물프레임 {n_animal} × {ratio} "
                  f"= 목표 {target} → 실제 {got}장")
        print(f"      사이트별 주입 프레임: {dict(n_injected)}")

    print(f"[4/6] 분할 {fold} (단위=클립)")
    for s in ("train", "val", "test"):
        cl = [c for c in split_of if split_of[c] == s]
        n_img = sum(len(clip2imgs[c]) for c in cl)
        print(f"      {s:5} 클립 {len(cl):4d} / 이미지 {n_img:5d} / "
              f"사이트 {dict(Counter(clip2site[c] for c in cl))}")
    print("      ⚠️ val은 train과 같은 사이트에서 나옵니다(사이트 3개 제약). "
          "조기종료 기준이 낙관 편향됩니다.")
    if not test_clips:
        raise SystemExit(f"{fold}: test 클립이 0개입니다.")

    # ---- 5. YOLO 라벨 ----------------------------------------------------------
    out = scratch / "dataset" / f"{cfg['run']['name']}_{fold}"
    if out.exists():
        shutil.rmtree(out)
    by_img = defaultdict(list)
    for a in anns:
        by_img[a["image_id"]].append(a)

    n_box = n_empty = n_dropped = n_dup = 0
    dup_clips = Counter()
    # ★ 사이트별 클립 상한 등으로 어느 split 에도 속하지 않은 클립은 제외한다
    before_n = len(matched)
    matched = [im for im in matched if im["clip"] in split_of]
    if len(matched) != before_n:
        print(f"      ℹ️ split 미배정 클립 제외: 이미지 {before_n} → {len(matched)}")

    for im in matched:
        s = split_of[im["clip"]]
        idir, ldir = out / "images" / s, out / "labels" / s
        idir.mkdir(parents=True, exist_ok=True)
        ldir.mkdir(parents=True, exist_ok=True)

        stem = f"{im['clip']}__k{im.get('_k', 0):04d}__{im['source']}"
        dst = idir / (stem + ".jpg")
        if not dst.exists():
            if args.link == "symlink":
                dst.symlink_to(im["_real"])
            else:
                shutil.copy2(im["_real"], dst)

        W, H = im["width"], im["height"]
        lines, _seen = [], set()
        for a in by_img.get(im["id"], []):
            x, y, w, h = a["bbox"]
            x0, y0 = max(0.0, x), max(0.0, y)          # 테두리 잘림 객체가 많아 클리핑 필수
            x1, y1 = min(float(W), x + w), min(float(H), y + h)
            if x1 - x0 <= 1 or y1 - y0 <= 1:
                n_dropped += 1
                continue
            key = (round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1))
            if key in _seen:          # GT 중복 박스 (어노테이션 품질 문제)
                n_dup += 1
                dup_clips[im["clip"]] += 1
                continue
            _seen.add(key)
            lines.append(f"0 {((x0 + x1) / 2) / W:.6f} {((y0 + y1) / 2) / H:.6f} "
                         f"{(x1 - x0) / W:.6f} {(y1 - y0) / H:.6f}")
        (ldir / (stem + ".txt")).write_text("\n".join(lines), encoding="utf-8")
        n_box += len(lines)
        n_empty += (len(lines) == 0)

    print(f"[5/6] YOLO 라벨: 박스 {n_box} / 빈 이미지 {n_empty}(hard negative 보존) "
          f"/ 경계이탈 폐기 {n_dropped} / 중복박스 제거 {n_dup}")
    if dup_clips:
        top = ", ".join(f"{c}({n})" for c, n in dup_clips.most_common(5))
        print(f"      ⚠️ GT 중복 박스가 있는 클립 {len(dup_clips)}개 (상위: {top})")
        print("         어노테이션 품질 문제일 수 있습니다. 해당 클립을 확인하세요.")

    # ---- 6. data.yaml + split_manifest -----------------------------------------
    # ★ nc=3 (animal/person/vehicle) 로 만든다. 우리 박스는 전부 class 0(animal).
    #   이유: single_cls=true 로 nc=1 을 만들면 MDv6 사전학습 **검출 헤드가 초기화**되어
    #   박스 크기 사전확률까지 처음부터 다시 배운다(2026-08-05 관측: 대형 개체 recall
    #   0.977→0.619 붕괴, 머리/몸통 분할). nc=3 이면 헤드 shape이 일치해 초기화가 없다.
    #   덤으로 person/vehicle 헤드가 보존되어 사람·차량 오탐 별도 집계도 살아난다.
    (out / "data.yaml").write_text(yaml.safe_dump(
        {"path": str(out), "train": "images/train", "val": "images/val",
         "test": "images/test", "nc": len(D["classes"]), "names": D["classes"]},
        allow_unicode=True), encoding="utf-8")

    manifest_out = {
        "fold": fold,
        "sources_included": sorted(keep_src),
        "sources_excluded": sorted(drop_src),
        "frame_index_offset": off,
        "coverage_pct": round(cov, 2),
        "unmatched": dict(unmatched),
        "excluded_clips": bad_clips,
        "tail_tolerance": tol,
        "max_clips_per_site": caps,
        "tail_missing_clips": tail_clips,
        "implicit_empty_sources": sorted(implicit),
        "implicit_empty_frames_added": n_implicit,
        "empty_videos_injected": dict(n_injected),   # 클립은 유지, 이 k들만 제외됨
        "empty_video_negatives": bool(ev.get("enabled")),
        "clips": {s: sorted(c for c in split_of if split_of[c] == s)
                  for s in ("train", "val", "test")},
        "clip_site": clip2site,
        "counts": {s: {"clips": sum(1 for c in split_of if split_of[c] == s),
                       "images": sum(len(clip2imgs[c]) for c in split_of if split_of[c] == s)}
                   for s in ("train", "val", "test")},
        "totals": {"boxes": n_box, "empty_images": n_empty,
                   "duplicate_boxes_removed": n_dup},
        "duplicate_box_clips": dict(dup_clips),
    }
    (out / "split_manifest.json").write_text(
        json.dumps(manifest_out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[6/6] 완료 → {out}")


if __name__ == "__main__":
    main()
