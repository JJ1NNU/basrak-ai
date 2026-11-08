"""MDV6 사전학습 가중치 해결.

순서: ① config.model.weights 로 명시된 경로 → ② weights_cache 의 .pt →
      ③ PytorchWildlife 자동 다운로드 → ④ 명시적 실패(사용자에게 경로 요구)

⚠️ PytorchWildlife / MegaDetector 패키지 API는 자주 바뀐다(프로젝트 규칙 8).
   그래서 자동 다운로드는 "되면 좋고" 수준으로만 의존하고, 실패해도
   .pt 경로 하나만 적으면 전체 파이프라인이 도는 구조로 만들었다.
"""
from __future__ import annotations

import shutil
from pathlib import Path


def resolve_weights(name: str, cache_dir: str | Path,
                    explicit: str | None = None) -> Path:
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)

    if explicit:
        p = Path(explicit)
        if not p.exists():
            raise FileNotFoundError(f"model.weights 경로가 없습니다: {p}")
        print(f"[weights] 명시 경로 사용: {p}")
        return p

    hit = sorted(cache.glob(f"*{name}*.pt")) or sorted(cache.glob("*rtdetr*.pt"))
    if hit:
        print(f"[weights] 캐시 사용: {hit[0]}")
        return hit[0]

    print(f"[weights] PytorchWildlife 로 '{name}' 다운로드 시도...")
    m = None
    try:
        from PytorchWildlife.models import detection as pw_detection
        try:
            m = pw_detection.MegaDetectorV6(version=name, device="cpu", pretrained=True)
        except TypeError:
            m = pw_detection.MegaDetectorV6(version=name)
    except Exception as e:
        raise RuntimeError(
            f"자동 다운로드 실패: {e}\n"
            "  → MegaDetector Model Zoo에서 .pt 를 직접 받아\n"
            f"     {cache} 에 두거나 config.model.weights 에 경로를 적으세요."
        ) from e

    for attr in ("model_path", "MD_weights", "weights", "ckpt_path"):
        p = getattr(m, attr, None)
        if isinstance(p, (str, Path)) and Path(p).exists():
            dst = cache / Path(p).name
            if not dst.exists():
                shutil.copy2(p, dst)
            print(f"[weights] 캐시에 저장: {dst}")
            return dst

    for root in (Path.home(), Path("/root"), Path.cwd()):
        found = sorted(root.rglob("*rtdetr*.pt"))
        if found:
            dst = cache / found[0].name
            shutil.copy2(found[0], dst)
            print(f"[weights] 캐시에 저장: {dst}")
            return dst

    raise RuntimeError(
        "가중치 파일 경로를 찾지 못했습니다. "
        "config.model.weights 에 .pt 절대경로를 직접 적으세요.")
