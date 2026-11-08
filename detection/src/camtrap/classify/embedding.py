"""DINO 임베딩 공용 유틸 — (a)(b)(c) 가 같은 임베더·규약을 쓰도록.

dino_knn._DinoEmbedder 를 그대로 재사용한다(같은 모델·풀링이어야 벡터DB kNN 과 정합).
crop 스트림을 배치로 흘려 임베딩만 남기고 크롭은 버린다(메모리 절약).

★ Colab 세션 끊김 대비(규칙 10): embed_stream_cached 는 임베딩을 N개마다 디스크에 저장하고,
  중단 후 재실행하면 이미 임베딩한 만큼 건너뛰고 이어간다. 크롭 스트림이 결정적(정렬된 프레임·
  검출 캐시)이라 순서가 재현되므로 "앞의 n개 건너뛰기"가 안전하다.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from camtrap.classify.dino_knn import _DinoEmbedder, _l2norm


def build_embedder(cfg: dict) -> _DinoEmbedder:
    d = cfg.get("classifier", {}).get("dino", {})
    return _DinoEmbedder(
        model=d.get("model", "facebook/dinov3-vitl16-pretrain-lvd1689m"),
        source=d.get("source", "hf"),
        device=d.get("device", "auto"),
        weights=d.get("weights"),
        pooling=d.get("pooling", "cls"))


def embed_stream(embedder: _DinoEmbedder, crop_meta_iter, batch: int = 32,
                 normalize: bool = False) -> tuple[np.ndarray, list[dict]]:
    """(crop, meta) 스트림 → (emb[N,D] float32, metas[N]). 캐시 없음(짧은 작업용)."""
    embs, metas, buf = [], [], []

    def flush():
        if not buf:
            return
        e = embedder.embed([c for c, _ in buf], batch)
        embs.append(e.astype(np.float32))
        metas.extend(m for _, m in buf)
        buf.clear()

    for crop, meta in crop_meta_iter:
        buf.append((crop, meta))
        if len(buf) >= batch:
            flush()
    flush()
    if not embs:
        return np.zeros((0, 1), np.float32), metas
    out = np.concatenate(embs, 0)
    return (_l2norm(out) if normalize else out), metas


def embed_stream_cached(embedder: _DinoEmbedder, crop_meta_iter, cache_dir, tag: str,
                        batch: int = 32, flush_every: int = 1000, normalize: bool = False
                        ) -> tuple[np.ndarray, list[dict]]:
    """★ 재개형 임베딩. cache_dir 에 emb_{tag}.npy / meta_{tag}.json / emb_{tag}.done 저장.

    · 이미 .done 이 있으면 완료본을 그대로 반환(재임베딩 없음).
    · 중간까지 저장돼 있으면 그만큼 스트림을 건너뛰고 이어서 임베딩한다.
    · flush_every 개마다 디스크에 저장. KeyboardInterrupt(세션 끊김/중단)에도 저장 후 재-raise.
    ⚠️ 같은 tag 는 같은 입력(가중치·사이트·det_conf)에만 써야 한다(순서 재현 전제).
    """
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    emb_fp = cache_dir / f"emb_{tag}.npy"
    meta_fp = cache_dir / f"meta_{tag}.json"
    done_fp = cache_dir / f"emb_{tag}.done"

    metas: list[dict] = []
    parts: list[np.ndarray] = []
    if emb_fp.exists() and meta_fp.exists():
        base = np.load(emb_fp)
        metas = json.loads(meta_fp.read_text(encoding="utf-8"))
        parts.append(base)
        if len(base) != len(metas):          # 손상 시 안전하게 초기화
            print(f"    [{tag}] ⚠️ 캐시 불일치 → 새로 시작")
            parts, metas = [], []
    if done_fp.exists() and parts:
        print(f"    [{tag}] 임베딩 완료본 재사용 {len(metas)}개")
        out = np.concatenate(parts, 0)
        return (_l2norm(out) if normalize else out), metas

    n_done = len(metas)
    if n_done:
        print(f"    [{tag}] 이어받기: {n_done}개 완료 → 건너뛰고 계속")

    def save():
        allemb = np.concatenate(parts, 0) if parts else np.zeros((0, 1), np.float32)
        np.save(emb_fp, allemb)
        meta_fp.write_text(json.dumps(metas, ensure_ascii=False), encoding="utf-8")

    buf, seen = [], 0
    try:
        for crop, meta in crop_meta_iter:
            seen += 1
            if seen <= n_done:                # 이미 임베딩된 크롭 건너뜀(재현 순서)
                continue
            buf.append((crop, meta))
            if len(buf) >= flush_every:
                parts.append(embedder.embed([c for c, _ in buf], batch).astype(np.float32))
                metas.extend(m for _, m in buf); buf = []
                save()
                print(f"    [{tag}] {len(metas)}개 저장...", end="\r")
        if buf:
            parts.append(embedder.embed([c for c, _ in buf], batch).astype(np.float32))
            metas.extend(m for _, m in buf); buf = []
        save()
    except KeyboardInterrupt:
        if buf:
            parts.append(embedder.embed([c for c, _ in buf], batch).astype(np.float32))
            metas.extend(m for _, m in buf)
        save()
        print(f"\n    [{tag}] ⏸ 중단 — {len(metas)}개까지 저장. 셀을 다시 실행하면 이어갑니다.")
        raise
    done_fp.write_text("done", encoding="utf-8")
    out = np.concatenate(parts, 0) if parts else np.zeros((0, 1), np.float32)
    print(f"    [{tag}] 임베딩 완료 {len(metas)}개")
    return (_l2norm(out) if normalize else out), metas
