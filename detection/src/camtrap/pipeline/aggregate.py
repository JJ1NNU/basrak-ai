"""프레임별 크롭 예측 → 클립 1종 집계. **투표 규칙을 config 로 노출**한다(HANDOFF §3-2).

외부 모델 v5 는 `검출신뢰도 × 분류확률^1.5 × 면적비^0.5` 가중 투표 + 시계열 스무딩을 썼다.
우리도 같은 형태를 config.aggregate 로 노출하고 ablation 한다. 값은 강제하지 않는다.

핵심 규약 (프로젝트 규칙):
  · **개체 수를 박스 개수로 추론하지 않는다.** 기본 count_method='none'.
    max_frame_boxes 는 참고용이며 신뢰 불가로 명시 표시된다.
  · background 크롭은 종 투표에서 제외하고, 대신 **빈영상 판정**의 근거로 쓴다.
  · '동물 있음/없음' 결론은 전 구간을 본 뒤에만 낸다(early_stop 금지 — 평가시).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from camtrap.classify.base import BACKGROUND, UNKNOWN


@dataclass
class BoxPred:
    """한 프레임 한 박스의 집계 입력."""
    k: int                 # 1fps 격자 인덱스(프레임)
    box: list              # xyxy 픽셀
    det_conf: float        # 검출 신뢰도
    label: str             # 분류 네이티브 라벨(또는 BACKGROUND/UNKNOWN)
    prob: float            # 분류 신뢰도
    is_background: bool = False
    is_unknown: bool = False
    area_frac: float = 0.0 # 박스 면적 / 프레임 면적


@dataclass
class ClipResult:
    clip: str
    species: str                     # 최종 네이티브 종(또는 background/unknown)
    confidence: float
    count: int | None                # 개체수(기본 None — 박스 수로 추론 금지)
    status: str                      # 표준야장 상태(기본 '')
    is_empty: bool                   # 빈영상(배경)으로 판정
    n_frames: int = 0
    n_boxes: int = 0
    n_animal_boxes: int = 0          # background 제외 박스 수
    n_background_boxes: int = 0
    vote: dict = field(default_factory=dict)      # 종별 득표(정규화)
    count_note: str = ""             # 개체수 산정 방식·경고
    canonical: str = ""              # label_map 결과(선택)
    canonical_mapped: bool = False

    def to_row(self) -> dict:
        """표준야장 CSV 한 행: 파일명 / 종 / 신뢰도 / 개체수 / 상태."""
        return {
            "파일명": self.clip,
            "종": self.species,
            "신뢰도": round(float(self.confidence), 4),
            "개체수": "" if self.count is None else self.count,
            "상태": self.status,
        }


class Aggregator:
    def __init__(self, cfg: dict):
        a = cfg.get("aggregate", {}) or {}
        self.gamma = float(a.get("prob_exp", 1.5))         # 분류확률 지수
        self.beta = float(a.get("area_exp", 0.5))          # 면적비 지수
        self.use_det_conf = bool(a.get("use_det_conf", True))
        self.exclude_bg = bool(a.get("exclude_background_from_species", True))
        self.min_animal_boxes = int(a.get("min_animal_boxes", 1))  # 이 미만이면 빈영상
        self.empty_by = a.get("empty_rule", "no_animal_boxes")     # no_animal_boxes|bg_majority
        self.bg_majority_ratio = float(a.get("bg_majority_ratio", 0.5))
        self.count_method = a.get("count_method", "none")  # none|max_frame_boxes
        self.default_status = a.get("default_status", "")

    def _weight(self, bp: BoxPred) -> float:
        w = max(bp.prob, 1e-6) ** self.gamma
        if self.use_det_conf:
            w *= max(bp.det_conf, 1e-6)
        if self.beta:
            w *= max(bp.area_frac, 1e-6) ** self.beta
        return w

    def aggregate(self, clip: str, boxes: list[BoxPred], n_frames: int) -> ClipResult:
        n_bg = sum(1 for b in boxes if b.is_background)
        animal = [b for b in boxes if not (self.exclude_bg and b.is_background)]
        # 종별 가중 득표 (background/unknown 제외한 실제 종만 우세종 후보)
        votes: dict[str, float] = defaultdict(float)
        for b in animal:
            if b.label in (BACKGROUND, UNKNOWN):
                continue
            votes[b.label] += self._weight(b)
        total = sum(votes.values())
        norm = {k: v / total for k, v in sorted(votes.items(), key=lambda x: -x[1])} if total else {}

        n_animal_boxes = sum(1 for b in boxes if not b.is_background)

        # 빈영상 판정
        if self.empty_by == "bg_majority":
            is_empty = (len(boxes) > 0 and n_bg / max(len(boxes), 1) >= self.bg_majority_ratio) \
                       or n_animal_boxes < self.min_animal_boxes
        else:  # no_animal_boxes
            is_empty = n_animal_boxes < self.min_animal_boxes

        if is_empty or not norm:
            species, conf = (BACKGROUND if is_empty else UNKNOWN), 0.0
            if not is_empty and boxes:  # 동물 박스는 있으나 전부 unknown
                species = UNKNOWN
                conf = max((b.prob for b in boxes if b.is_unknown), default=0.0)
        else:
            species = next(iter(norm))
            conf = norm[species]

        count, note = self._estimate_count(boxes, species, is_empty)
        return ClipResult(
            clip=clip, species=species, confidence=conf, count=count,
            status=self.default_status, is_empty=is_empty, n_frames=n_frames,
            n_boxes=len(boxes), n_animal_boxes=n_animal_boxes, n_background_boxes=n_bg,
            vote={k: round(v, 4) for k, v in norm.items()}, count_note=note)

    def _estimate_count(self, boxes, species, is_empty):
        if is_empty or self.count_method == "none":
            return None, ("빈영상" if is_empty else
                          "개체수 미산정(박스 수 ≠ 개체수 — 트래킹 별도 과제)")
        if self.count_method == "max_frame_boxes":
            per_frame = defaultdict(int)
            for b in boxes:
                if b.label == species and not b.is_background:
                    per_frame[b.k] += 1
            c = max(per_frame.values(), default=0)
            return c, "⚠️ 프레임당 최대 박스 수 — 가려짐·중복으로 부정확(참고용)"
        return None, "알 수 없는 count_method"
