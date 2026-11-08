"""외부 파이프라인 결과를 같은 채점 하네스로 받는 어댑터.

외부 모델(SAM3+DINO 등)은 크롭 단위가 아니라 **영상 단위 결과**를 낸다.
그래서 크롭을 분류하는 Classifier 계약이 아니라, **영상 단위 예측 테이블**을 로드해
eval_species 가 우리 결과와 똑같이 채점할 수 있게 한다(run.py 가 특별 분기).

기대 CSV 스키마(표준야장과 호환): 최소 `파일명, 종` / 선택 `신뢰도, 개체수, 상태`.
컬럼명은 config.classifier.external.columns 로 매핑(한글/영문 혼용 대비).
⚠️ 외부 모델 출력을 GT 로 쓰지 않는다(프로젝트 규칙). 이건 '예측'으로만 채점된다.
"""
from __future__ import annotations

import csv
from pathlib import Path

from camtrap.classify.base import register


class ExternalCsvPredictions:
    """크롭 분류기가 아니라 영상단위 예측 보관소. run.py 가 is_external 을 보고 분기."""
    name = "external_csv"
    is_external = True
    classes: list[str] = []

    def __init__(self, cfg: dict):
        c = cfg.get("classifier", {}).get("external", {})
        self.path = c.get("csv")
        cols = c.get("columns", {})
        self.col_file = cols.get("file", "파일명")
        self.col_species = cols.get("species", "종")
        self.col_conf = cols.get("conf", "신뢰도")
        self.col_count = cols.get("count", "개체수")
        self.col_status = cols.get("status", "상태")
        self.table: dict[str, dict] = {}
        if self.path:
            self.load(self.path)

    def load(self, path: str | Path) -> dict[str, dict]:
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"외부 예측 CSV 가 없습니다: {p}")
        with open(p, encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                fn = (row.get(self.col_file) or "").strip()
                if not fn:
                    continue
                self.table[fn] = {
                    "species": (row.get(self.col_species) or "").strip(),
                    "conf": _f(row.get(self.col_conf)),
                    "count": _i(row.get(self.col_count)),
                    "status": (row.get(self.col_status) or "").strip(),
                }
        self.classes = sorted({v["species"] for v in self.table.values() if v["species"]})
        return self.table

    def predict(self, crops):  # 계약 충족용 — 외부 모드에선 호출되지 않는다
        raise RuntimeError("external_csv 는 크롭을 분류하지 않습니다. "
                           "run.py 가 영상단위 예측을 직접 로드합니다.")

    def fingerprint(self) -> dict:
        return {"classifier": self.name, "csv": str(self.path),
                "n_clips": len(self.table), "n_species": len(self.classes)}


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _i(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


@register("external_csv")
def build(cfg: dict) -> ExternalCsvPredictions:
    return ExternalCsvPredictions(cfg)
