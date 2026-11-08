"""클립 결과 → 표준야장 CSV (파일명 / 종 / 신뢰도 / 개체수 / 상태).

label_map 이 활성이면 canonical(매니페스트 범주) 컬럼도 함께 낸다(선택적 자동채점 보조).
CSV 는 utf-8-sig 로 저장한다(Excel 한글 호환).
"""
from __future__ import annotations

import csv
from pathlib import Path

from camtrap.pipeline.aggregate import ClipResult


STANDARD_COLUMNS = ["파일명", "종", "신뢰도", "개체수", "상태"]


def write_standard_csv(results: list[ClipResult], out_path: str | Path,
                       include_canonical: bool = True) -> Path:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cols = list(STANDARD_COLUMNS)
    if include_canonical and any(r.canonical for r in results):
        cols += ["표준범주(자동)", "매핑성공"]
    with open(out, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in sorted(results, key=lambda x: x.clip):
            row = r.to_row()
            if include_canonical and any(x.canonical for x in results):
                row["표준범주(자동)"] = r.canonical or ""
                row["매핑성공"] = "Y" if r.canonical_mapped else "N"
            w.writerow(row)
    return out


def write_details_json(results: list[ClipResult], per_clip_frames: dict,
                       out_path: str | Path) -> Path:
    """HTML 리포트가 읽을 상세(프레임·박스·예측). 무거우므로 별도 파일."""
    import json
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "clips": [
            {
                "clip": r.clip, "species": r.species, "confidence": r.confidence,
                "count": r.count, "status": r.status, "is_empty": r.is_empty,
                "n_frames": r.n_frames, "n_boxes": r.n_boxes,
                "n_animal_boxes": r.n_animal_boxes,
                "n_background_boxes": r.n_background_boxes, "vote": r.vote,
                "count_note": r.count_note, "canonical": r.canonical,
                "canonical_mapped": r.canonical_mapped,
                "frames": per_clip_frames.get(r.clip, []),
            }
            for r in results
        ]
    }
    out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return out
