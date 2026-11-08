"""벡터DB 누수 점검 — 벡터DB 배경/종 크롭이 우리 평두메 클립에서 왔는지, 그리고
그 클립이 평가 test fold 에 들어가는지 대조한다.

배경: dino_meta.json 의 paths 에 `bgsam_RCNX0153_0_001_1.jpg` 처럼 RCNX 평두메 클립명이
보인다(배경 크롭이 우리 영상에서 파생). 그 클립이 fold 의 test 사이트에 있으면,
그 클립에 대한 분류 평가(특히 빈영상 제거율)는 **누수**다(HANDOFF §3-1).

이건 하드 실패가 아니라 **경고**다. 결과를 보고: ① 누수 클립을 평가에서 제외하거나
② 벡터DB 에서 해당 클립 크롭을 빼고 재구축하거나 ③ 리포트에 누수 범위를 명시한다.

사용:
  python scripts/check_vectordb_leakage.py --config configs/exp/pipeline_dino_knn_v1.yaml \
         --meta $DATA_ROOT/vectordb/dino_meta.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from camtrap.pipeline.run import read_manifest          # noqa: E402
from camtrap.utils.common import load_config, resolve   # noqa: E402

# 평두메 클립 id 패턴. 필요시 확장.
CLIP_RE = re.compile(r"(RCNX\d{3,5}_\d+)")
# 소스가 다른 명명(예: 05040373)도 잡고 싶으면 여기 추가한다.
NUM_RE = re.compile(r"(?<![A-Za-z0-9])(\d{8})(?![0-9])")


def clips_in_paths(paths: list[str]) -> set[str]:
    out = set()
    for p in paths:
        m = CLIP_RE.search(p)
        if m:
            out.add(m.group(1))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--meta", required=True, help="dino_meta.json (paths 포함)")
    ap.add_argument("--set", nargs="*", default=[], dest="overrides")
    args = ap.parse_args()

    cfg = load_config(args.config, args.overrides)
    meta = json.loads(Path(args.meta).read_text(encoding="utf-8"))
    db_clips = clips_in_paths(meta.get("paths", []))
    print(f"[leakage] 벡터DB 경로에서 발견된 평두메 클립: {len(db_clips)}개")
    if not db_clips:
        print("  RCNX 패턴 클립이 없습니다(종 크롭은 외부 데이터셋일 수 있음). 배경만 재확인.")

    manifest = read_manifest(resolve(Path(cfg["paths"]["data_root"]),
                                     cfg["paths"]["manifest_csv"]))
    clip2site = {c: m["site"] for c, m in manifest.items()}

    # DB 클립이 매니페스트/사이트 어디에 속하나
    matched = {c: clip2site.get(c, "?(매니페스트에 없음)") for c in db_clips}
    from collections import Counter
    by_site = Counter(matched.values())
    print("  DB 클립의 사이트 분포:", dict(by_site))

    # fold 별 누수: test 사이트 클립과 DB 클립의 교집합
    print("\n[leakage] fold 별 test 누수 (test 클립 ∩ DB 클립):")
    folds = cfg["data"]["split"]["folds"]
    for fold, spec in folds.items():
        sites = set(spec["test"])
        test_clips = {c for c, s in clip2site.items() if s in sites}
        leaked = sorted(test_clips & db_clips)
        flag = "⚠️ 누수" if leaked else "clean"
        print(f"  {fold} (test={sorted(sites)}): test클립 {len(test_clips)} · "
              f"누수 {len(leaked)}편 [{flag}]")
        for c in leaked[:20]:
            print(f"      - {c}")
        if len(leaked) > 20:
            print(f"      ... 외 {len(leaked)-20}편")

    print("\n권고: 누수 클립은 eval 에서 제외(eval 옵션)하거나, 리포트에 누수 범위를 명시하라.")
    print("      종 크롭 출처가 외부 데이터셋(예: woodpecker=DARJEELING/DOWNY)이면 종 kNN 은")
    print("      비누수지만, 배경 kNN 은 평두메 파생이라 빈영상 제거율 해석에 주의가 필요하다.")


if __name__ == "__main__":
    main()
