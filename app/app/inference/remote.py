"""S7: 원격 GPU 판독 — PC 는 프레임만 뽑아 보내고, 검출 · 특징값 · kNN 표는 GPU 서버가 한다.

판독 규칙(스무딩 · 우세종 · 포유류 우선권 · 비침 · 신뢰도 · 그림 저장)은 RealPipeline 그대로라
결과 형식이 PC 판독과 같다. 표준 라이브러리(urllib)만 쓴다(exe 에 새 의존성 없음).

config.yaml:
  inference:
    backend: remote              # local(기본) | remote
    url: https://gpu.example.com # GPU 서버 주소
    api_key: "…"                 # 고객 PC 키(client)
    timeout_sec: 60              # 요청 하나의 제한 시간
    batch_frames: 16             # 한 번에 보내는 프레임 수
    jpeg_quality: 95
"""
import base64, json, time, urllib.error, urllib.request
from collections import Counter

from ..pipeline import RealPipeline


class ServerUnavailable(Exception):
    """GPU 서버에 닿지 않음(꺼짐 · 운영 시간 밖 · 네트워크) — 판독을 멈추고 나중에 [이어서 판독]"""


class ServerError(Exception):
    """서버가 요청을 거절(키 · 형식 등) — 다시 보내도 안 되는 오류"""


class GpuClient:
    RETRY = (2, 5, 15)

    def __init__(self, url, api_key, timeout=60):
        self.url = (url or "").rstrip("/")
        self.key = api_key or ""
        self.timeout = float(timeout or 60)

    def _once(self, method, path, body=None, timeout=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"X-API-Key": self.key, "Content-Type": "application/json",
                                              "User-Agent": "CamTrapReview"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return json.loads(r.read().decode("utf-8") or "null")
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("detail")
            except Exception:
                detail = None
            if e.code in (502, 503, 504, 520, 521, 522, 523, 524, 530):
                raise ServerUnavailable(f"GPU 서버 응답 없음({e.code}) {detail or ''}".strip())
            if e.code == 404:
                raise KeyError(detail or "없음")
            raise ServerError(f"GPU 서버가 거절했습니다({e.code}): {detail or e.reason}")
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
            raise ServerUnavailable(f"GPU 서버에 연결할 수 없습니다: {getattr(e, 'reason', e)}")

    def req(self, method, path, body=None, timeout=None, retry=True):
        waits = self.RETRY if retry else ()
        for i in range(len(waits) + 1):
            try:
                return self._once(method, path, body, timeout)
            except ServerUnavailable:
                if i >= len(waits):
                    raise
                time.sleep(waits[i])

    def health(self):
        return self.req("GET", "/v1/health", timeout=10, retry=False)

    def model(self):
        return self.req("GET", "/v1/model")

    def infer(self, frames_b64, ref=None, poll=0.4, max_wait=1800):
        """프레임 묶음 → 결과(끝날 때까지 기다림). 서버가 다시 켜져 작업이 사라지면 한 번 다시 보낸다"""
        for attempt in range(2):
            job = self.req("POST", "/v1/jobs", {"frames": frames_b64, "ref": ref})
            jid, t0 = job["job_id"], time.time()
            while True:
                try:
                    j = self.req("GET", f"/v1/jobs/{jid}")
                except KeyError:
                    break                       # 작업이 없어짐 → 다시 보내기
                st = j["status"]
                if st == "done":
                    return j["result"]
                if st in ("error", "canceled"):
                    raise ServerError(f"GPU 판독 실패: {j.get('error') or st}")
                if time.time() - t0 > max_wait:
                    raise ServerUnavailable("GPU 서버 작업이 너무 오래 걸립니다")
                time.sleep(poll if st == "running" else min(2.0, poll * 3))
        raise ServerUnavailable("GPU 서버가 작업을 잃어버렸습니다(다시 켜짐)")


def client_from(icfg) -> GpuClient:
    return GpuClient(icfg.get("url"), icfg.get("api_key"), icfg.get("timeout_sec", 60))


class RemotePipeline(RealPipeline):
    name = "원격"

    def __init__(self, model_path, opts, icfg):
        from pathlib import Path
        self.model_path = Path(model_path or ".")
        self.opts = opts
        self.icfg = dict(icfg or {})
        self.client = client_from(self.icfg)
        self.batch = max(1, int(self.icfg.get("batch_frames", 16)))
        self.quality = int(self.icfg.get("jpeg_quality", 95))
        self.version = None
        self._loaded = False

    def _set_classes(self, classes, version=None):
        self.classes = list(classes)
        self.cls2idx = {c: i for i, c in enumerate(self.classes)}
        self.bg_idx = self.cls2idx.get("background", 0)
        self.version = version

    def load(self, *_a, **_k):
        """모델 파일 대신 서버 상태 · 종 목록을 받는다. 반환 = 실행 기록에 남길 모드 설명"""
        h = self.client.health()
        if not h.get("ok"):
            raise ServerUnavailable("GPU 서버가 준비되지 않았습니다: "
                                    + ("모델 불러오는 중" if h.get("loading") else str(h.get("error"))))
        m = self.client.model()
        self._set_classes(m["classes"], m["version"])
        self._loaded = True
        gpu = (h.get("gpu") or {}).get("name") or "GPU"
        return f"{gpu} · {m['version']}"

    def _encode(self, f):
        import cv2
        ok, buf = cv2.imencode(".jpg", f, [int(cv2.IMWRITE_JPEG_QUALITY), self.quality])
        if not ok:
            raise ValueError("프레임 JPEG 변환 실패")
        return base64.b64encode(buf.tobytes()).decode("ascii")

    def _stage1(self, frames, W, H, tmp):
        enc = [self._encode(f) for f in frames]
        for _ in range(2):                      # 영상 도중에 서버 버전이 바뀌면 처음부터 한 번 더
            rows, ver = [], None
            for i in range(0, len(enc), self.batch):
                r = self.client.infer(enc[i:i + self.batch])
                if ver is None:
                    ver = r["version"]
                    if r["classes"] != getattr(self, "classes", None):
                        self._set_classes(r["classes"], ver)
                elif r["version"] != ver:
                    ver = "changed"; break
                rows.extend(r["frames"])
            if ver != "changed":
                self.version = ver
                break
        if len(rows) != len(frames):
            raise ServerUnavailable("GPU 서버 모델 버전이 판독 도중에 바뀌었습니다 — 다시 판독하세요")
        return [[(tuple(d["bx"]), d["sc"], Counter({int(k): int(n) for k, n in d["votes"]}))
                 for d in row] for row in rows]
