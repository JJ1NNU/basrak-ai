"""GPU 서버 설정 — data 폴더의 server_config.yaml 하나(코드 업데이트와 무관하게 남는다).

찾는 순서: 환경변수 CAMTRAP_GPU_CONFIG → C:\\camtrap-gpu\\data\\server_config.yaml → ./server_config.yaml
"""
import os
from pathlib import Path

import yaml

DEFAULTS = {
    "listen": {"host": "127.0.0.1", "port": 8100},
    "engine": "real",                 # real | mock(시험용)
    "data_dir": "",                   # 비우면 설정 파일이 있는 폴더
    "models": {"sam_checkpoint": "", "dino_model_dir": "", "initial_db": "",
               "initial_version": "v1.0"},
    "keys": {"client": [], "admin": []},
    "pipeline": {"sam_conf": 0.65, "det_pad": 0.08, "det_nms_iou": 0.6, "det_nms_ioa": 0.8,
                 "crop_pad": 0.06, "knn_k": 10, "emb_batch": 32,
                 "sam_imgsz": None},          # C1: SAM3 입력 크기 — 비우면 ultralytics 기본값(640 → 644)
    "train": {"replace_new_per_old": 2},
    "hours": "평일 09:00-18:00",      # 화면의 「판독 대기」 안내용(서버가 막지는 않는다)
    "limits": {"max_frames_per_job": 64, "max_items_per_job": 5000, "job_keep_min": 120},
    # C1: 서버 중심 — server = 웹 · DB · 로그인 · 보관소 · 판독 작업자까지(기본) / gpu = 예전처럼 판독 API 만
    "mode": "server",
    "archive_root": "",               # 보관소. 비우면 <설치 폴더>\archive (지금 C:\camtrap-gpu\archive)
    "storage": {"warn_free_gb": 20, "stop_free_gb": 2},   # 20GB 아래 관리자 알림 · 2GB 아래 받기 멈춤
    "worker": {"threads": 1},         # 판독 작업자 수(같은 프로세스)
    "app": {},                        # 앱 설정을 더 바꿀 때(app/config.py server_view 참고)
}

# 코드 업데이트(zip)에 넣어 보낼 수 있는 설정 — server_config.yaml 은 방문해야 고칠 수 있어서
# (관리자 · SYSTEM 만 읽기) 보관소 위치 같은 값은 releases\<이름>\server_overrides.yaml 로 덮는다.
OVERRIDE_KEYS = ("mode", "archive_root", "storage", "worker", "pipeline", "hours")


def _merge(a, b):
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = _merge(a[k], v) if isinstance(v, dict) and isinstance(a.get(k), dict) else v
    return out


def config_path() -> Path:
    env = os.environ.get("CAMTRAP_GPU_CONFIG")
    if env:
        return Path(env)
    for p in (Path("C:/camtrap-gpu/data/server_config.yaml"), Path("server_config.yaml")):
        if p.exists():
            return p
    return Path("server_config.yaml")


def load() -> dict:
    p = config_path()
    raw = {}
    if p.exists():
        with open(p, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    c = _merge(DEFAULTS, raw)
    ov = _overrides()
    if ov:
        c = _merge(c, {k: v for k, v in ov.items() if k in OVERRIDE_KEYS})
        c["_overrides"] = sorted(k for k in ov if k in OVERRIDE_KEYS)
    c["_path"] = str(p)
    c["data_dir"] = str(Path(c["data_dir"] or p.parent).resolve())
    return c


def _overrides() -> dict:
    """지금 코드 폴더(releases\\<이름>)의 server_overrides.yaml — 업데이트 zip 최상위에 넣어 보낸다"""
    p = Path(__file__).resolve().parent.parent / "server_overrides.yaml"
    if not p.exists():
        return {}
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def app_config(c: dict) -> dict:
    """앱(app/config.py)이 읽을 설정 — 설정 파일 하나에서 나온 값 그대로(덮어쓰기 반영)"""
    keys = ("mode", "archive_root", "storage", "worker", "pipeline", "models", "listen", "engine", "app", "data_dir")
    return {k: c[k] for k in keys if k in c}
