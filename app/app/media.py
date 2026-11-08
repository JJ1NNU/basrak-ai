"""S4: 영상 원본 재생 · 저장(H-45 · H-47 · H-49) — 앱 저장소 원본을 Range(206)로 흘려보낸다.

주소는 영상 id 뿐이다(경로를 받지 않는다). 재생 파일 순서: play_path(재생용 변환본, S5c 결정 대기) →
src_path(업로드는 앱 저장소 복사본, 0831 실행은 원래 자리) → orig_path. 가져온 결과(원본 없음)는 404.
AVI 는 브라우저가 재생하지 못할 수 있다(S5c 「원본 재생 방식」 결정 대기) — 형식은 그대로 알려 준다.
"""
from pathlib import Path

MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".avi": "video/x-msvideo",
        ".mkv": "video/x-matroska", ".wmv": "video/x-ms-wmv", ".mpg": "video/mpeg", ".mpeg": "video/mpeg",
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".bmp": "image/bmp",
        ".tif": "image/tiff", ".tiff": "image/tiff", ".webp": "image/webp"}
CHUNK = 1 << 18


def source(conn, vid):
    v = conn.execute("SELECT filename, play_path, src_path, orig_path FROM videos WHERE id=?", (vid,)).fetchone()
    if not v:
        return None, None
    for k in ("play_path", "src_path", "orig_path"):
        p = v[k]
        if p and not str(p).startswith("(") and Path(p).is_file():
            return Path(p), v["filename"]
    return None, v["filename"]


def parse_range(h, size):
    """'bytes=0-1023' → (start, end) · 잘못되면 None · 범위 밖이면 False"""
    if not h or not h.startswith("bytes="):
        return None
    s, _, e = h[6:].split(",")[0].strip().partition("-")
    try:
        if s == "":
            n = int(e)
            if n <= 0:
                return False
            start, end = max(0, size - n), size - 1
        else:
            start = int(s)
            end = int(e) if e else size - 1
    except ValueError:
        return None
    if start >= size or start > end:
        return False
    return start, min(end, size - 1)


def iter_file(path, start, length):
    with open(path, "rb") as f:
        f.seek(start)
        left = length
        while left > 0:
            b = f.read(min(CHUNK, left))
            if not b:
                break
            left -= len(b)
            yield b
