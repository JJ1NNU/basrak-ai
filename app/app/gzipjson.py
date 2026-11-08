"""0927b(사용자 17:54 「일괄 처리 로딩이 느림」): 서버(8010)의 JSON 응답을 gzip 으로 줄여 보낸다.

조사원 PC 프로그램(mode: agent)은 화면 요청 대부분을 인터넷 너머 서버로 중계한다(app/agent/proxy.py). 목록 · 미리보기 JSON 은
글자가 많아 gzip 으로 1/5 ~ 1/10 이 된다. 받는 쪽이 gzip 을 받겠다고 할 때(Accept-Encoding)만, JSON 이고 1KB 넘을 때만 줄인다 —
그림(jpg · webp) · 영상 · 엑셀 · 스트리밍은 건드리지 않는다. Starlette 판에 기대지 않는 순수 ASGI(서버 PC 의 설치 판이 달라도 됨).
"""
import gzip

MIN_SIZE = 1024


def _accepts_gzip(scope) -> bool:
    for k, v in scope.get("headers") or []:
        if k == b"accept-encoding":
            return b"gzip" in v.lower()
    return False


class JsonGzip:
    def __init__(self, app, minimum_size: int = MIN_SIZE, level: int = 5):
        self.app, self.minimum_size, self.level = app, minimum_size, level

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") == "HEAD" or not _accepts_gzip(scope):
            await self.app(scope, receive, send)
            return
        state = {"start": None, "hold": False, "body": []}

        async def wrapped(msg):
            t = msg.get("type")
            if t == "http.response.start":
                hs = {k.lower(): v for k, v in msg.get("headers") or []}
                ct = hs.get(b"content-type", b"").lower()
                if ct.startswith(b"application/json") and b"content-encoding" not in hs:
                    state["start"], state["hold"] = msg, True       # 본문을 다 받은 뒤 줄여서 보낸다
                    return
                await send(msg)
                return
            if t == "http.response.body" and state["hold"]:
                state["body"].append(msg.get("body", b""))
                if msg.get("more_body"):
                    return
                data = b"".join(state["body"])
                start = state["start"]
                headers = [(k, v) for k, v in start.get("headers") or [] if k.lower() != b"content-length"]
                if len(data) >= self.minimum_size:
                    data = gzip.compress(data, compresslevel=self.level)
                    headers += [(b"content-encoding", b"gzip"), (b"vary", b"Accept-Encoding")]
                headers.append((b"content-length", str(len(data)).encode()))
                state["hold"] = False
                await send({**start, "headers": headers})
                await send({"type": "http.response.body", "body": data})
                return
            await send(msg)

        await self.app(scope, receive, wrapped)
