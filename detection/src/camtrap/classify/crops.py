"""검출 박스 → 분류용 크롭 생성. **크롭 규약을 config 로 노출한다** (HANDOFF §3-2).

왜 별도 모듈인가
  크롭 규약(패딩·정사각화·최소크기·리사이즈)은 kNN 성패에 **직접** 영향을 준다.
  벡터DB 를 만든 크롭 규약과 우리 크롭이 다르면 임베딩 분포가 어긋나 kNN 이 무의미해진다
  (HANDOFF §5-5). 그래서 규약을 코드에 숨기지 않고 config.crops 로 전부 드러낸다.
  외부 참조 모델은 det_pad 0.08 + 크롭 패딩 0.06 을 썼다 — 재현 시 맞춰야 한다.

좌표계
  입력 박스는 **원본 프레임 픽셀 좌표 xyxy** 다. 프레임 이미지는 BGR uint8(cv2).
  출력 크롭도 BGR uint8. 색공간 변환·정규화는 분류기 내부 책임(모델마다 다르므로).
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class CropSpec:
    """config.crops 를 담는 값 객체. 기본값은 외부 모델 규약을 참고한 보수적 출발점."""
    pad_frac: float = 0.06        # 박스 각 변을 이 비율만큼 바깥으로 확장. 문맥을 조금 준다.
                                  # 권장 0.04~0.10. ⚠️ 벡터DB 크롭 규약과 반드시 일치시킬 것.
    square: bool = True           # 정사각으로 만들고(짧은 변을 늘림) 리사이즈. DINO 입력이 정사각.
                                  # ⚠️ false 면 리사이즈에서 종횡비가 뭉개져 임베딩이 흔들린다.
    min_box_px: int = 8           # 짧은 변이 이 픽셀 미만인 박스는 크롭하지 않는다(None 반환).
                                  # 도메인 주의: <32px recall 이 원래 낮다(HANDOFF §1-4).
                                  # 너무 크게 잡으면 소형 개체를 통째로 버린다. 8~16 권장.
    resize: int = 224             # 분류기 입력 한 변. DINOv2 ViT-S/B = 224 가 표준.
                                  # ⚠️ 벡터DB 를 만든 해상도와 같아야 한다. 모르면 224로 두고 확인.
    interp: str = "area"          # 축소 보간. area(축소에 적합) | linear | cubic.
    to_rgb: bool = False          # True 면 크롭을 RGB 로 반환. 대부분 분류기가 내부에서 처리하므로
                                  # 기본 False(BGR). 헷갈리면 분류기 쪽에서 한 번만 변환한다.

    @classmethod
    def from_cfg(cls, cfg: dict) -> "CropSpec":
        c = dict(cfg.get("crops", {}) or {})
        return cls(**{k: c[k] for k in c if k in cls.__dataclass_fields__})


_INTERP = {"area": cv2.INTER_AREA, "linear": cv2.INTER_LINEAR, "cubic": cv2.INTER_CUBIC}


def _expand_and_square(x0, y0, x1, y1, W, H, pad_frac, square):
    bw, bh = x1 - x0, y1 - y0
    x0 -= bw * pad_frac; x1 += bw * pad_frac
    y0 -= bh * pad_frac; y1 += bh * pad_frac
    if square:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        side = max(x1 - x0, y1 - y0)
        x0, x1 = cx - side / 2, cx + side / 2
        y0, y1 = cy - side / 2, cy + side / 2
    # 프레임 경계로 클램프. 경계 잘림 개체는 정사각이 깨질 수 있으나 그대로 둔다
    # (검은 패딩보다 실제 배경 문맥이 임베딩에 낫다).
    x0 = int(round(max(0, x0))); y0 = int(round(max(0, y0)))
    x1 = int(round(min(W, x1))); y1 = int(round(min(H, y1)))
    return x0, y0, x1, y1


def crop_one(frame: np.ndarray, box: np.ndarray, spec: CropSpec) -> np.ndarray | None:
    """프레임(BGR) + 박스(xyxy 픽셀) → 크롭(BGR uint8). 너무 작으면 None."""
    H, W = frame.shape[:2]
    x0, y0, x1, y1 = [float(v) for v in box[:4]]
    if min(x1 - x0, y1 - y0) < spec.min_box_px:
        return None
    x0, y0, x1, y1 = _expand_and_square(x0, y0, x1, y1, W, H, spec.pad_frac, spec.square)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    patch = frame[y0:y1, x0:x1]
    if patch.size == 0:
        return None
    interp = _INTERP.get(spec.interp, cv2.INTER_AREA)
    patch = cv2.resize(patch, (spec.resize, spec.resize), interpolation=interp)
    if spec.to_rgb:
        patch = cv2.cvtColor(patch, cv2.COLOR_BGR2RGB)
    return patch


def crop_boxes(frame: np.ndarray, boxes: np.ndarray, spec: CropSpec
               ) -> tuple[list[np.ndarray], list[int]]:
    """여러 박스를 한 프레임에서 크롭. 반환: (크롭 리스트, 살아남은 박스 인덱스).

    인덱스를 함께 돌려주는 이유: 너무 작아 버려진 박스가 있어도
    크롭↔박스 대응이 어긋나지 않게 하기 위함(정렬 규약 — 프로젝트 실패모드).
    """
    crops, keep = [], []
    for i, b in enumerate(boxes):
        c = crop_one(frame, b, spec)
        if c is not None:
            crops.append(c); keep.append(i)
    return crops, keep
