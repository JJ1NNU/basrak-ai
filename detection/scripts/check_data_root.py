"""DATA_ROOT 사전 점검. 프레임 추출을 시작하기 전에 1분만 투자한다.

확인 항목
  1. 골드셋 3파일이 제자리에 있는가
  2. 원본 영상이 매니페스트의 rel_path 로 실제 찾아지는가 (가장 흔한 실패 지점)
  3. GT가 있는 169클립의 영상이 전부 있는가
  4. ffmpeg 사용 가능 여부
  5. 예상 산출 용량

사용:
    python scripts/check_data_root.py --config configs/exp/mdv6_rtdetr_c_gold_v1.yaml
"""
from __future__ import annotations

import argparse
import csv
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from camtrap.utils.common import load_config, resolve

ap = argparse.ArgumentParser()
ap.add_argument("--config", required=True)
ap.add_argument("--set", nargs="*", default=[])
a = ap.parse_args()

cfg = load_config(a.config, a.set)
P, D = cfg["paths"], cfg["data"]
droot = Path(P["data_root"])
ok = True

print(f"DATA_ROOT   = {droot}")
print(f"OUTPUT_ROOT = {P['output_root']}")
print(f"SCRATCH     = {P['scratch']}\n")

# --- 1. 골드셋 3파일 ---------------------------------------------------------
print("[1] 골드셋 입력 파일")
for key in ("coco_json", "video_index", "manifest_csv"):
    p = resolve(droot, P[key])
    mark = "O" if p.exists() else "X"
    size = f"{p.stat().st_size/1e6:.1f} MB" if p.exists() else "없음"
    print(f"    {mark} {key:13} {p}  ({size})")
    ok &= p.exists()
if not ok:
    print("\n→ 위 파일들을 DATA_ROOT/gold/ 에 올린 뒤 다시 실행하세요.")
    raise SystemExit(1)

# --- 2~3. 영상 경로 ----------------------------------------------------------
print("\n[2] 원본 영상 경로 확인")
vroot = resolve(droot, P["videos_dir"])
print(f"    videos_dir = {vroot}  ({'존재' if vroot.exists() else '없음'})")

with resolve(droot, P["manifest_csv"]).open(encoding="utf-8-sig") as f:
    rows = list(csv.DictReader(f))
found = sum(1 for r in rows if (vroot / r["rel_path"]).exists())
print(f"    매니페스트 전체 {len(rows)}편 중 {found}편 확인 "
      f"({100*found/max(1,len(rows)):.1f}%)")

keep_src = {k for k, v in D["sources"].items() if v}
with resolve(droot, P["video_index"]).open(encoding="utf-8-sig") as f:
    gt_clips = [r["clip"] for r in csv.DictReader(f) if r["source"] in keep_src]
by_stem = {r["File_Name"].rsplit(".", 1)[0]: r for r in rows}
missing = [c for c in gt_clips if c not in by_stem or not (vroot / by_stem[c]["rel_path"]).exists()]

print(f"\n[3] ★ GT가 있는 {len(gt_clips)}클립의 영상 (학습에 실제로 필요한 것)")
print(f"    확인 {len(gt_clips)-len(missing)} / 누락 {len(missing)}")
if missing:
    print(f"    ⚠️ 누락 사이트 분포: "
          f"{dict(Counter(by_stem[c]['Folder'] for c in missing if c in by_stem))}")
    print("    누락 예시 (경로는 videos_dir 기준 상대경로):")
    for c in missing[:5]:
        rp = by_stem[c]["rel_path"] if c in by_stem else "(매니페스트에 없음)"
        print(f"      {c}  →  {rp}")
    print("\n    → Drive의 실제 폴더 구조가 rel_path 와 다르면 두 가지 방법이 있습니다:")
    print("       (a) config의 paths.videos_dir 를 실제 상위 폴더로 바꾼다")
    print("           예: --set paths.videos_dir=/content/drive/MyDrive/평두메_원본")
    print("       (b) Drive 폴더를 rel_path 구조(<사이트>/<카테고리>/<주야>/<파일>)에 맞춘다")
else:
    print("    O 전부 확인됨. 프레임 추출을 시작해도 됩니다.")

# --- 4~5. 환경 ----------------------------------------------------------------
print(f"\n[4] ffmpeg: {'사용 가능' if shutil.which('ffmpeg') else '없음 → OpenCV 폴백(느림)'}")

est_frames = len(gt_clips) * 30
print(f"\n[5] 예상 산출")
print(f"    gt_grid 프레임 약 {est_frames:,}장 (클립당 ~30장) ≈ {est_frames*0.25/1000:.1f} GB")
print(f"    policy 프레임(전체 {len(rows):,}편 × ~42장) ≈ "
      f"{len(rows)*42*0.25/1000:.1f} GB  ← 운영 추론용, 지금은 안 만들어도 됨")

print("\n다음 단계:")
print("  python -m camtrap.data.extract_frames --config <cfg> --mode gt_grid --limit 5")
print("  python  scripts/offset_check.py   --config <cfg>")
