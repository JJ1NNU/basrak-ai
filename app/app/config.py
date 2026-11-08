import os, re, yaml
from pathlib import Path

_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def _is_abs(p: str) -> bool:
    """OS와 무관하게 절대경로 판정 (Windows 드라이브 문자 포함)"""
    return Path(p).is_absolute() or bool(_DRIVE.match(str(p)))

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = os.environ.get("CAMTRAP_CONFIG", str(ROOT / "config.yaml"))


# C1: 앱 판독 규칙 기본값(config.template.yaml 과 같은 값 — 코드 안 기본값과도 같다)
APP_PIPELINE_DEFAULTS = {"fps_sample": 1, "mock_max_frames": 30}
STORAGE_DEFAULTS = {"warn_free_gb": 20, "stop_free_gb": 2}


def _merge(a, b):
    out = dict(a or {})
    for k, v in (b or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def server_view(raw: dict, path: str) -> dict:
    """C1: GPU 서버 설정(server_config.yaml — listen · keys · models …)을 앱 설정 모양으로.
    설정은 서버 폴더의 파일 한 곳: DB · 보관소 · 주소가 모두 여기서 나온다(공단 서버로 옮길 때 이 파일만)."""
    data = Path(raw.get("data_dir") or Path(path).resolve().parent)
    root = Path(os.environ.get("CAMTRAP_GPU_ROOT") or data.parent)
    m = raw.get("models") or {}
    L = raw.get("listen") or {}
    app = {
        "env_name": "CamTrap Review",
        "base_dir": str(data),
        "mode": raw.get("mode") or "server",
        "archive_root": raw.get("archive_root") or str(root / "archive"),
        "archive_default": str(root / "archive"),   # 설치 기본 위치 — archive_root 를 바꾼 뒤 옛 프레임 찾기
        "storage": _merge(STORAGE_DEFAULTS, raw.get("storage")),
        "worker": raw.get("worker") or {"threads": 1},
        "paths": {"work_dir": "app", "video_root": "app/media", "models_dir": "app/models",
                  "dino_model_dir": m.get("dino_model_dir") or "", "sam_checkpoint": m.get("sam_checkpoint") or ""},
        "server": {"host": L.get("host", "127.0.0.1"), "port": L.get("port", 8010),
                   "mock_pipeline": raw.get("engine") == "mock", "default_frame_mode": "all"},
        "pipeline": _merge(APP_PIPELINE_DEFAULTS, raw.get("pipeline")),
        "inference": {"backend": "engine"},       # 같은 프로세스의 GPU 엔진(gpu_server)
        "policy": {},
    }
    return _merge(app, raw.get("app"))            # server_config.yaml 의 app: 칸이 있으면 그 값이 우선


class Config:
    def __init__(self, path: str):
        sv = os.environ.get("CAMTRAP_SERVER_CONF")
        if sv:                        # C1: GPU 서버(gpu_server)가 켠 서버 모드 — 서버 설정 파일 하나에서 나온 값
            import json
            self.raw = server_view(json.loads(sv), path)
        else:
            with open(path, encoding="utf-8") as f:
                self.raw = yaml.safe_load(f) or {}
        self.path = path
        b = self.raw.get("base_dir") or "."
        # 0827: 상대경로 base_dir 는 config.yaml 이 있는 폴더 기준 (exe 옆 config 면 exe 폴더 기준)
        #       → "." / ".." 로 쓰면 USB·다른 PC 로 폴더째 옮겨도 그대로 동작
        self.base_dir = Path(b) if _is_abs(b) else (Path(path).resolve().parent / b).resolve()

    def import_root(self, p) -> Path:
        """runs.import_path → 실제 폴더. 0827: 상대경로는 base_dir 기준, 절대경로가 없으면
        base_dir/<폴더명> 또는 base_dir 상위/<폴더명> 에서 찾는다 (다른 PC 로 옮긴 경우)."""
        p = str(p)
        if not _is_abs(p):
            return (self.base_dir / p).resolve()
        q = Path(p)
        if q.exists():
            return q
        for cand in (self.base_dir / q.name, self.base_dir.parent / q.name):
            if cand.exists():
                return cand.resolve()
        return q

    def _yaml_p(self, key, default=None):
        v = self.raw.get("paths", {}).get(key, default)
        if not v:
            return None
        return Path(v) if _is_abs(v) else (self.base_dir / v)

    def _p(self, key, default=None):
        """앱에서 저장한 값(DB) 우선, 없으면 config.yaml 값"""
        try:
            from . import settings as _st
            if key in _st.EDITABLE:
                ov = _st.get(self._db_path_fixed(), key)
                if ov:
                    return Path(ov) if _is_abs(ov) else (self.base_dir / ov)
        except Exception:
            pass
        return self._yaml_p(key, default)

    def _db_path_fixed(self):
        """DB 위치는 yaml 로만 결정 (override 대상 아님)"""
        return self._yaml_p("work_dir", "work") / "camtrap.db"

    def is_overridden(self, key) -> bool:
        try:
            from . import settings as _st
            return bool(_st.get(self._db_path_fixed(), key))
        except Exception:
            return False

    # --- 기본 ---
    @property
    def env_name(self): return self.raw.get("env_name", "unknown")

    # --- 경로 ---
    @property
    def work_dir(self): return self._yaml_p("work_dir", "work")
    @property
    def video_root(self): return self._p("video_root", "videos")
    @property
    def video_root2(self): return self._p("video_root2")
    @property
    def models_dir(self): return self._p("models_dir", "models")

    # 0831: [작업 선택]에서 고를 수 있는 입력 폴더 후보.
    #   서버 배포에서는 작업자가 임의 경로를 못 넣게 하고, 관리자가 여기 지정한
    #   폴더(또는 그 하위)만 실행할 수 있다. api.create_run 이 이 목록으로 검사한다.
    VIDEO_ROOT_KEYS = (("video_root", "영상 폴더 1"), ("video_root2", "영상 폴더 2"))

    def video_roots(self) -> list:
        out, seen = [], set()
        for key, title in self.VIDEO_ROOT_KEYS:
            p = self._p(key)
            if not p:
                continue
            key_s = str(Path(p).resolve()).lower()
            if key_s in seen:
                continue
            seen.add(key_s)
            out.append({"key": key, "title": title,
                        "label": Path(p).name or str(p), "path": str(p)})
        return out

    @property
    def dino_model_dir(self): return self._p("dino_model_dir")
    @property
    def sam_checkpoint(self): return self._p("sam_checkpoint")

    @property
    def initial_model(self):
        p = self._p("initial_model_path")
        if not p:
            return None
        pa = self.raw.get("paths", {})
        return {
            "path": str(p),
            "name": pa.get("initial_model_name", "model"),
            "version": pa.get("initial_model_version", "v1"),
        }

    @property
    def db_path(self): return self.work_dir / "camtrap.db"
    @property
    def frames_dir(self): return self.work_dir / "frames"
    @property
    def crops_dir(self): return self.work_dir / "crops"

    # --- 서버 ---
    @property
    def host(self): return self.raw["server"]["host"]
    @property
    def port(self): return int(self.raw["server"]["port"])
    @property
    def mock_pipeline(self): return bool(self.raw["server"].get("mock_pipeline", True))
    @property
    def default_frame_mode(self):
        """0826: [① 실행] 프레임 옵션 기본값 — first(0번 프레임 1장만, 시연·CPU) / all(전체, 납품)"""
        v = str(self.raw["server"].get("default_frame_mode", "all")).strip().lower()
        return v if v in ("first", "all") else "all"

    @property
    def pipeline(self): return self.raw.get("pipeline", {})

    @property
    def inference(self):
        """S7: 판독 방식 — backend local(기본) | remote(GPU 서버 url · api_key)"""
        d = dict(self.raw.get("inference") or {})
        d.setdefault("backend", "local")
        return d

    @property
    def remote_inference(self): return self.inference.get("backend") == "remote"

    # --- C1: 서버 중심 ---
    @property
    def mode(self):
        """local(0831 부터의 한 PC 앱, 기본) | server(웹 · DB · 보관소 · 판독 작업자) | agent(올리기 도구, C2)"""
        v = str(self.raw.get("mode") or "local").strip().lower()
        return v if v in ("local", "server", "agent") else "local"

    @property
    def is_server(self): return self.mode == "server"

    @property
    def archive_root(self) -> Path:
        v = self.raw.get("archive_root") or "archive"
        return Path(v) if _is_abs(v) else (self.base_dir / v)

    @property
    def storage(self) -> dict:
        return _merge(STORAGE_DEFAULTS, self.raw.get("storage"))

    @property
    def agent(self) -> dict:
        """C2: 올리기 도구(mode: agent) — 서버 주소 · 프레임 JPEG 화질 · 한 번에 보내는 장수 · PC 이름"""
        import socket
        d = _merge({"server_url": "", "timeout_sec": 60, "jpeg_quality": 95, "chunk_frames": 16,
                    "pc_name": socket.gethostname(), "poll_sec": 3}, self.raw.get("agent"))
        d["server_url"] = str(d.get("server_url") or "").rstrip("/")
        return d

    @property
    def is_agent(self): return self.mode == "agent"

    @property
    def worker_threads(self) -> int:
        try:
            return max(0, int((self.raw.get("worker") or {}).get("threads", 1)))
        except (TypeError, ValueError):
            return 1
    @property
    def policy(self): return self.raw.get("policy", {})

    def ensure_dirs(self):
        for d in (self.work_dir, self.frames_dir, self.crops_dir, self.models_dir):
            if d:
                d.mkdir(parents=True, exist_ok=True)

    def health(self) -> list:
        """경로 점검. key 가 있는 항목은 앱에서 수정 가능"""
        items = [
            ("기준 폴더", None,             self.base_dir,       True),
            ("작업 폴더", None,             self.work_dir,       False),
            ("영상 폴더 1", "video_root",    self.video_root,     False),
            ("영상 폴더 2", "video_root2",   self.video_root2,    False),
            ("모델 폴더", "models_dir",     self.models_dir,     False),
            ("DINOv3",   "dino_model_dir", self.dino_model_dir, False),
            ("SAM3",     "sam_checkpoint", self.sam_checkpoint, False),
        ]
        if self.is_agent:     # S8: 올리기 도구 — 판독 · 영상 폴더는 서버 · 끌어다 놓기라 볼 필요 없음
            items = [x for x in items if x[1] not in ("video_root", "video_root2", "models_dir", "dino_model_dir", "sam_checkpoint")]
        out = []
        for label, key, p, required in items:
            out.append({
                "label": label,
                "key": key,
                "path": str(p) if p else "",
                "yaml_path": str(self._yaml_p(key)) if key else "",
                "overridden": self.is_overridden(key) if key else False,
                "exists": bool(p and Path(p).exists()),
                "required": required,
                "editable": key is not None,
            })
        return out


cfg = Config(CONFIG_PATH)
