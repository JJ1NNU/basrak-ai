"""2번째 구현체(골격): 일반 CNN/ViT 파인튜닝 분류기 (timm).

`dino_knn` 과 **완전히 같은 Classifier 계약**을 만족한다 → config 한 줄로 교체 가능.
파인튜닝 학습 루프는 별도 작업(분류 학습 데이터가 있어야 한다)이라 여기선 **추론만** 구현.
가중치·클래스 목록은 config.classifier.timm 로 노출한다.

open-set: kNN 처럼 이웃 거리가 없으므로 **softmax 최대확률 임계값**으로 거절한다
(max_prob < prob_threshold → unknown/background). 폐쇄집합 과적합 경계용(우선순위 2).
"""
from __future__ import annotations

import numpy as np

from camtrap.classify.base import BACKGROUND, UNKNOWN, Prediction, register


class TimmClassifier:
    name = "timm_finetune"

    def __init__(self, cfg: dict):
        c = cfg.get("classifier", {})
        t = c.get("timm", {})
        self.model_name = t.get("model", "convnext_tiny")
        self.weights = t.get("weights")            # 파인튜닝 .pt (필수)
        self.classes = list(t.get("classes", []))  # 학습 시 클래스 순서와 일치해야 함
        self.resize = int(t.get("resize", 224))
        self.batch = int(t.get("batch", 32))
        self.device_str = t.get("device", "auto")
        self.prob_threshold = float(t.get("prob_threshold", 0.0))  # 0 → open-set 끔
        self.open_set_label = t.get("open_set_label", UNKNOWN)
        self.background_labels = set(t.get("background_labels", [BACKGROUND, "배경"]))
        self._m = None
        if not self.classes:
            raise ValueError("classifier.timm.classes 가 비었습니다(학습 클래스 순서 필요).")

    def _lazy(self):
        if self._m is not None:
            return
        import timm
        import torch
        self.torch = torch
        self.device = ("cuda" if (self.device_str == "auto" and torch.cuda.is_available())
                       else (self.device_str if self.device_str != "auto" else "cpu"))
        self._m = timm.create_model(self.model_name, pretrained=False,
                                    num_classes=len(self.classes))
        if self.weights:
            sd = torch.load(self.weights, map_location="cpu")
            self._m.load_state_dict(sd.get("model", sd), strict=False)
        self._m.eval().to(self.device)
        self._mean = torch.tensor([0.485, 0.456, 0.406], device=self.device).view(1, 3, 1, 1)
        self._std = torch.tensor([0.229, 0.224, 0.225], device=self.device).view(1, 3, 1, 1)

    def predict(self, crops: list[np.ndarray]) -> list[Prediction]:
        if not crops:
            return []
        self._lazy()
        torch = self.torch
        preds: list[Prediction] = []
        with torch.no_grad():
            for i in range(0, len(crops), self.batch):
                chunk = crops[i:i + self.batch]
                arr = np.stack([c[:, :, ::-1] for c in chunk]).astype(np.float32) / 255.0
                x = torch.from_numpy(arr).permute(0, 3, 1, 2).to(self.device)
                x = (x - self._mean) / self._std
                logits = self._m(x)
                probs = logits.softmax(1).cpu().numpy()
                for row in probs:
                    order = np.argsort(-row)[:5]
                    topk = [(self.classes[j], float(row[j])) for j in order]
                    lbl, p = topk[0]
                    pr = Prediction(label=lbl, prob=p, topk=topk)
                    if lbl in self.background_labels:
                        pr.is_background = True; pr.label = BACKGROUND
                    if self.prob_threshold > 0 and p < self.prob_threshold and not pr.is_background:
                        pr.label = self.open_set_label
                        pr.is_unknown = (self.open_set_label == UNKNOWN)
                        pr.is_background = (self.open_set_label == BACKGROUND)
                    preds.append(pr)
        return preds

    def fingerprint(self) -> dict:
        return {"classifier": self.name, "model": self.model_name,
                "weights": self.weights, "classes": self.classes,
                "prob_threshold": self.prob_threshold}


@register("timm_finetune")
def build(cfg: dict) -> TimmClassifier:
    return TimmClassifier(cfg)
