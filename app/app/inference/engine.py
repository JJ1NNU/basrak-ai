"""C1: 서버 모드 — 같은 프로세스의 GPU 엔진(gpu_server)으로 판독.

gpu_server 가 켜질 때 attach(provider) 로 엔진을 건넨다. provider() 는
{"stage1": fn(frames, W, H) → 프레임별 [{bx, sc, votes}], "classes": [...], "version": "v1.0", "gpu": "이름"}
을 돌려주고, 모델을 불러오는 중이면 ServerUnavailable 을 낸다. stage1 은 엔진 잠금 안에서 돈다
(원격 PC 의 /v1/jobs 판독 · 학습과 GPU 를 한 번에 하나씩 나눠 쓴다).

판독 규칙(스무딩 · 우세종 · 포유류 우선권 · 비침 · 신뢰도)은 RealPipeline 그대로 — 원격 판독(remote.py)과
같은 모양의 1단계 결과를 받으므로 PC 판독 · 원격 판독 · 서버 판독의 결과가 같다.
"""
from collections import Counter

from ..pipeline import RealPipeline
from .remote import ServerUnavailable

_PROVIDER = {"fn": None, "ops": None}


def attach(provider):
    _PROVIDER["fn"] = provider


def attach_ops(ops):
    """S6: AI 관리(17 · 18)가 쓰는 GPU 서버 함수 묶음(gpu_server.server.Ops) — 서버 모드에서만"""
    _PROVIDER["ops"] = ops


def ops():
    return _PROVIDER["ops"]


def attached() -> bool:
    return _PROVIDER["fn"] is not None


def engine() -> dict:
    fn = _PROVIDER["fn"]
    if fn is None:
        raise ServerUnavailable("GPU 엔진이 연결되지 않았습니다")
    return fn()


class EnginePipeline(RealPipeline):
    name = "서버"

    def __init__(self, model_path, opts):
        from pathlib import Path
        self.model_path = Path(model_path or ".")
        self.opts = opts
        self.version = None
        self._loaded = False

    def _set_classes(self, classes, version=None):
        self.classes = list(classes)
        self.cls2idx = {c: i for i, c in enumerate(self.classes)}
        self.bg_idx = self.cls2idx.get("background", 0)
        self.version = version

    def load(self, *_a, **_k):
        e = engine()
        self._set_classes(e["classes"], e["version"])
        self._loaded = True
        return f"{e.get('gpu') or 'GPU'} · {e['version']}"

    def _stage1(self, frames, W, H, tmp):
        e = engine()
        res = e["stage1"](frames, W, H)          # {"version", "classes", "frames"} — 잠금 안에서 한 번에
        if res["classes"] != getattr(self, "classes", None) or res["version"] != self.version:
            self._set_classes(res["classes"], res["version"])
        rows = res["frames"]
        return [[(tuple(d["bx"]), d["sc"], Counter({int(k): int(n) for k, n in d["votes"]}))
                 for d in row] for row in rows]
