"""STEP3 분류 서브패키지.

여기서 표준 구현체를 import 해 @register 가 실행되게 한다.
새 분류기를 추가하면 이 목록에 한 줄만 더한다(그 외 파이프라인은 손대지 않는다).
"""
from camtrap.classify.base import (  # noqa: F401
    BACKGROUND,
    UNKNOWN,
    Classifier,
    Prediction,
    available,
    build_classifier,
    register,
)

# 구현체 등록 (import 부작용으로 registry 에 들어간다)
from camtrap.classify import dino_knn      # noqa: F401  ★ 1순위
from camtrap.classify import timm_cls      # noqa: F401
from camtrap.classify import external_csv  # noqa: F401

__all__ = [
    "Classifier", "Prediction", "BACKGROUND", "UNKNOWN",
    "register", "available", "build_classifier",
]
