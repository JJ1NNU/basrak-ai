"""S2: 촬영일시 추출 — 파일 메타데이터만 읽는다(파일 이름의 날짜는 쓰지 않는다).

외부 실행 파일(ffprobe · exiftool)을 쓰지 않는 순수 파이썬이다(exe 크기 · 배포 제약).
사진 EXIF 도 JPEG 는 직접 읽고, 그 밖의 형식만 PIL 이 있으면 PIL 로 읽는다.

    영상 MP4 · MOV · M4V · 3GP → moov/mvhd 의 creation_time (+ 길이)      shot_src='meta'
    영상 AVI                  → hdrl 의 IDIT(없으면 INFO/ICRD) (+ avih 길이) shot_src='meta'
    사진 JPG · TIF · PNG …     → EXIF DateTimeOriginal(없으면 Digitized · DateTime) shot_src='exif'
    위에서 못 읽으면          → 파일 수정 시각 − 영상 길이(녹화가 끝난 시각이므로) shot_src='mtime'

반환값의 shot_raw 는 파일에 적힌 원래 값 그대로(보정 전) — S3 의 날짜 점검 · 폴더 단위 보정이
이 값을 기준으로 한다. 카메라 시계가 초기화된 값(2000-01-01 등)도 걸러내지 않고 그대로 돌려준다.
"""
import os, re, struct
from datetime import datetime, timedelta, timezone

from .codes import MP4_TIME_IS_LOCAL

MP4_EXTS = {".mp4", ".mov", ".m4v", ".3gp", ".3g2"}
AVI_EXTS = {".avi"}
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".bmp", ".webp"}

_EPOCH_1904 = datetime(1904, 1, 1)


class RangeFile:
    """0928(사용자 12:04 「업로드하기 전에 먼저 날짜 확인부터」): 끌어다 놓은 파일을 다 받기 전에 촬영 시각 · 빠른 지문을 읽는
    부분 파일 — 화면이 보낸 몇 구간(앞 · 뒤 · 상자 머리 · moov · hdrl)만 있다(drop.save_probe). 없는 구간은 파일 끝처럼
    빈 바이트로 읽혀 읽기가 거기서 멈춘다. 이름 · 크기 · 수정 시각은 원래 파일 값"""

    def __init__(self, name, size, mtime, ranges, data):
        self.name, self.size, self.mtime = str(name), int(size), mtime
        self.ranges, self.data = [], data                  # data = 구간들을 이어 붙인 bytes(또는 그 파일 경로)
        b = 0
        for a, n in ranges:
            self.ranges.append((int(a), int(n), b))
            b += int(n)

    def __str__(self):
        return self.name

    def open_read(self):
        return _RangeIO(self)


class _RangeIO:
    def __init__(self, rf):
        self.rf, self.pos = rf, 0
        d = rf.data
        if not isinstance(d, (bytes, bytearray)):
            with open(d, "rb") as f:
                d = f.read()
        self.buf = d

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def close(self):
        self.buf = b""

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        self.pos = max(0, off if whence == 0 else self.pos + off if whence == 1 else self.rf.size + off)
        return self.pos

    def read(self, n=-1):
        if n is None or n < 0:
            n = max(0, self.rf.size - self.pos)
        out = bytearray()
        while n > 0:
            r = next(((a, ln, b) for a, ln, b in self.rf.ranges if a <= self.pos < a + ln), None)
            if not r:
                break                                        # 받지 않은 구간 = 여기서 끝
            a, ln, b = r
            k = min(n, a + ln - self.pos)
            out += self.buf[b + self.pos - a: b + self.pos - a + k]
            self.pos += k
            n -= k
        return bytes(out)


def _open(p):
    return p.open_read() if isinstance(p, RangeFile) else open(p, "rb")


def _size(p):
    return p.size if isinstance(p, RangeFile) else os.path.getsize(p)


def _mtime(p):
    return p.mtime if isinstance(p, RangeFile) else os.path.getmtime(p)


def media_kind(path) -> str:
    return "photo" if os.path.splitext(str(path))[1].lower() in PHOTO_EXTS else "video"


def _iso(dt):
    return dt.replace(microsecond=0).isoformat() if dt else None


# ---------------------------------------------------------------- MP4 · MOV
def _boxes(f, start, end):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            return
        size, typ = struct.unpack(">I4s", hdr)
        hlen = 8
        if size == 1:
            ext = f.read(8)
            if len(ext) < 8:
                return
            size = struct.unpack(">Q", ext)[0]; hlen = 16
        elif size == 0:
            size = end - pos
        if size < hlen:
            return
        yield typ, pos + hlen, min(pos + size, end)
        pos += size


def read_mp4(path, mp4_local=MP4_TIME_IS_LOCAL):
    """(촬영 시각 datetime|None, 원래 값 문자열|None, 길이 초|None)"""
    end = _size(path)
    with _open(path) as f:
        for typ, s, e in _boxes(f, 0, end):
            if typ != b"moov":
                continue
            for t2, s2, e2 in _boxes(f, s, e):
                if t2 != b"mvhd":
                    continue
                f.seek(s2)
                ver = f.read(4)[0]
                if ver == 1:
                    ctime, _mt, scale, dur = struct.unpack(">QQIQ", f.read(28))
                else:
                    ctime, _mt, scale, dur = struct.unpack(">IIII", f.read(16))
                length = (dur / scale) if scale else None
                if not ctime:                          # 0 = 1904-01-01 → 값 없음
                    return None, None, length
                dt = _EPOCH_1904 + timedelta(seconds=ctime)
                raw = "mvhd " + dt.isoformat()
                if not mp4_local:                      # 규격대로 UTC 로 보고 현지 시각으로
                    dt = dt.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
                return dt, raw, length
            break
    return None, None, None


# ---------------------------------------------------------------- AVI
_MON = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def parse_date_text(s):
    """AVI IDIT · ICRD 등 날짜 문자열 → datetime. 형식이 카메라마다 다르다."""
    if not s:
        return None
    t = s.strip().strip("\x00").strip()
    # 1) 「WED JAN 17 13:59:53 2026」(ctime 형식, 요일 없을 수도)
    m = re.search(r"([A-Za-z]{3})\s+(\d{1,2})\s+(\d{1,2}):(\d{2}):(\d{2})\s+(\d{4})", t)
    if m and m.group(1).upper() in _MON:
        try:
            return datetime(int(m.group(6)), _MON[m.group(1).upper()], int(m.group(2)),
                            int(m.group(3)), int(m.group(4)), int(m.group(5)))
        except ValueError:
            return None
    # 2) 「2026:01:17 13:59:53」 · 「2026/01/17 13:59:53」 · 「2026-01-17T13:59:53」
    m = re.search(r"(\d{4})[:/\-.](\d{1,2})[:/\-.](\d{1,2})[ T]+(\d{1,2}):(\d{2})(?::(\d{2}))?", t)
    if m:
        try:
            return datetime(*[int(x) for x in m.groups(default="0")])
        except ValueError:
            return None
    # 3) 날짜만 「2026-01-17」
    m = re.search(r"(\d{4})[:/\-.](\d{1,2})[:/\-.](\d{1,2})", t)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def _riff_chunks(f, start, end):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            return
        cid, size = struct.unpack("<4sI", hdr)
        yield cid, pos + 8, size
        pos += 8 + size + (size & 1)


def read_avi(path):
    """(촬영 시각|None, 원래 값|None, 길이 초|None). movi 는 건너뛰므로 큰 파일도 빠르다."""
    end = _size(path)
    idit = icrd = None
    length = None
    with _open(path) as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] not in (b"AVI ", b"AVIX"):
            return None, None, None

        def walk(s, e, depth):
            nonlocal idit, icrd, length
            for cid, ds, size in _riff_chunks(f, s, e):
                if cid == b"LIST":
                    f.seek(ds)
                    kind = f.read(4)
                    if kind == b"movi" or depth > 3:
                        continue
                    walk(ds + 4, min(ds + size, e), depth + 1)
                elif cid == b"avih" and size >= 24:
                    f.seek(ds)
                    usec, _mbps, _pad, _flags, frames = struct.unpack("<5I", f.read(20))
                    if usec and frames:
                        length = usec * frames / 1_000_000
                elif cid == b"IDIT":
                    f.seek(ds); idit = f.read(min(size, 64)).decode("latin-1", "ignore")
                elif cid == b"ICRD":
                    f.seek(ds); icrd = f.read(min(size, 64)).decode("latin-1", "ignore")
        walk(12, end, 0)
    for tag, raw in (("IDIT", idit), ("ICRD", icrd)):
        dt = parse_date_text(raw)
        if dt:
            return dt, f"{tag} {raw.strip(chr(0)).strip()}", length
    return None, None, length


# ---------------------------------------------------------------- 사진 EXIF
_EXIF_TAGS = (36867, 36868, 306)     # DateTimeOriginal, DateTimeDigitized, DateTime


def _tiff_dates(buf):
    """TIFF(EXIF) 바이트열에서 날짜 태그 {tag: 문자열}"""
    if len(buf) < 8:
        return {}
    bo = "<" if buf[:2] == b"II" else ">" if buf[:2] == b"MM" else None
    if not bo:
        return {}
    out = {}

    def ifd(off, want_sub):
        if off + 2 > len(buf):
            return None
        n = struct.unpack(bo + "H", buf[off:off + 2])[0]
        sub = None
        for i in range(n):
            e = off + 2 + i * 12
            if e + 12 > len(buf):
                break
            tag, typ, cnt, val = struct.unpack(bo + "HHII", buf[e:e + 12])
            if tag == 0x8769 and want_sub:
                sub = val
            elif tag in _EXIF_TAGS and typ == 2:
                raw = buf[val:val + cnt] if cnt > 4 else buf[e + 8:e + 8 + cnt]
                out[tag] = raw.split(b"\x00")[0].decode("ascii", "ignore")
        return sub

    first = struct.unpack(bo + "I", buf[4:8])[0]
    sub = ifd(first, True)
    if sub:
        ifd(sub, False)
    return out


def _jpeg_exif(path):
    with _open(path) as f:
        if f.read(2) != b"\xff\xd8":
            return None
        while True:
            m = f.read(2)
            if len(m) < 2 or m[0] != 0xFF:
                return None
            if m[1] in (0xD9, 0xDA):              # EOI · SOS — 여기부터는 이미지 데이터
                return None
            ln = struct.unpack(">H", f.read(2))[0]
            data = f.read(ln - 2)
            if m[1] == 0xE1 and data[:6] == b"Exif\x00\x00":
                return _tiff_dates(data[6:])


def read_photo(path):
    ext = os.path.splitext(str(path))[1].lower()
    tags = None
    try:
        if ext in (".jpg", ".jpeg"):
            tags = _jpeg_exif(path)
        elif ext in (".tif", ".tiff"):
            with _open(path) as f:
                tags = _tiff_dates(f.read(1 << 20))
    except Exception:
        tags = None
    if tags is None:
        try:                                       # PNG · HEIC 등은 PIL 이 있으면
            from PIL import Image
            with Image.open(_open(path) if isinstance(path, RangeFile) else path) as im:
                ex = im.getexif()
                tags = {t: ex.get(t) for t in (306,) if ex.get(t)}
                tags.update({t: v for t, v in ex.get_ifd(0x8769).items() if t in _EXIF_TAGS})
        except Exception:
            tags = {}
    for t in _EXIF_TAGS:
        v = (tags or {}).get(t)
        dt = parse_date_text(v) if v else None
        if dt:
            return dt, f"exif {v}"
    return None, None


# ---------------------------------------------------------------- 공통 진입점
def read_shot(path, mp4_local=MP4_TIME_IS_LOCAL) -> dict:
    """촬영일시 한 건. 실패해도 예외를 내지 않는다.

    {shot_at: 'YYYY-MM-DDTHH:MM:SS'|None, shot_raw, shot_src, duration_sec, media_kind}
    """
    p = path if isinstance(path, RangeFile) else str(path)
    ext = os.path.splitext(str(p))[1].lower()
    kind = media_kind(str(p))
    out = {"shot_at": None, "shot_raw": None, "shot_src": None,
           "duration_sec": 0.0 if kind == "photo" else None, "media_kind": kind}
    dt = raw = None
    try:
        if ext in MP4_EXTS:
            dt, raw, out["duration_sec"] = read_mp4(p, mp4_local)
        elif ext in AVI_EXTS:
            dt, raw, out["duration_sec"] = read_avi(p)
        elif kind == "photo":
            dt, raw = read_photo(p)
    except Exception:
        dt = raw = None
    if dt:
        out.update(shot_at=_iso(dt), shot_raw=raw, shot_src="exif" if kind == "photo" else "meta")
        return out
    try:
        mt = datetime.fromtimestamp(_mtime(p))
    except (OSError, TypeError, ValueError):
        return out
    dur = out["duration_sec"] or 0
    start = mt - timedelta(seconds=dur)          # 수정 시각 = 녹화가 끝난 시각
    out.update(shot_at=_iso(start), shot_src="mtime",
               shot_raw=f"mtime {_iso(mt)}" + (f" - {dur:.1f}s" if dur else ""))
    return out
