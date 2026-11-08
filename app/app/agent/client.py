"""C2: 서버 HTTP 클라이언트 — 표준 라이브러리만(urllib). 인증은 서버 세션 토큰(X-Token 헤더)."""
import json, time, urllib.error, urllib.request, uuid

from ..inference.remote import ServerUnavailable


class ServerAuth(Exception):
    """서버 로그인이 끊김 · 틀림(401) — 다시 로그인해야 한다"""


class ServerRejected(Exception):
    """서버가 요청을 거절(400 · 403 · 404 · 409 …) — 다시 보내도 안 되는 오류"""

    def __init__(self, code, detail):
        self.code, self.detail = code, detail
        msg = detail.get("msg") if isinstance(detail, dict) else detail
        super().__init__(f"서버가 거절했습니다({code}): {msg}")


UNAVAILABLE = (502, 503, 504, 520, 521, 522, 523, 524, 530)


class ServerClient:
    RETRY = (2, 5, 15)

    def __init__(self, url, token=None, timeout=60):
        self.url = (url or "").rstrip("/")
        self.token = token
        self.timeout = float(timeout or 60)

    def _once(self, method, path, body=None, ctype=None, timeout=None):
        if not self.url:
            raise ServerUnavailable("서버 주소가 설정되지 않았습니다(config.yaml agent.server_url)")
        h = {"User-Agent": "CamTrapAgent"}
        if self.token:
            h["X-Token"] = self.token
        data = None
        if body is not None:
            if ctype:
                data, h["Content-Type"] = body, ctype
            else:
                data, h["Content-Type"] = json.dumps(body).encode("utf-8"), "application/json"
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                raw = r.read()
                cookie = r.headers.get_all("Set-Cookie") or []
                out = json.loads(raw.decode("utf-8") or "null") if raw else None
                return out, cookie
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("detail")
            except Exception:
                detail = e.reason
            if e.code in UNAVAILABLE:
                raise ServerUnavailable(f"서버 응답 없음({e.code})")
            if e.code == 401:
                raise ServerAuth(detail if isinstance(detail, str) else "서버 로그인이 필요합니다")
            if e.code == 507:
                raise ServerUnavailable(f"서버 보관소 공간이 모자랍니다: {detail}")
            raise ServerRejected(e.code, detail)
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
            raise ServerUnavailable(f"서버에 연결할 수 없습니다: {getattr(e, 'reason', e)}")

    def req(self, method, path, body=None, ctype=None, timeout=None, retry=True):
        waits = self.RETRY if retry else ()
        for i in range(len(waits) + 1):
            try:
                return self._once(method, path, body, ctype, timeout)[0]
            except ServerUnavailable:
                if i >= len(waits):
                    raise
                time.sleep(waits[i])

    def get(self, path, **k):
        return self.req("GET", path, **k)

    def post(self, path, body=None, **k):
        return self.req("POST", path, body if body is not None else {}, **k)

    def health(self):
        return self._once("GET", "/v1/health", timeout=10)[0]

    def login(self, username, password):
        """서버 계정 로그인 → (사용자 정보, 토큰)"""
        out, cookies = self._once("POST", "/api/login", {"username": username, "password": password}, timeout=20)
        token = None
        for c in cookies:
            head = c.split(";", 1)[0]
            if head.startswith("token="):
                token = head[len("token="):]
        if not token:
            raise ServerAuth("서버가 로그인 토큰을 주지 않았습니다")
        self.token = token
        return out, token

    def put_frames(self, file_id, frames):
        """[(번호, JPEG 바이트)] → multipart PUT"""
        b = "----camtrap" + uuid.uuid4().hex
        parts = []
        for i, jpg in frames:
            parts.append((f"--{b}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"f{i:03d}.jpg\"\r\n"
                          "Content-Type: image/jpeg\r\n\r\n").encode("ascii") + jpg + b"\r\n")
        body = b"".join(parts) + f"--{b}--\r\n".encode("ascii")
        return self.req("PUT", f"/api/ingest/videos/{file_id}/frames", body,
                        ctype=f"multipart/form-data; boundary={b}")

    def put_orig(self, file_id, offset, data):
        """0928(12:11): 원본 한 조각 — offset = 서버가 지금까지 받은 크기(다르면 409 code=offset · have)"""
        return self.req("PUT", f"/api/ingest/videos/{file_id}/orig?offset={int(offset)}", data,
                        ctype="application/octet-stream", timeout=max(self.timeout, 600))

    def download(self, path, dst, chunk=1 << 20):
        """GET 을 파일로(서버 보관소 원본 영상 보기) — 끝까지 받으면 dst 로 바꿔 끼운다. 받은 바이트 수"""
        import os
        if not self.url:
            raise ServerUnavailable("서버 주소가 설정되지 않았습니다(config.yaml agent.server_url)")
        h = {"User-Agent": "CamTrapAgent"}
        if self.token:
            h["X-Token"] = self.token
        tmp = str(dst) + ".part"
        n = 0
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url + path, headers=h), timeout=max(self.timeout, 600)) as r, \
                    open(tmp, "wb") as out:
                while True:
                    b = r.read(chunk)
                    if not b:
                        break
                    out.write(b)
                    n += len(b)
            os.replace(tmp, dst)
            return n
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("detail")
            except Exception:
                detail = e.reason
            if e.code == 401:
                raise ServerAuth(detail if isinstance(detail, str) else "서버 로그인이 필요합니다")
            raise ServerRejected(e.code, detail)
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            raise ServerUnavailable(f"서버에 연결할 수 없습니다: {getattr(e, 'reason', e)}")
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
