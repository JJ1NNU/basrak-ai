"""(c) 지도 이진 게이트 — DINO 임베딩 위 작은 MLP 로 '동물 vs 배경'을 판별.

동기(상담): 배경 판정은 nearest-neighbor(kNN)보다 **지도 판별 경계**가 나을 수 있다
(SpeciesNet 의 blank 도 kNN 이 아니라 지도 클래스다). 종 판정(open-set)은 kNN 이,
배경 게이트는 이 MLP 가 맡는 분업을 실험한다.

학습셋: 양성 = GT 동물박스 크롭(train 사이트), 음성 = finetuned MD 오탐 크롭(빈영상, train 사이트).
       → DINOv3 임베딩. 클래스 불균형(음성≫양성)은 pos_weight 로 보정.
평가: val 분할의 AUROC 로 조기종료. box단위 정식 평가는 eval_binary.py(--scorer gate).

⚠️ 누수: train 사이트에서만 학습. test 사이트(예: 위장=평두메1)는 fold 로 자동 제외.

사용:
  # 학습
  python -m camtrap.classify.binary_gate --config <cfg> --weights <MD.pt> --set run.fold=fold_C
  # 추론은 eval_binary.py --scorer gate --gate <저장된 gate.pt>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from camtrap.classify.crops import CropSpec
from camtrap.classify.dino_knn import _l2norm
from camtrap.classify.embedding import build_embedder, embed_stream_cached
from camtrap.data.crop_sources import (
    camouflage_clips, iter_gt_animal_crops, iter_md_fp_crops, load_manifest_rows,
    train_test_sites)
from camtrap.utils.common import load_config, resolve, set_seed, write_run_meta


class BinaryGate:
    """DINO 임베딩 → P(animal). 학습 가중치+메타를 한 파일로 저장/로드."""

    def __init__(self, in_dim=1024, hidden=256, normalize=True, model=None):
        import torch
        import torch.nn as nn
        self.torch, self.nn = torch, nn
        self.in_dim, self.hidden, self.normalize = in_dim, hidden, normalize
        self.dino_model = model
        self.net = nn.Sequential(
            nn.Linear(in_dim, hidden), nn.GELU(), nn.Dropout(0.2),
            nn.Linear(hidden, hidden), nn.GELU(), nn.Dropout(0.2),
            nn.Linear(hidden, 1))
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.net.to(self.device)

    def _prep(self, emb: np.ndarray):
        x = _l2norm(emb) if self.normalize else emb
        return self.torch.from_numpy(np.ascontiguousarray(x, np.float32)).to(self.device)

    def score(self, emb: np.ndarray) -> np.ndarray:
        """P(animal) in [0,1]. 높을수록 동물."""
        self.net.eval()
        with self.torch.no_grad():
            out = []
            for i in range(0, len(emb), 4096):
                logit = self.net(self._prep(emb[i:i + 4096])).squeeze(-1)
                out.append(self.torch.sigmoid(logit).cpu().numpy())
        return np.concatenate(out) if out else np.zeros((0,), np.float32)

    def save(self, path: str | Path, extra: dict | None = None):
        path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
        self.torch.save({"state_dict": self.net.state_dict(),
                         "in_dim": self.in_dim, "hidden": self.hidden,
                         "normalize": self.normalize, "dino_model": self.dino_model,
                         "extra": extra or {}}, path)

    @classmethod
    def load(cls, path: str | Path) -> "BinaryGate":
        import torch
        ck = torch.load(str(path), map_location="cpu")
        g = cls(in_dim=ck["in_dim"], hidden=ck["hidden"],
                normalize=ck["normalize"], model=ck.get("dino_model"))
        g.net.load_state_dict(ck["state_dict"]); g.net.to(g.device)
        return g


def _auroc(y, s):
    try:
        from sklearn.metrics import roc_auc_score
        return float(roc_auc_score(y, s))
    except Exception:
        order = np.argsort(-s); yy = y[order]
        P, N = yy.sum(), (1 - yy).sum()
        if P == 0 or N == 0:
            return float("nan")
        tpr = np.cumsum(yy) / P; fpr = np.cumsum(1 - yy) / N
        return float(np.trapz(tpr, fpr))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--weights", required=True, help="finetuned MD 가중치(.pt) — 음성(FP) 생성용")
    ap.add_argument("--set", nargs="*", default=[], dest="overrides")
    ap.add_argument("--limit-clips", type=int, default=0)
    args = ap.parse_args()

    cfg = load_config(args.config, args.overrides)
    seed = int(cfg["run"]["seed"])
    set_seed(seed, bool(cfg["run"].get("deterministic", True)))
    G = cfg.get("binary_gate", {}) or {}
    fold = cfg["run"]["fold"]
    train_sites, test_sites = train_test_sites(cfg, fold)
    print(f"[gate] fold={fold} · 학습사이트={train_sites} · 제외(test)={test_sites}")

    out_dir = Path(cfg["paths"]["output_root"]) / "binary_gate" / cfg["run"]["name"] / fold
    cache_dir = out_dir / "_cache"; cache_dir.mkdir(parents=True, exist_ok=True)
    spec = CropSpec.from_cfg(cfg)
    embedder = build_embedder(cfg)
    manifest = load_manifest_rows(cfg)
    camo = camouflage_clips(cfg, manifest)
    eb = int(cfg["classifier"]["dino"].get("embed_batch", 32))

    fe = int(G.get("embed_flush_every", 1000))
    emb_pos, _ = embed_stream_cached(
        embedder, iter_gt_animal_crops(cfg, train_sites, spec, camo),
        cache_dir, tag="gate_pos", batch=eb, flush_every=fe)
    emb_neg, _ = embed_stream_cached(
        embedder, iter_md_fp_crops(cfg, train_sites, args.weights, spec, cache_dir, camo,
                                   limit_clips=args.limit_clips),
        cache_dir, tag="gate_neg", batch=eb, flush_every=fe)
    print(f"\n[gate] 양성(GT 동물) {len(emb_pos)} · 음성(MD 오탐) {len(emb_neg)}")
    if len(emb_pos) < 10 or len(emb_neg) < 10:
        raise SystemExit("양성/음성 표본이 너무 적습니다(<10). 사이트/프레임/가중치를 확인하세요.")

    X = np.concatenate([emb_pos, emb_neg], 0).astype(np.float32)
    Y = np.concatenate([np.ones(len(emb_pos)), np.zeros(len(emb_neg))]).astype(np.float32)
    rng = np.random.default_rng(seed)
    perm = rng.permutation(len(X)); X, Y = X[perm], Y[perm]
    n_val = max(1, int(0.15 * len(X)))
    Xtr, Ytr, Xva, Yva = X[n_val:], Y[n_val:], X[:n_val], Y[:n_val]

    gate = BinaryGate(in_dim=X.shape[1], hidden=int(G.get("hidden", 256)),
                      normalize=bool(G.get("normalize", True)),
                      model=cfg["classifier"]["dino"].get("model"))
    import torch
    pos_w = torch.tensor([max(1.0, len(emb_neg) / max(1, len(emb_pos)))], device=gate.device)
    crit = torch.nn.BCEWithLogitsLoss(pos_weight=pos_w)
    opt = torch.optim.AdamW(gate.net.parameters(), lr=float(G.get("lr", 1e-3)),
                            weight_decay=float(G.get("weight_decay", 1e-4)))
    Xtr_t = gate._prep(Xtr); Ytr_t = torch.from_numpy(Ytr).to(gate.device)
    bs = int(G.get("batch", 512)); epochs = int(G.get("epochs", 60)); patience = int(G.get("patience", 8))
    best_auc, best_state, bad = -1.0, None, 0
    for ep in range(epochs):
        gate.net.train()
        idx = torch.randperm(len(Xtr_t), device=gate.device)
        for i in range(0, len(idx), bs):
            j = idx[i:i + bs]
            opt.zero_grad()
            logit = gate.net(Xtr_t[j]).squeeze(-1)
            loss = crit(logit, Ytr_t[j])
            loss.backward(); opt.step()
        auc = _auroc(Yva, gate.score(Xva))
        if auc > best_auc:
            best_auc, bad = auc, 0
            best_state = {k: v.detach().cpu().clone() for k, v in gate.net.state_dict().items()}
        else:
            bad += 1
        if (ep + 1) % 5 == 0 or bad == 0:
            print(f"    epoch {ep+1}: val AUROC {auc:.4f} (best {best_auc:.4f})")
        if bad >= patience:
            print(f"    조기종료 @epoch {ep+1}")
            break
    if best_state:
        gate.net.load_state_dict(best_state)

    gate_path = out_dir / "gate.pt"
    gate.save(gate_path, extra={"fold": fold, "train_sites": train_sites,
                                "n_pos": len(emb_pos), "n_neg": len(emb_neg),
                                "val_auroc": best_auc, "weights": args.weights,
                                "crop_spec": spec.__dict__})
    write_run_meta(cfg, out_dir, extra={"step": "binary_gate", "val_auroc": best_auc,
                                        "n_pos": len(emb_pos), "n_neg": len(emb_neg)})
    print(f"[gate] 완료 — val AUROC {best_auc:.4f}\n  저장: {gate_path}")
    print("  → 평가: eval_binary.py --scorer gate --gate <위 경로> (같은 fold 로 test 사이트에서)")


if __name__ == "__main__":
    main()
