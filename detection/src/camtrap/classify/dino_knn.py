"""★ 1순위 분류기: DINOv3 임베딩 + 커스텀 벡터DB kNN.

파이프라인: 크롭 → DINOv3 임베딩 → L2 정규화 → 벡터DB 코사인 kNN 투표 → 라벨.

이 프로젝트 벡터DB(확인됨):
  dino_emb.npy   (39439, 1024) float32 임베딩
  dino_label.npy (39439,)      int64 클래스 ID
  dino_meta.json {'classes':[이름 21개], 'model':'facebook/dinov3-vitl16-pretrain-lvd1689m',
                  'paths':[...출처(런타임 불필요, 누수점검용)...]}
  클래스 21개: background, badger, bear, dove, duck, gorani, hare, heron_egret, leopardcat,
              marten, pheasant, raccoondog, raptor, roedeer, small_songbird, squirrel,
              weasel, wildboar, woodpecker, heron_reflection, night_duck

배경/미학습 판정 (사용자 결정):
  ① 벡터DB 에 background/heron_reflection 클래스가 있으면 kNN 이 직접 뽑는다(1순위).
  ② open_set: top-1 유사도가 sim_threshold 미만이거나 top-2 마진이 작으면 거절.

확인 필요(HANDOFF §5): 임베딩 풀링(cls/pooler/mean)이 벡터DB 제작 방식과 일치해야 한다.
  기본 cls. 불일치 시 kNN 이 조용히 어긋난다.
"""
from __future__ import annotations

import hashlib
import json
import pickle
from collections import defaultdict
from pathlib import Path

import numpy as np

from camtrap.classify.base import BACKGROUND, UNKNOWN, Prediction, register


# --------------------------------------------------------------------------- #
# 벡터DB 로더 — emb + label(int) + meta(classes) 삼종 + 기타 포맷 자동감지
# --------------------------------------------------------------------------- #
def load_vector_db(path: str | Path, labels_path: str | Path | None = None,
                   meta_path: str | Path | None = None
                   ) -> tuple[np.ndarray, list[str], dict]:
    """벡터DB → (vectors[N,D] float32, labels[N] str, meta).

    ★ 실제 포맷: dino_emb.npy(벡터) + dino_label.npy(정수) + dino_meta.json(classes/model).
      labels_path 로 정수 라벨을, meta_path 로 classes(정수→이름)를 준다.
      정수 라벨은 meta['classes'] 로 이름 문자열로 변환된다.
    그 외: .npz(키 자동) / .pkl / .faiss 도 자동 판별한다.
    """
    p = Path(path)
    if not p.exists():
        # 진단: 상위 폴더가 있으면 그 안에 뭐가 있는지, 없으면 어디까지 존재하는지 보여준다.
        parent = p.parent
        if parent.exists():
            here = sorted(x.name for x in parent.iterdir())[:40]
            hint = f"  상위 폴더({parent}) 안의 파일: {here}"
        else:
            exist = p
            while exist != exist.parent and not exist.exists():
                exist = exist.parent
            hint = (f"  상위 폴더({parent})도 없습니다. 실제로 존재하는 최상위 경로: {exist}\n"
                    f"  → Drive 마운트 여부와 폴더 이름(대소문자·띄어쓰기)을 확인하세요.")
        raise FileNotFoundError(
            f"벡터DB 파일이 없습니다: {p}\n{hint}\n"
            "  ⚠️ Colab 은 코드를 GitHub 에서 clone 하며 dino_emb.npy(161MB)는 .gitignore 로\n"
            "     제외됩니다. 벡터DB 3파일은 **Drive 의 이 경로**에 직접 두어야 합니다.\n"
            "  config.classifier.dino.vector_db 또는 노트북 VECDB_DIR 을 실제 위치로 맞추세요.")
    suf = p.suffix.lower()
    vectors = raw_labels = None

    if suf == ".npz":
        z = np.load(p, allow_pickle=True)
        vkey = next((k for k in ("embeddings", "vectors", "X", "feats", "features") if k in z), None)
        lkey = next((k for k in ("labels", "y", "names", "classes") if k in z), None)
        if vkey is None:
            raise KeyError(f".npz 안에서 벡터 배열을 못 찾았습니다. 키: {list(z.keys())}")
        vectors = np.asarray(z[vkey])
        raw_labels = np.asarray(z[lkey]) if lkey else None

    elif suf == ".npy":
        vectors = np.load(p, allow_pickle=True)
        if isinstance(vectors, np.ndarray) and vectors.dtype == object:
            raise ValueError(".npy 가 object 배열입니다. dict/pickle 이면 .pkl 로 저장하세요.")

    elif suf in (".pkl", ".pickle", ".npb"):
        with open(p, "rb") as fh:
            obj = pickle.load(fh)
        if isinstance(obj, dict):
            vkey = next((k for k in ("vectors", "embeddings", "X", "feats") if k in obj), None)
            lkey = next((k for k in ("labels", "y", "names", "classes") if k in obj), None)
            if vkey is None:
                raise KeyError(f"pickle dict 에서 벡터를 못 찾음. 키: {list(obj)}")
            vectors = np.asarray(obj[vkey])
            raw_labels = np.asarray(obj[lkey]) if lkey else None
        elif isinstance(obj, (tuple, list)) and len(obj) == 2:
            vectors, raw_labels = np.asarray(obj[0]), np.asarray(obj[1])
        else:
            raise ValueError(f"해석할 수 없는 pickle 구조: {type(obj)}")

    elif suf in (".faiss", ".index"):
        try:
            import faiss
        except ImportError as e:
            raise RuntimeError("faiss 인덱스인데 faiss 가 설치되지 않았습니다.") from e
        index = faiss.read_index(str(p))
        vectors = index.reconstruct_n(0, index.ntotal)
    else:
        raise ValueError(f"알 수 없는 벡터DB 확장자 '{suf}'. 지원: .npy/.npz/.pkl/.faiss.")

    # 메타(classes / model / paths)
    dbmeta: dict = {}
    if meta_path is None:
        cand = p.with_name("dino_meta.json")
        meta_path = cand if cand.exists() else None
    if meta_path and Path(meta_path).exists():
        dbmeta = json.loads(Path(meta_path).read_text(encoding="utf-8"))

    # 라벨 로드
    if raw_labels is None:
        lp = Path(labels_path) if labels_path else _guess_labels_sidecar(p)
        if lp is None or not Path(lp).exists():
            raise FileNotFoundError(
                "라벨을 찾지 못했습니다. classifier.dino.labels_path 로 지정하세요.")
        raw_labels = (np.load(lp, allow_pickle=True) if Path(lp).suffix == ".npy"
                      else np.asarray(_load_labels(lp)))

    # 정수 라벨 → 이름 (meta['classes'])
    classes_list = dbmeta.get("classes")
    raw_labels = np.asarray(raw_labels)
    if np.issubdtype(raw_labels.dtype, np.integer):
        if not classes_list:
            raise ValueError(
                "라벨이 정수인데 클래스 이름표가 없습니다. "
                "classifier.dino.meta_path 에 classes 를 담은 meta.json 을 지정하세요.")
        labels = [str(classes_list[int(i)]) for i in raw_labels]
    else:
        labels = [str(x) for x in raw_labels]

    vectors = np.ascontiguousarray(vectors, dtype=np.float32)
    if vectors.ndim != 2:
        raise ValueError(f"벡터 배열이 2D 가 아닙니다: shape={vectors.shape}")
    if len(labels) != len(vectors):
        raise ValueError(f"벡터 수({len(vectors)}) ≠ 라벨 수({len(labels)}). 정렬 오류 의심.")

    meta = {
        "n_vectors": int(len(vectors)),
        "dim": int(vectors.shape[1]),
        "n_classes": int(len(set(labels))),
        "class_counts": {c: int(n) for c, n in
                         sorted(_counts(labels).items(), key=lambda x: -x[1])},
        "source_file": str(p),
        "db_hash": _file_hash(p),
        "db_model": dbmeta.get("model"),
        "classes": classes_list,
        "n_provenance_paths": len(dbmeta.get("paths", [])) or None,
    }
    return vectors, labels, meta


def _guess_labels_sidecar(vec_path: Path):
    base = str(vec_path.with_suffix("")) if vec_path.suffix else str(vec_path)
    for ext in (".labels.npy", ".labels.txt", ".labels.json", "_labels.npy",
                "_labels.txt", "_labels.json", "_label.npy"):
        c = Path(base + ext)
        if c.exists():
            return c
    # dino_emb.npy 옆의 dino_label.npy 관례
    cand = vec_path.with_name(vec_path.name.replace("emb", "label"))
    return cand if cand.exists() else None


def _load_labels(lp: str | Path) -> list[str]:
    lp = Path(lp)
    if lp.suffix == ".npy":
        return [str(x) for x in np.load(lp, allow_pickle=True)]
    if lp.suffix == ".json":
        return [str(x) for x in json.loads(lp.read_text(encoding="utf-8"))]
    return [ln.strip() for ln in lp.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _counts(labels):
    d = defaultdict(int)
    for x in labels:
        d[x] += 1
    return d


def _file_hash(p: Path) -> str:
    h = hashlib.sha256()
    h.update(str(p.stat().st_size).encode())
    with open(p, "rb") as fh:
        h.update(fh.read(1 << 20))
    return h.hexdigest()[:16]


# --------------------------------------------------------------------------- #
# DINOv3 임베딩 백엔드 — lazy import
# --------------------------------------------------------------------------- #
class _DinoEmbedder:
    """DINOv3 임베딩. source='hf'(transformers) 가 기본.

    풀링: cls=last_hidden_state[:,0] | pooler=pooler_output | mean=패치 평균.
    벡터DB 제작 방식과 일치해야 kNN 이 성립한다(§확인필요).
    torch_hub(dinov2)·timm 경로도 남겨 다른 백본 실험이 가능하다.
    """
    def __init__(self, model: str, source: str, device: str,
                 weights: str | None, pooling: str = "cls"):
        self.model_name, self.source, self.device_str = model, source, device
        self.weights, self.pooling = weights, pooling
        self._m = None
        self._proc = None

    def _lazy(self):
        if self._m is not None:
            return
        import torch
        self.torch = torch
        self.device = ("cuda" if (self.device_str == "auto" and torch.cuda.is_available())
                       else (self.device_str if self.device_str != "auto" else "cpu"))
        if self.source == "hf":
            from transformers import AutoImageProcessor, AutoModel
            import os as _os
            # ★ DINOv3 는 gated repo. HF 토큰을 env(HF_TOKEN)나 login()에서 받는다.
            tok = _os.environ.get("HF_TOKEN") or _os.environ.get("HUGGING_FACE_HUB_TOKEN")
            kw = {"token": tok} if tok else {}
            # 로컬에 미리 받아둔 폴더 경로를 model 로 줘도 된다(오프라인/gated 우회).
            try:
                self._proc = AutoImageProcessor.from_pretrained(self.model_name, **kw)
            except Exception as e:
                raise RuntimeError(
                    f"DINOv3 processor 로드 실패: {e}\n"
                    "  gated repo 입니다. ① huggingface.co 에서 모델 접근 승인 요청 →\n"
                    "  ② HF 토큰 발급 → ③ 노트북에서 huggingface_hub.login(토큰) 또는\n"
                    "     os.environ['HF_TOKEN']=토큰 설정. 또는 로컬 경로를 dino.model 에 지정."
                ) from e
            self._m = AutoModel.from_pretrained(self.model_name, **kw)
        elif self.source == "torch_hub":
            self._m = torch.hub.load("facebookresearch/dinov2", self.model_name)
        elif self.source == "timm":
            import timm
            self._m = timm.create_model(self.model_name, pretrained=(self.weights is None),
                                        num_classes=0)
            if self.weights:
                sd = torch.load(self.weights, map_location="cpu")
                self._m.load_state_dict(sd.get("model", sd), strict=False)
        else:
            raise ValueError(f"dino.source 는 hf|torch_hub|timm 중 하나: {self.source}")
        self._m.eval().to(self.device)
        self._mean = torch.tensor([0.485, 0.456, 0.406], device=self.device).view(1, 3, 1, 1)
        self._std = torch.tensor([0.229, 0.224, 0.225], device=self.device).view(1, 3, 1, 1)

    def _pool(self, out):
        if self.pooling == "pooler" and getattr(out, "pooler_output", None) is not None:
            return out.pooler_output
        hs = out.last_hidden_state if hasattr(out, "last_hidden_state") else out
        if self.pooling == "mean":
            return hs[:, 1:].mean(dim=1)
        return hs[:, 0]

    def embed(self, crops_bgr: list[np.ndarray], batch: int) -> np.ndarray:
        self._lazy()
        torch = self.torch
        out = []
        with torch.no_grad():
            for i in range(0, len(crops_bgr), batch):
                chunk = crops_bgr[i:i + batch]
                rgb = [np.ascontiguousarray(c[:, :, ::-1]) for c in chunk]
                if self.source == "hf":
                    inp = self._proc(images=rgb, return_tensors="pt").to(self.device)
                    feat = self._pool(self._m(**inp))
                else:
                    arr = np.stack(rgb).astype(np.float32) / 255.0
                    t = torch.from_numpy(arr).permute(0, 3, 1, 2).to(self.device)
                    t = (t - self._mean) / self._std
                    res = self._m(t)
                    feat = res[0] if isinstance(res, (tuple, list)) else res
                out.append(feat.float().cpu().numpy())
        return np.concatenate(out, 0) if out else np.zeros((0, 1), np.float32)


def _l2norm(x: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(x, axis=1, keepdims=True)
    return x / np.clip(n, 1e-12, None)


# --------------------------------------------------------------------------- #
# 분류기 본체
# --------------------------------------------------------------------------- #
class DinoKnnClassifier:
    name = "dino_knn"

    def __init__(self, cfg: dict):
        c = cfg.get("classifier", {})
        d = c.get("dino", {})
        k = c.get("knn", {})
        self.batch = int(d.get("embed_batch", 32))
        self.embedder = _DinoEmbedder(
            model=d.get("model", "facebook/dinov3-vitl16-pretrain-lvd1689m"),
            source=d.get("source", "hf"),
            device=d.get("device", "auto"),
            weights=d.get("weights"),
            pooling=d.get("pooling", "cls"))
        self.vectors, self.labels, self.db_meta = load_vector_db(
            d["vector_db"], d.get("labels_path"), d.get("meta_path"))
        self.vectors = _l2norm(self.vectors)
        self.label_arr = np.asarray(self.labels)
        self.k = int(k.get("k", 10))
        self.background_labels = set(k.get("background_labels",
                                     [BACKGROUND, "heron_reflection"]))
        # ★ 하드네거티브 수확 서브타입(background_00..)도 배경으로 인식(prefix).
        self.background_prefixes = tuple(k.get("background_prefixes", ["background", "bg_"]))
        self.sim_threshold = float(k.get("sim_threshold", 0.0))
        self.margin_threshold = float(k.get("margin_threshold", 0.0))
        self.open_set_label = k.get("open_set_label", UNKNOWN)
        self.weighted = bool(k.get("weighted_vote", True))
        self.classes = sorted(set(self.labels))
        self._db_has_bg = any(self._is_bg(l) for l in set(self.labels))
        db_model = self.db_meta.get("db_model")
        if db_model and db_model != self.embedder.model_name:
            print(f"⚠️ [dino_knn] config 모델({self.embedder.model_name}) ≠ "
                  f"벡터DB 제작 모델({db_model}). kNN 이 무효일 수 있습니다.")
        if not self._db_has_bg:
            print("⚠️ [dino_knn] 벡터DB 에 background 계열 클래스가 없습니다. "
                  "빈영상 제거는 knn.sim_threshold(open-set)로만 가능합니다.")

    def _is_bg(self, label: str) -> bool:
        l = str(label)
        return (l in self.background_labels) or l.startswith(self.background_prefixes)

    def _knn_one(self, sims: np.ndarray) -> Prediction:
        kk = min(self.k, len(sims))
        idx = np.argpartition(-sims, kk - 1)[:kk]
        idx = idx[np.argsort(-sims[idx])]
        neigh_lbl, neigh_sim = self.label_arr[idx], sims[idx]
        votes: dict[str, float] = defaultdict(float)
        for l, s in zip(neigh_lbl, neigh_sim):
            votes[str(l)] += float(s) if self.weighted else 1.0
        ranked = sorted(votes.items(), key=lambda x: -x[1])
        total = sum(v for _, v in ranked) or 1.0
        topk = [(l, v / total) for l, v in ranked][:5]
        top1_lbl, top1_share = topk[0]
        top1_sim = float(neigh_sim[0])
        margin = topk[0][1] - (topk[1][1] if len(topk) > 1 else 0.0)

        pred = Prediction(label=top1_lbl, prob=top1_share, topk=topk,
                          extra={"top1_sim": round(top1_sim, 4),
                                 "margin": round(margin, 4),
                                 "neighbors": [str(x) for x in neigh_lbl.tolist()]})
        if self._is_bg(top1_lbl):
            pred.is_background = True
            pred.label = BACKGROUND
        if self.sim_threshold > 0 and top1_sim < self.sim_threshold:
            pred.label = self.open_set_label
            pred.is_background = (self.open_set_label == BACKGROUND)
            pred.is_unknown = (self.open_set_label == UNKNOWN)
        elif self.margin_threshold > 0 and margin < self.margin_threshold and not pred.is_background:
            pred.label = self.open_set_label
            pred.is_unknown = (self.open_set_label == UNKNOWN)
            pred.is_background = (self.open_set_label == BACKGROUND)
        return pred

    def predict(self, crops: list[np.ndarray]) -> list[Prediction]:
        if not crops:
            return []
        emb = _l2norm(self.embedder.embed(crops, self.batch))
        if emb.shape[1] != self.vectors.shape[1]:
            raise ValueError(
                f"임베딩 차원({emb.shape[1]}) ≠ 벡터DB 차원({self.vectors.shape[1]}). "
                "DINO 모델이 벡터DB 를 만든 모델과 다릅니다(HANDOFF §5-3). "
                "config.classifier.dino.model 을 맞추세요.")
        sims_all = emb @ self.vectors.T
        return [self._knn_one(sims_all[i]) for i in range(len(crops))]

    def fingerprint(self) -> dict:
        db_model = self.db_meta.get("db_model")
        model_match = (db_model is None) or (db_model == self.embedder.model_name)
        return {
            "classifier": self.name,
            "dino_model": self.embedder.model_name,
            "dino_source": self.embedder.source,
            "dino_pooling": self.embedder.pooling,
            "db_built_with_model": db_model,
            "model_matches_db": model_match,
            "vector_db": self.db_meta,
            "knn": {"k": self.k, "weighted": self.weighted,
                    "sim_threshold": self.sim_threshold,
                    "margin_threshold": self.margin_threshold,
                    "open_set_label": self.open_set_label,
                    "db_has_background": self._db_has_bg},
            "warning": ("벡터DB 배경 크롭이 평두메 파생이면 그 클립 평가는 누수"
                        "(HANDOFF §3-1). scripts/check_vectordb_leakage.py 로 확인."),
        }


@register("dino_knn")
def build(cfg: dict) -> DinoKnnClassifier:
    return DinoKnnClassifier(cfg)
