"""STEP3 분류기 추상 인터페이스 + 레지스트리.

설계 원칙 (HANDOFF §2-3):
  **어떤 분류기든 config 한 줄(`classifier.type`)로 갈아끼울 수 있어야 한다.**
  파이프라인(검출→크롭→분류→집계)은 이 인터페이스에만 의존하고,
  구체 모델(DINO+벡터DB, timm, CLIP, 외부 CSV)은 아래 registry 에 등록만 하면 된다.

핵심 개념
  - 분류기는 **자기 네이티브 클래스**를 낸다(사용자 결정: 모델마다 유동적).
  - "배경/미학습" 판정은 두 축으로 나뉜다 (사용자 결정 반영):
      ① background : 검출기의 오탐(수풀·물·그림자). 벡터DB에 background 클래스를
                     넣어 kNN 이 직접 뽑게 하는 것을 1순위로 한다.
      ② unknown    : "동물이지만 학습되지 않은 종". 거리/마진 open-set 으로 거절.
    둘 다 config 로 켜고 끈다. 표준 라벨 문자열은 아래 상수를 쓴다.
  - 표준야장/매니페스트 범주로의 매핑은 여기서 하지 않는다. label_map.py 가 맡는다.
    분류기는 오직 네이티브 라벨만 책임진다(관심사 분리).

재현성: 분류기는 어떤 상태(가중치 지문·벡터DB 지문·임계값)를 썼는지
        `fingerprint()` 로 노출한다. run_meta.json 에 그대로 박힌다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Protocol, runtime_checkable

import numpy as np

# 표준 라벨 문자열 — 파이프라인 전역에서 이 상수만 쓴다(오타 방지).
BACKGROUND = "background"   # 검출 오탐(동물 아님)
UNKNOWN = "unknown"         # 동물이지만 미학습 종(open-set 거절)


@dataclass
class Prediction:
    """크롭 1개에 대한 분류 결과. dict 로도 변환 가능(HTML·CSV 직렬화용)."""
    label: str                       # 네이티브 라벨 또는 BACKGROUND/UNKNOWN
    prob: float                      # 대표 신뢰도 [0,1]
    topk: list[tuple[str, float]] = field(default_factory=list)  # [(label, score), ...]
    is_background: bool = False      # 검출 오탐으로 판정됨
    is_unknown: bool = False         # 미학습 종으로 판정됨
    extra: dict = field(default_factory=dict)  # 모델별 부가정보(거리, 이웃 등)

    def to_dict(self) -> dict:
        return {
            "label": self.label, "prob": round(float(self.prob), 4),
            "topk": [[l, round(float(s), 4)] for l, s in self.topk],
            "is_background": bool(self.is_background),
            "is_unknown": bool(self.is_unknown),
            "extra": self.extra,
        }


@runtime_checkable
class Classifier(Protocol):
    """모든 분류기가 만족해야 하는 최소 계약.

    predict 는 **BGR uint8 이미지 리스트**(crops.py 규약)를 받아
    같은 길이의 Prediction 리스트를 돌려준다. 배치 처리는 구현체 책임.
    """
    name: str
    classes: list[str]                     # 네이티브 클래스 목록(background 포함 가능)

    def predict(self, crops: list[np.ndarray]) -> list[Prediction]: ...
    def fingerprint(self) -> dict: ...     # 재현성 메타(가중치/벡터DB 지문·임계값)


# --------------------------------------------------------------------------- #
# 레지스트리 — classifier.type 문자열 → 빌더 함수
# --------------------------------------------------------------------------- #
_REGISTRY: dict[str, Callable[[dict], Classifier]] = {}


def register(name: str):
    """분류기 빌더를 등록하는 데코레이터.

    빌더 시그니처: build(cfg: dict) -> Classifier
      cfg 는 config 전체 dict. 구현체는 cfg['classifier'] 아래 자기 설정을 읽는다.
    """
    def deco(fn: Callable[[dict], Classifier]) -> Callable[[dict], Classifier]:
        key = name.lower()
        if key in _REGISTRY:
            raise KeyError(f"분류기 '{name}' 가 이미 등록되어 있습니다.")
        _REGISTRY[key] = fn
        return fn
    return deco


def available() -> list[str]:
    return sorted(_REGISTRY)


def build_classifier(cfg: dict) -> Classifier:
    """config.classifier.type 으로 분류기를 만든다.

    ⚠️ 구현체 모듈이 먼저 import 되어 register 데코레이터가 실행돼야 한다.
       classify/__init__.py 가 표준 구현체들을 import 한다.
    """
    ctype = str(cfg.get("classifier", {}).get("type", "")).lower()
    if not ctype:
        raise KeyError("config.classifier.type 이 비어 있습니다.")
    if ctype not in _REGISTRY:
        raise KeyError(
            f"등록되지 않은 분류기 '{ctype}'. 사용 가능: {available()}\n"
            "  새 분류기는 @register('이름') 데코레이터로 등록하고 "
            "classify/__init__.py 에서 import 하세요.")
    clf = _REGISTRY[ctype](cfg)
    # 계약 확인 — 잘못 구현하면 파이프라인 깊은 곳이 아니라 여기서 죽게 한다.
    for attr in ("name", "classes", "predict", "fingerprint"):
        if not hasattr(clf, attr):
            raise TypeError(f"분류기 '{ctype}' 에 '{attr}' 가 없습니다(Classifier 계약 위반).")
    return clf
