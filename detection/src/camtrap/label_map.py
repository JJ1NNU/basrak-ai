"""네이티브 분류 라벨 → 표준 범주 매핑 계층 (사용자 결정 반영).

분류기는 자기 네이티브 클래스를 낸다(모델마다 유동적). 채점은 사람이 눈으로 하되,
**매니페스트 4범주 / KNPS 표준야장**으로의 자동 매핑이 있으면 영상단위 자동채점의
보조가 된다. 그 매핑을 코드에 박지 않고 config.label_map 으로 노출한다.

매니페스트 GT 범주(HANDOFF §3-1): 조류 / 고라니_노루 / 중형포유류 / 멧돼지 / 동물 없음.
  · 중형포유류 = 담비·족제비·삵·너구리 혼합(세부 구분 없음). 세부 종은 이 범주로 접혀 채점된다.
  · '동물 없음' = background 예측과 대응.

매핑 규칙 우선순위:
  1) config.label_map.rules 의 정확 일치(native → canonical)
  2) config.label_map.keywords 의 부분문자열 규칙(예: 'duck'·'오리'·'왜가리' → 조류)
  3) 어느 것도 안 맞으면 canonical = native 그대로 두고 'unmapped' 로 표시
     (사람 채점용 HTML 에는 네이티브가 그대로 보인다)
"""
from __future__ import annotations

from camtrap.classify.base import BACKGROUND, UNKNOWN

# 매니페스트 표준 범주(채점 축). 순서 고정(혼동행렬 축).
MANIFEST_CATEGORIES = ["조류", "고라니_노루", "중형포유류", "멧돼지", "동물 없음", UNKNOWN]

# 참고용 기본 키워드(사용자가 config 로 덮어쓸 수 있는 출발점일 뿐, 강제 아님).
_DEFAULT_KEYWORDS = {
    "조류": ["bird", "duck", "heron", "egret", "조류", "오리", "왜가리", "백로", "새"],
    "고라니_노루": ["water_deer", "roe_deer", "deer", "고라니", "노루"],
    "멧돼지": ["boar", "wild_boar", "pig", "멧돼지"],
    "중형포유류": ["marten", "weasel", "leopard_cat", "raccoon_dog", "badger",
               "담비", "족제비", "삵", "너구리", "오소리"],
    "동물 없음": [BACKGROUND, "bg", "empty", "배경"],
}


class LabelMapper:
    def __init__(self, cfg: dict):
        lm = cfg.get("label_map", {}) or {}
        self.enabled = bool(lm.get("enabled", True))
        self.rules = {str(k): str(v) for k, v in (lm.get("rules") or {}).items()}
        kw = lm.get("keywords")
        self.keywords = kw if kw is not None else _DEFAULT_KEYWORDS
        # 소문자 키워드 사전
        self._kw = {cat: [w.lower() for w in words] for cat, words in self.keywords.items()}
        self.categories = lm.get("categories", MANIFEST_CATEGORIES)

    def to_canonical(self, native: str) -> tuple[str, bool]:
        """native 라벨 → (canonical 범주, mapped?). mapped=False 면 매핑 실패."""
        if not self.enabled:
            return native, False
        # 배경 계열(background / background_00.. / bg_ / heron_reflection)은 '동물 없음'
        if native in (BACKGROUND,) or native.startswith(("background", "bg_")) \
                or native == "heron_reflection":
            return "동물 없음", True
        if native in (UNKNOWN,):
            return UNKNOWN, True
        if native in self.rules:
            return self.rules[native], True
        low = native.lower()
        for cat, words in self._kw.items():
            if any(w in low for w in words):
                return cat, True
        return native, False   # 매핑 실패 — 네이티브 유지

    def fingerprint(self) -> dict:
        return {"enabled": self.enabled, "n_rules": len(self.rules),
                "n_keyword_cats": len(self._kw), "categories": self.categories}
