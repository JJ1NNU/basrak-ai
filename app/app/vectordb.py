"""승인된 크롭을 임베딩해 벡터 DB(모델) 새 버전을 만드는 모듈.

기존 버전 폴더는 절대 수정하지 않고, 항상 새 폴더에 복사본을 만든다
(잘못 반영해도 이전 버전으로 되돌릴 수 있게).
"""
import json
from pathlib import Path


def _line_width(W):
    """draw_result 와 같은 계산 - 크롭에서 그려진 박스 선을 잘라내기 위함"""
    return max(2, (W or 1920) // 350)


def load_crop(img_path, bbox, clean=True):
    """저장된 프레임 이미지에서 박스 영역을 잘라 PIL 이미지로.

    clean=True  : 아무것도 그려지지 않은 프레임. 박스 좌표 그대로 자른다.
                  이 좌표는 추론 때 크롭한 영역과 정확히 같으므로
                  DB 에 들어가는 벡터가 검색 때 쓰는 벡터와 같은 분포가 된다.
    clean=False : 박스 선이 그려진 프레임밖에 없는 경우(예전 실행).
                  선 굵기만큼 안쪽으로 줄여 자르지만 추론 때와 화소가 달라진다.
    """
    from PIL import Image
    im = Image.open(img_path).convert("RGB")
    x, y, w, h = bbox["x"], bbox["y"], bbox["w"], bbox["h"]
    if clean:
        x1, y1, x2, y2 = x, y, x + w, y + h
    else:
        s = _line_width(bbox.get("W")) + 2
        x1, y1, x2, y2 = x + s, y + s, x + w - s, y + h - s
        if x2 - x1 < 8 or y2 - y1 < 8:      # 너무 작아지면 원래 크기로
            x1, y1, x2, y2 = x, y, x + w, y + h
    return im.crop((max(0, x1), max(0, y1), min(im.width, x2), min(im.height, y2)))


class Embedder:
    """DINOv3 임베딩 (RealPipeline._embed_votes 와 같은 방식)"""

    def __init__(self, dino_dir, device=None):
        import torch
        from transformers import AutoModel, AutoImageProcessor
        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.processor = AutoImageProcessor.from_pretrained(str(dino_dir))
        self.model = AutoModel.from_pretrained(str(dino_dir)).to(self.device).eval()

    def embed(self, images, batch=32):
        import numpy as np
        torch = self.torch
        out = []
        with torch.no_grad():
            for i in range(0, len(images), batch):
                inp = self.processor(images=images[i:i + batch],
                                     return_tensors="pt").to(self.device)
                o = self.model(**inp)
                emb = torch.nn.functional.normalize(o.last_hidden_state[:, 0, :], dim=1)
                out.append(emb.cpu().numpy())
        return np.concatenate(out, 0)


def _mock_vectors(items, dim):
    """모의 모드용 가짜 벡터 - 같은 종끼리는 비슷하게 만들어 흐름 검증 가능"""
    import numpy as np
    rnd = np.random.default_rng(12345)
    protos = {}
    rows = []
    for it in items:
        sp = it["species"]
        if sp not in protos:
            protos[sp] = rnd.normal(size=dim)
        v = protos[sp] + rnd.normal(scale=0.3, size=dim)
        rows.append(v / (np.linalg.norm(v) or 1))
    return np.array(rows)


def merge_into_new_version(base_path, items, out_dir, policy,
                           embed_real, dino_dir=None):
    """base_path 모델에 items 크롭을 추가한 새 버전을 out_dir 에 만든다.

    items: [{"species": 클래스코드, "image": 프레임경로(없으면 None), "bbox": {...}}]
    policy: config.yaml 의 policy (replace_new_per_old 사용)
    embed_real: True 면 DINOv3 실제 임베딩, False 면 모의 벡터
    """
    import numpy as np
    base = Path(base_path)
    emb = np.load(base / "dino_emb.npy")
    lab = np.load(base / "dino_label.npy")
    classes = list(json.load(open(base / "dino_meta.json", encoding="utf-8"))["classes"])
    if emb.ndim != 2:
        raise ValueError("기존 dino_emb.npy 형식이 올바르지 않습니다")
    dim = emb.shape[1]

    # 1) 새 벡터
    if embed_real:
        e = Embedder(dino_dir)
        crops = [load_crop(it["image"], it["bbox"], it.get("clean", False))
                 for it in items]
        new_emb = e.embed(crops).astype(emb.dtype)
    else:
        new_emb = _mock_vectors(items, dim).astype(emb.dtype)

    # 2) 라벨 (모델에 없는 종은 신규 클래스로 추가)
    new_classes = []
    new_lab = []
    for it in items:
        sp = it["species"]
        if sp not in classes:
            classes.append(sp)
            new_classes.append(sp)
        new_lab.append(classes.index(sp))
    new_lab = np.array(new_lab, dtype=lab.dtype)

    # 3) 교체 정책: 기존 클래스에 신규 R개당 과거 벡터 1개 제거 (가장 오래된 것부터)
    removed = 0
    R = int(policy.get("replace_new_per_old", 0) or 0)
    if R > 0:
        from collections import Counter
        per_cls = Counter(int(l) for l in new_lab)
        drop = set()
        for li, n in per_cls.items():
            if classes[li] in new_classes:
                continue
            k = min(n // R, int((lab == li).sum()) - 1)   # 최소 1개는 남김
            if k > 0:
                drop.update(int(i) for i in np.where(lab == li)[0][:k])
        if drop:
            keep = np.array([i for i in range(len(lab)) if i not in drop])
            emb, lab, removed = emb[keep], lab[keep], len(drop)

    # 4) 저장
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "dino_emb.npy", np.concatenate([emb, new_emb], 0))
    np.save(out / "dino_label.npy", np.concatenate([lab, new_lab], 0))
    dirty = sum(1 for it in items if not it.get("clean", False))
    json.dump({"classes": classes, "base": str(base), "added": len(items),
               "removed": removed, "mock_vectors": not embed_real,
               "from_drawn_frames": dirty},
              open(out / "dino_meta.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    return {"n_vectors": int(len(lab) + len(new_lab)), "dim": int(dim),
            "added": len(items), "removed": removed, "new_classes": new_classes,
            "classes": classes, "mock": not embed_real}
