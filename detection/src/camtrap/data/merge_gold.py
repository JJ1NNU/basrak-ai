"""신규 GT(coco_detection.json)를 merged_coco.json 에 병합한다.

신규 소스 규약 (실측 2026-08-07)
  · 파일명: {clip}_{i:04d}s.jpg          — 기존 소스와 접미사 's' 가 다르다
  · 인덱스: **0-based** (69클립 중 64클립이 0에서 시작) → 격자 k = i + 1, **offset = 1**
  · 빈 프레임: 1,146장 중 빈 이미지가 2장뿐이고 9클립이 인덱스 비연속
    → **boxes_csv 와 같은 "빈 프레임 생략" 규약**으로 취급한다(implicit_empty_frames)
  · 해상도: 전량 1920×1080
  · 기존 골드셋과 클립 중복 0

출력: merged_coco_v2.json (기존 스키마 유지 + source='mammal_batch')
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

PAT = re.compile(r"^(?P<c>.+)_(?P<i>\d{4})s\.jpg$")
SPECIES = {"고라니_노루": "포유류", "중형포유류": "포유류", "멧돼지": "포유류", "조류": "조류"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)          # merged_coco.json
    ap.add_argument("--add", required=True)           # coco_detection.json
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--video-index", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--out-video-index", required=True)
    ap.add_argument("--source-name", default="mammal_batch")
    args = ap.parse_args()

    base = json.loads(Path(args.base).read_text(encoding="utf-8"))
    add = json.loads(Path(args.add).read_text(encoding="utf-8"))
    man = {r["File_Name"].rsplit(".", 1)[0]: r
           for r in csv.DictReader(Path(args.manifest).open(encoding="utf-8-sig"))}

    base_clips = {im["clip"] for im in base["images"]}
    next_img = max(im["id"] for im in base["images"]) + 1
    next_ann = max(a["id"] for a in base["annotations"]) + 1

    add_ann = defaultdict(list)
    for a in add["annotations"]:
        add_ann[a["image_id"]].append(a)

    new_imgs, new_anns = [], []
    skipped = Counter()
    for im in add["images"]:
        m = PAT.match(im["file_name"])
        if not m:
            skipped["파일명 파싱 실패"] += 1
            continue
        clip = m.group("c")
        r = man.get(clip)
        if r is None:
            skipped["매니페스트에 없음"] += 1
            continue
        if clip in base_clips:
            skipped["기존 골드셋과 중복"] += 1
            continue
        nid = next_img; next_img += 1
        new_imgs.append({
            "id": nid, "file_name": im["file_name"],
            "width": im.get("width", 1920), "height": im.get("height", 1080),
            "clip": clip, "site": r["Folder"], "day_night": r["DayNight"],
            "source": args.source_name,
            "species_orig": SPECIES.get(r["Category"], r["Category"]),
            "category_manifest": r["Category"],      # 종 세부는 이 필드로 보존
        })
        for a in add_ann.get(im["id"], []):
            x, y, w, h = a["bbox"]
            new_anns.append({
                "id": next_ann, "image_id": nid, "category_id": 1,
                "bbox": [round(float(x), 3), round(float(y), 3),
                         round(float(w), 3), round(float(h), 3)],
                "area": round(float(w) * float(h), 3), "iscrowd": 0,
                "source": args.source_name,
            })
            next_ann += 1

    out = {
        "info": {**base.get("info", {}), "merged": "2026-08-07",
                 "note": f"{args.source_name} 병합: 신규 클립 "
                         f"{len({i['clip'] for i in new_imgs})}편 / 이미지 {len(new_imgs)} / "
                         f"박스 {len(new_anns)}"},
        "licenses": base.get("licenses", []),
        "categories": base["categories"],
        "images": base["images"] + new_imgs,
        "annotations": base["annotations"] + new_anns,
    }
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")

    # video_index 갱신
    vi = list(csv.DictReader(Path(args.video_index).open(encoding="utf-8-sig")))
    fields = list(vi[0].keys())
    per = defaultdict(lambda: [0, 0])
    meta = {}
    for im in new_imgs:
        per[im["clip"]][0] += 1
        meta[im["clip"]] = im
    for a in new_anns:
        pass
    cnt = Counter(a["image_id"] for a in new_anns)
    idmap = {im["id"]: im["clip"] for im in new_imgs}
    for iid, n in cnt.items():
        per[idmap[iid]][1] += n
    for clip in sorted(per):
        im = meta[clip]
        vi.append({"clip": clip, "video_base": clip.rsplit("_", 1)[0],
                   "site": im["site"], "day_night": im["day_night"],
                   "species": im["species_orig"], "source": args.source_name,
                   "n_images": per[clip][0], "n_boxes": per[clip][1]})
    with open(args.out_video_index, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader(); w.writerows(vi)

    print(f"병합 완료 → {args.out}")
    print(f"  신규 클립 {len({i['clip'] for i in new_imgs})} / 이미지 {len(new_imgs)} / "
          f"박스 {len(new_anns)}")
    if skipped:
        print(f"  건너뜀: {dict(skipped)}")
    print(f"  전체: 클립 {len({i['clip'] for i in out['images']})} / "
          f"이미지 {len(out['images'])} / 박스 {len(out['annotations'])}")


if __name__ == "__main__":
    main()
