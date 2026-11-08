"""공통 유틸: config 로딩 / 경로 해석 / seed 고정 / 재현성 메타 / GT 프레임명 파싱.

경로 하드코딩 금지 규칙의 단일 진입점. 모든 스크립트가 여기를 통과한다.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import random
import re
import subprocess
import sys
from pathlib import Path

import yaml

_ENV_RE = re.compile(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)\}")


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #
def _expand(obj):
    if isinstance(obj, str):
        def sub(m):
            v = os.environ.get(m.group(1))
            if v is None:
                raise RuntimeError(
                    f"환경변수 {m.group(1)} 가 없습니다. "
                    "노트북 1번 셀에서 DATA_ROOT / OUTPUT_ROOT / SCRATCH 를 설정하세요."
                )
            return v
        return _ENV_RE.sub(sub, obj)
    if isinstance(obj, dict):
        return {k: _expand(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_expand(v) for v in obj]
    return obj


def load_config(path: str | Path, overrides: list[str] | None = None) -> dict:
    """YAML 로드 + ${env:VAR} 치환 + `a.b.c=value` CLI 오버라이드."""
    cfg = _expand(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
    for ov in overrides or []:
        if not ov or "=" not in ov:
            continue
        key, _, val = ov.partition("=")
        node, parts = cfg, key.split(".")
        for p in parts[:-1]:
            if p not in node:
                raise KeyError(f"--set 키가 config에 없습니다: {key}")
            node = node[p]
        try:
            node[parts[-1]] = yaml.safe_load(val)
        except Exception:
            node[parts[-1]] = val
    cfg["_config_path"] = str(path)
    cfg["_overrides"] = list(overrides or [])
    return cfg


def resolve(root: str | Path, rel: str | Path) -> Path:
    """rel 이 절대경로면 그대로, 아니면 root 기준 상대경로."""
    p = Path(rel)
    return p if p.is_absolute() else Path(root) / p


# --------------------------------------------------------------------------- #
# GT 프레임명 → (clip, 1fps 격자 인덱스 k)
# --------------------------------------------------------------------------- #
_RF_RE = re.compile(r"^(?P<clip>.+?)_MP4-(?P<idx>\d+)_jpg\.rf\.[0-9A-Za-z]+\.jpg$")
_PLAIN_RE = re.compile(r"^(?P<clip>.+)_(?P<idx>\d{3,5})\.(?:jpg|jpeg|png)$", re.I)
# mammal_batch(X-AnyLabeling) 규약: {clip}_{i:04d}s.jpg — 인덱스 뒤에 s 가 붙는다
_SUFFIX_S_RE = re.compile(r"^(?P<clip>.+)_(?P<idx>\d{3,5})s\.(?:jpg|jpeg|png)$", re.I)


def parse_gt_frame(file_name: str, source: str, offset_map: dict[str, int]) -> int | None:
    """골드셋 COCO의 file_name 에서 1fps 격자 인덱스 k(1-based)를 뽑는다.

    coco_detection / result : {clip}_{i:04d}.jpg           (i는 1부터)
    bird (Roboflow)         : {clip}_MP4-{i:04d}_jpg.rf.{HASH}.jpg (i는 0부터)

    k = i + offset[source].  offset은 config data.frame_index.offset 에서 온다.
    ★ 해시는 재현 불가능하므로 파일명 직접 매칭은 성립하지 않는다.
    """
    m = _RF_RE.match(file_name) or _SUFFIX_S_RE.match(file_name) or _PLAIN_RE.match(file_name)
    if not m:
        return None
    return int(m.group("idx")) + int(offset_map.get(source, 0))


def grid_frame_name(clip: str, k: int) -> str:
    """extract_frames --mode gt_grid 이 쓰는 정규 파일명. k는 1-based."""
    return f"{clip}_{k:04d}.jpg"


# --------------------------------------------------------------------------- #
# 재현성
# --------------------------------------------------------------------------- #
def set_seed(seed: int, deterministic: bool = True) -> None:
    """재현성 3종 ②. torch 가 없는 환경(외부 CSV 평가 전용 등)에서도 동작한다."""
    import numpy as np

    random.seed(seed)
    np.random.seed(seed)
    os.environ["PYTHONHASHSEED"] = str(seed)
    try:
        import torch
    except ImportError:
        # 외부 예측 CSV만 채점하는 경우 GPU/torch 가 필요 없다. 조용히 넘어간다.
        return
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    if deterministic:
        torch.backends.cudnn.deterministic = True
        torch.backends.cudnn.benchmark = False
        os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")


def _sh(cmd: list[str]) -> str:
    try:
        return subprocess.check_output(cmd, stderr=subprocess.DEVNULL, text=True).strip()
    except Exception:
        return "unavailable"


def _lookup(cfg: dict, dotted: str):
    for cand in (dotted, f"data.{dotted}", f"paths.{dotted}", f"run.{dotted}"):
        node, ok = cfg, True
        for p in cand.split("."):
            if isinstance(node, dict) and p in node:
                node = node[p]
            else:
                ok = False
                break
        if ok:
            return node
    return None


def dataset_hash(cfg: dict, extra_files: list[Path] | None = None) -> str:
    """데이터 정의가 조금이라도 바뀌면 값이 달라지도록 만든 지문."""
    h = hashlib.sha256()
    for key in cfg.get("repro", {}).get("dataset_hash_on", []):
        h.update(json.dumps(_lookup(cfg, key), sort_keys=True,
                            ensure_ascii=False, default=str).encode())
    for f in extra_files or []:
        p = Path(f)
        if p.exists():
            h.update(str(p.stat().st_size).encode())
            with open(p, "rb") as fh:
                h.update(fh.read(1 << 20))
    return h.hexdigest()[:16]


def write_run_meta(cfg: dict, out_dir: Path, extra: dict | None = None) -> Path:
    """재현성 3종 ③ — config·git hash·환경정보를 결과와 함께 저장."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    meta: dict = {
        "config": {k: v for k, v in cfg.items()},
        "git_hash": _sh(["git", "rev-parse", "HEAD"]),
        "git_dirty": _sh(["git", "status", "--porcelain"]) not in ("", "unavailable"),
        "python": sys.version,
        "platform": platform.platform(),
        "timestamp": __import__("datetime").datetime.now().astimezone().isoformat(),
    }
    try:
        import torch
        meta.update(
            torch=torch.__version__, cuda=torch.version.cuda,
            gpu_name=torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu",
            gpu_mem_gb=round(torch.cuda.get_device_properties(0).total_memory / 1e9, 1)
            if torch.cuda.is_available() else 0)
    except Exception:
        meta["torch"] = "unavailable"
    try:
        import ultralytics
        meta["ultralytics_version"] = ultralytics.__version__
    except Exception:
        meta["ultralytics_version"] = "unavailable"
    meta["package_freeze"] = _sh([sys.executable, "-m", "pip", "freeze"]).splitlines()
    meta.update(extra or {})
    p = out_dir / "run_meta.json"
    p.write_text(json.dumps(meta, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return p
