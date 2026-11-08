"""S4: 끌어다 놓은 파일 받기(W-3) — 경로 없이 파일 내용 그대로(결정 15).

브라우저는 폴더를 끌어다 놓으면 파일마다 상대경로(webkitRelativePath)와 수정 시각(lastModified, ms)을 준다.
여러 번에 나눠 multipart 로 받아 앱 저장소 임시 칸(work/media/.drop/<token>/끌어다 놓은 파일/<상대경로>)에 그대로 쓰고
수정 시각을 되살린다(촬영 시각을 파일 안에서 못 읽을 때 쓰는 값). 다 받으면 그 폴더로 기존 업로드 흐름
(uploads.create_upload → 03-1 → 04 → 전송 · 정리 · 판독)을 탄다. 올린 폴더의 원래 경로는 모른다 —
orig_path 에는 「(끌어다 놓기) 상대경로」만 남긴다. 전송 · 정리가 끝난 파일은 임시 칸에서 지운다.

0928(사용자 12:04 「업로드하기 전에 먼저 날짜 확인부터」 — 끌어다 놓기도): 받기를 probe 로 시작하면 파일마다 촬영 시각 ·
빠른 지문에 필요한 몇 구간(앞 · 뒤 64KB · MP4 상자 머리와 moov · AVI hdrl)만 먼저 받아(save_probe) 빈 자리 파일과 함께
업로드를 만든다(finish → 03-1 날짜 확인). 첫 · 마지막 영상은 곧바로, 나머지는 날짜 확인(1 / 2) 뒤에 파일 내용을 받는다
(save — 같은 받기 번호, probe.json 에서 하나씩 지움). 다 받으면 filled → 크기 · 지문을 실제 파일로 확인하고 2 / 2 로. 다 받기 전에는 올리지 않는다.
"""
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path

from .db import now
from .pipeline import MEDIA_EXTS
from .uploads import media_root, UploadError

_TOKEN = re.compile(r"^[0-9a-f]{16}$")
_BAD = re.compile(r'[:*?"<>|\x00-\x1f]')
STALE_SEC = 24 * 3600
BASE_NAME = "끌어다 놓은 파일"   # 폴더 없이 파일만 놓았을 때 03-1 · 04 에 보이는 폴더 이름
CHUNK = 1 << 20


def root():
    return media_root() / ".drop"


def _dir(token):
    if not _TOKEN.match(token or ""):
        raise UploadError("잘못된 받기 번호입니다")
    d = root() / token
    if not (d / "meta.json").exists():
        raise UploadError("받기가 없습니다(시간이 지나 지워졌을 수 있습니다)")
    return d


def _meta(d):
    return json.loads((d / "meta.json").read_text(encoding="utf-8"))


def _own(d, actor, fill=False):
    m = _meta(d)
    if m.get("created_by") != actor:
        raise UploadError("다른 계정이 시작한 받기입니다")
    if m.get("upload_id") and not (fill and m.get("probe")):
        raise UploadError("이미 업로드로 넘긴 받기입니다")
    return m


def _write_json(path, obj):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _index(d) -> dict:
    """먼저 받은 부분(probe) 목록 {BASE 안 상대경로: {size, mtime, ranges, bin, orig}} — 파일 내용을 받으면 빠진다"""
    try:
        return json.loads((d / "probe.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cleanup_stale():
    """하루 넘게 마무리되지 않은 받기는 지운다"""
    r = root()
    if not r.exists():
        return
    for d in r.iterdir():
        try:
            m = _meta(d)
            if not m.get("upload_id") and time.time() - d.stat().st_mtime > STALE_SEC:
                shutil.rmtree(d, ignore_errors=True)
        except Exception:
            continue


# 0928(사용자 03:03 「18GB 쯤 올리다 경고 없이 끊김」): 받는 동안 절전 막기(keepawake) · 공간 확인 · 저장 실패는 알아볼 수 있는 오류로
LAST = {"t": 0.0}               # 마지막으로 파일을 받은 때


def active(sec=180) -> bool:
    """끌어다 놓은 파일을 받는 중인가(최근 sec 초 안에 받음) — 받는 동안 PC 절전 막기"""
    return time.time() - LAST["t"] < sec


class DropSpace(UploadError):
    """이 PC 저장 공간이 모자라 끌어다 놓은 파일을 받을 수 없음 — 화면은 409 code=space 로 알고 창으로 알린다"""

    def __init__(self, need, free):
        self.need, self.free = need, free
        gb = lambda b: f"{b / 2**30:.1f}GB"
        where = str(root().anchor or root())
        super().__init__(f"끌어다 놓은 파일의 사본을 받아 둘 공간이 모자랍니다({where} — 받을 파일 약 {gb(need)} · 남은 공간 {gb(free)})")


def free_bytes():
    try:
        root().mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(str(root())).free
    except OSError:
        return None


def start(actor, total=None, probe=False) -> str:
    """total = 받을 파일 크기 합(바이트) — 주면 이 PC 공간을 먼저 본다(모자라면 DropSpace, 아무것도 만들지 않음).
    probe = 날짜 확인 먼저(0928 12:04) — 파일마다 몇 구간만 먼저 받는다(save_probe)"""
    cleanup_stale()
    if total:
        from .uploads import SPACE_MARGIN
        free = free_bytes()
        if free is not None and free < int(total) + SPACE_MARGIN:
            raise DropSpace(int(total) + SPACE_MARGIN, free)
    LAST["t"] = time.time()
    token = secrets.token_hex(8)
    d = root() / token
    (d / BASE_NAME).mkdir(parents=True, exist_ok=True)
    meta = {"created_by": actor, "created_at": now()}
    if probe:
        meta["probe"] = True
    (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return token


def safe_rel(rel, fallback) -> Path:
    """브라우저가 준 상대경로 → 안전한 상대 Path(.. · 절대경로 · 드라이브 문자 · 금지 문자 제거)"""
    parts = [p for p in re.split(r"[\\/]+", str(rel or "")) if p not in ("", ".", "..")]
    parts = [_BAD.sub("_", p).strip().rstrip(".") for p in parts]
    parts = [p for p in parts if p]
    if not parts:
        parts = [_BAD.sub("_", Path(str(fallback or "file")).name) or "file"]
    return Path(*parts)


def save(token, actor, files, meta) -> dict:
    """files: UploadFile 목록, meta: 같은 순서의 [{rel_path, last_modified(ms)}].
    probe 받기면 업로드를 만든 뒤(finish) 빈 자리 파일의 내용을 받는다(_fill) — 먼저 받은 부분이 없는 파일은 건너뜀"""
    d = _dir(token)
    m0 = _own(d, actor, fill=True)
    if m0.get("probe"):
        if not m0.get("upload_id"):
            raise UploadError("날짜를 확인할 부분을 먼저 보내야 합니다")
        return _fill(d, files, meta)
    base = d / BASE_NAME
    saved = skipped = size = 0
    names = []
    for i, f in enumerate(files):
        m = meta[i] if i < len(meta) and isinstance(meta[i], dict) else {}
        rel = safe_rel(m.get("rel_path") or m.get("path"), f.filename)
        if rel.suffix.lower() not in MEDIA_EXTS or rel.name.startswith("."):
            skipped += 1                                   # 영상 · 사진이 아닌 파일은 받지 않는다
            continue
        dst = base / rel
        LAST["t"] = time.time()
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            with open(dst, "wb") as out:
                while True:
                    b = f.file.read(CHUNK)
                    if not b:
                        break
                    out.write(b)
                    size += len(b)
        except OSError as e:                          # 0928: 전에는 500(원인 모름) → 화면이 받은 파일을 모두 지웠다
            try:
                dst.unlink()
            except OSError:
                pass
            from .uploads import _disk_full
            if _disk_full(e):
                raise DropSpace(sum(int(getattr(x, "size", 0) or 0) for x in files[i:]) or 0, free_bytes() or 0)
            raise UploadError(f"파일을 저장하지 못했습니다: {rel.name} ({e})")
        lm = m.get("last_modified") or m.get("lastModified")
        if lm:
            try:
                t = float(lm) / 1000.0
                os.utime(dst, (t, t))
            except (TypeError, ValueError, OSError):
                pass
        saved += 1
        names.append(rel.as_posix())
    return {"saved": saved, "skipped": skipped, "bytes": size, "files": names[:50]}


PROBE_MAX = 12 << 20            # 한 파일에서 먼저 받는 부분의 최대(앞 1MB · 뒤 64KB · moov · hdrl 최대 4MB씩 + 상자 머리)


def save_probe(token, actor, files, meta) -> dict:
    """0928(12:04): 파일마다 몇 구간만 — files[i] = 구간들을 이어 붙인 내용, meta[i] = {rel_path, last_modified(ms), size, ranges:[[시작, 길이], …]}.
    BASE 에 빈 자리 파일(0바이트 · 수정 시각만)을 만들고 구간은 probe/ 에 둔다(날짜 · 지문은 finish 에서 RangeFile 로 읽음)"""
    d = _dir(token)
    m = _own(d, actor)
    if not m.get("probe"):
        raise UploadError("잘못된 받기입니다")
    base, pd = d / BASE_NAME, d / "probe"
    ix = _index(d)
    saved = skipped = nbytes = 0
    try:
        pd.mkdir(exist_ok=True)
        for i, f in enumerate(files):
            mm = meta[i] if i < len(meta) and isinstance(meta[i], dict) else {}
            rel = safe_rel(mm.get("rel_path") or mm.get("path"), f.filename)
            if rel.suffix.lower() not in MEDIA_EXTS or rel.name.startswith("."):
                skipped += 1
                continue
            try:
                size = int(mm.get("size"))
                ranges = [(int(a), int(n)) for a, n in mm.get("ranges") or []]
            except (TypeError, ValueError):
                raise UploadError(f"받은 정보가 잘못되었습니다: {rel.name}")
            end, tot = 0, 0
            for a, n in ranges:
                if a < end or n <= 0 or a + n > size:
                    raise UploadError(f"받은 정보가 잘못되었습니다: {rel.name}")
                end, tot = a + n, tot + n
            if tot > PROBE_MAX:
                raise UploadError(f"받은 정보가 잘못되었습니다: {rel.name}")
            data = f.file.read(PROBE_MAX + 1)
            if len(data) != tot:
                raise UploadError(f"파일 일부를 다 받지 못했습니다: {rel.name}")
            key = rel.as_posix()
            old = ix.get(key)
            b = old["bin"] if old else secrets.token_hex(6) + ".bin"
            LAST["t"] = time.time()
            (pd / b).write_bytes(data)
            dst = base / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(b"")                          # 빈 자리 — 이름 · 폴더 · 수정 시각만(내용은 날짜 확인 뒤에)
            lm = mm.get("last_modified") or mm.get("lastModified")
            if lm:
                try:
                    t = float(lm) / 1000.0
                    os.utime(dst, (t, t))
                except (TypeError, ValueError, OSError):
                    pass
            ix[key] = {"size": size, "ranges": ranges, "bin": b, "mtime": dst.stat().st_mtime,
                       "orig": str(mm.get("rel_path") or mm.get("path") or f.filename)}
            saved += 1
            nbytes += tot
    except OSError as e:
        from .uploads import _disk_full
        if _disk_full(e):
            raise DropSpace(0, free_bytes() or 0)
        raise UploadError(f"파일 정보를 저장하지 못했습니다({e})")
    finally:
        if saved:
            _write_json(d / "probe.json", ix)
    return {"saved": saved, "skipped": skipped, "bytes": nbytes}


def _same(d, ent, read) -> bool:
    """먼저 받은 부분(probe/…bin)과 이 파일의 같은 구간이 같은가 — 다시 고른 파일이 처음에 놓은 그 파일인지"""
    try:
        data = (d / "probe" / ent["bin"]).read_bytes()
    except OSError:
        return False
    b = 0
    for a, n in ent["ranges"]:
        if read(int(a), int(n)) != data[b:b + int(n)]:
            return False
        b += int(n)
    return True


def verify(token, actor, files, meta) -> dict:
    """0928(12:04): 화면을 새로 열어 파일을 다시 고르면 — 이름 · 크기로 맞춘 파일이 처음 그 파일인지 먼저 받은 부분으로 대조.
    save_probe 와 같은 형식(구간 내용 + {rel_path, size, ranges}). 반환 {ok: [같은 rel_path …]}"""
    d = _dir(token)
    _own(d, actor, fill=True)
    ix = _index(d)
    good = []
    for i, f in enumerate(files):
        mm = meta[i] if i < len(meta) and isinstance(meta[i], dict) else {}
        orig = str(mm.get("rel_path") or "")
        ent = ix.get(safe_rel(orig, f.filename).as_posix())
        try:
            rs = [[int(a), int(n)] for a, n in mm.get("ranges") or []]
            ok = ent is not None and int(mm.get("size")) == ent["size"] and rs == [[int(a), int(n)] for a, n in ent["ranges"]]
        except (TypeError, ValueError):
            ok = False
        if ok:
            buf = f.file.read(PROBE_MAX + 1)
            pos = {}
            b = 0
            for a, n in rs:
                pos[(a, n)] = b
                b += n
            ok = len(buf) == b and _same(d, ent, lambda a, n: buf[pos[(a, n)]:pos[(a, n)] + n])
        if ok:
            good.append(orig)
    return {"ok": good}


def _fill(d, files, meta) -> dict:
    """날짜 확인 뒤 빈 자리 파일의 내용 — 다 쓴 뒤 바꿔 끼운다(도중에 끊겨도 빈 자리가 반쪽 파일이 되지 않게).
    크기가 처음(먼저 받은 때)과 다르면 그 사이에 파일이 바뀐 것 — 멈추고 알린다"""
    base = d / BASE_NAME
    ix = _index(d)
    saved = skipped = size = 0
    names = []
    try:
        for i, f in enumerate(files):
            m = meta[i] if i < len(meta) and isinstance(meta[i], dict) else {}
            rel = safe_rel(m.get("rel_path") or m.get("path"), f.filename)
            ent = ix.get(rel.as_posix())
            if not ent:
                skipped += 1                              # 이미 받았거나 이 업로드 파일이 아님
                continue
            dst = base / rel
            tmp = dst.with_name(dst.name + ".part")
            n = 0
            LAST["t"] = time.time()
            try:
                with open(tmp, "wb") as out:
                    while True:
                        b = f.file.read(CHUNK)
                        if not b:
                            break
                        out.write(b)
                        n += len(b)
                        LAST["t"] = time.time()
            except OSError as e:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                from .uploads import _disk_full
                if _disk_full(e):
                    raise DropSpace(sum(int(getattr(x, "size", 0) or 0) for x in files[i:]) or 0, free_bytes() or 0)
                raise UploadError(f"파일을 저장하지 못했습니다: {rel.name} ({e})")
            if n != ent["size"]:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                raise UploadError(f"파일 크기가 처음과 다릅니다(그 사이에 바뀐 파일): {rel.name}")

            def rd(a, k, _p=tmp):
                with open(_p, "rb") as fh:
                    fh.seek(a)
                    return fh.read(k)
            if not _same(d, ent, rd):                    # 처음에 날짜를 읽은 그 파일인가(이름 · 크기만 같은 다른 파일이면 멈춤)
                try:
                    tmp.unlink()
                except OSError:
                    pass
                raise UploadError(f"처음에 놓은 파일과 내용이 다릅니다: {rel.name}")
            os.replace(tmp, dst)
            try:
                os.utime(dst, (ent["mtime"], ent["mtime"]))
            except (OSError, TypeError):
                pass
            try:
                (d / "probe" / ent["bin"]).unlink()
            except OSError:
                pass
            del ix[rel.as_posix()]
            saved += 1
            size += n
            names.append(rel.as_posix())
    finally:
        if saved:
            _write_json(d / "probe.json", ix)
    return {"saved": saved, "skipped": skipped, "bytes": size, "files": names[:50]}


def _tok_dir(src_root):
    if not src_root:
        return None
    src = Path(src_root)
    return next((p for p in [src] + list(src.parents) if p.parent == root()), None)


def pending(conn, uid):
    """날짜 확인 뒤에 받을 파일 — None(probe 받기가 아님) · {token, filled, files:[{id, path(화면이 보낸 경로), size}]}.
    취소한 파일은 받지 않는다"""
    u = conn.execute("SELECT src_root, src_kind FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u or u["src_kind"] != "drop":
        return None
    tok = _tok_dir(u["src_root"])
    if not tok or not (tok / "meta.json").exists():
        return None
    try:
        m = _meta(tok)
    except (OSError, ValueError):
        return None
    if not m.get("probe"):
        return None
    ix = _index(tok)
    base, src = tok / BASE_NAME, Path(u["src_root"])
    out = []
    if ix:
        for r in conn.execute("SELECT id, rel_path FROM upload_files WHERE upload_id=? AND status!='canceled' ORDER BY id", (uid,)):
            try:
                key = (src / r["rel_path"]).relative_to(base).as_posix()
            except ValueError:
                continue
            e = ix.get(key)
            if e:
                out.append({"id": r["id"], "path": e.get("orig") or key, "size": e["size"]})
    return {"token": tok.name, "filled": bool(m.get("filled")), "files": out}


def filled(conn, token, actor, give_up=False) -> int:
    """날짜 확인 뒤 파일 내용을 다 받음 → 크기 · 지문을 실제 파일로(uploads.resample). give_up = 받지 못한 파일은 빼고(취소)"""
    from .uploads import resample, _refresh_counts
    d = _dir(token)
    m = _own(d, actor, fill=True)
    uid = m.get("upload_id")
    if not m.get("probe") or not uid:
        raise UploadError("잘못된 받기입니다")
    p = pending(conn, uid) or {"files": []}
    if p["files"]:
        if not give_up:
            raise UploadError(f"아직 받지 못한 파일이 {len(p['files'])}개 있습니다")
        ids = [x["id"] for x in p["files"]]
        for k in range(0, len(ids), 500):
            ch = ids[k:k + 500]
            conn.execute(f"UPDATE upload_files SET status='canceled' WHERE status='pending' AND id IN ({','.join('?' * len(ch))})", ch)
        _refresh_counts(conn, uid)
        conn.commit()
    resample(conn, uid)
    m = _meta(d)
    m["filled"] = True
    _write_json(d / "meta.json", m)
    return uid


def finish(conn, token, actor) -> int:
    """받은 파일로 업로드를 만든다(03-1 로). 반환 upload id.
    probe 받기면 먼저 받은 부분으로 촬영 시각 · 지문을 읽는다(파일 내용은 날짜 확인 뒤에 — save)"""
    from .uploads import create_upload, _pkey
    from .mediameta import RangeFile
    d = _dir(token)
    m = _own(d, actor)
    base = d / BASE_NAME
    rels = [p.relative_to(base) for p in base.rglob("*") if p.is_file()]
    if not rels:
        raise UploadError("받은 영상 · 사진이 없습니다")
    tops = {r.parts[0] for r in rels}
    if len(tops) == 1 and all(len(r.parts) >= 2 for r in rels):
        src, label = base / next(iter(tops)), next(iter(tops))       # 폴더 하나를 끌어다 놓음
    else:
        src, label = base, f"끌어다 놓은 파일 {len(rels)}개" if len(tops) == len(rels) else \
            f"끌어다 놓은 폴더 {len([t for t in tops if (base / t).is_dir()])}개"
    probe = None
    if m.get("probe"):
        probe = {_pkey(base / k): RangeFile(Path(k).name, e["size"], e["mtime"], e["ranges"], d / "probe" / e["bin"])
                 for k, e in _index(d).items()}
    uid = create_upload(conn, src, actor, originals=False, probe=probe,   # 0927b #12: 받은 임시 사본 — 사용자 원본이 아님
                        root_label=src != base)          # 0928(15:34): 여러 개를 놓았으면 놓은 것부터(「끌어다 놓은 파일」 빼고)
    conn.execute("UPDATE uploads SET src_label=?, src_kind='drop' WHERE id=?", (label, uid))
    conn.commit()
    m["upload_id"] = uid
    (d / "meta.json").write_text(json.dumps(m), encoding="utf-8")
    return uid


def cancel(token, actor):
    d = _dir(token)
    _own(d, actor)
    shutil.rmtree(d, ignore_errors=True)


def after_transfer(conn, uid):
    """전송 · 정리가 끝난 파일(복사됨 · 판독됨 · 중복 · 취소)은 임시 칸에서 지운다. 실패한 파일은 다시 시도용으로 남긴다.
    아직 확인하지 않은 폴더의 파일은 남긴다(창에 남아 나중에 올림)."""
    u = conn.execute("SELECT src_root, src_kind FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u or u["src_kind"] != "drop" or not u["src_root"]:
        return
    src = Path(u["src_root"])
    for r in conn.execute("SELECT rel_path FROM upload_files WHERE upload_id=? AND status NOT IN ('pending','failed')", (uid,)):
        try:
            (src / r["rel_path"]).unlink()
        except OSError:
            pass
    for p in sorted((x for x in src.rglob("*") if x.is_dir()), key=lambda x: -len(x.parts)):
        try:
            p.rmdir()
        except OSError:
            pass
    tok = next((p for p in [src] + list(src.parents) if p.parent == root()), None)
    if tok and not any(x.is_file() for x in (tok / BASE_NAME).rglob("*")):
        shutil.rmtree(tok, ignore_errors=True)


def discard_files(src, rels) -> int:
    """S5b: 지운 확인 대기 업로드가 받아 둔 파일만 임시 칸에서 지운다(앱 저장소 .drop 안일 때만).
    같은 받기의 다른 업로드(나눠 올린 나머지)가 쓰는 파일은 rels 에 없으므로 남는다. 빈 폴더 · 빈 받기는 정리."""
    src = Path(src)
    base = root().resolve()
    try:
        if base not in src.resolve().parents:
            return 0                                       # 앱이 받은 파일이 아니면 아무것도 지우지 않는다
    except OSError:
        return 0
    n = 0
    for rel in rels:
        p = src / rel
        try:
            if base in p.resolve().parents and p.is_file():
                p.unlink(); n += 1
        except OSError:
            pass
    if src.exists():
        for p in sorted((x for x in src.rglob("*") if x.is_dir()), key=lambda x: -len(x.parts)):
            try:
                p.rmdir()
            except OSError:
                pass
        try:
            src.rmdir()
        except OSError:
            pass
    tok = next((p for p in [src] + list(src.parents) if p.parent == root()), None)
    if tok and tok.exists() and not any(x.is_file() for x in (tok / BASE_NAME).rglob("*")):
        shutil.rmtree(tok, ignore_errors=True)
    return n
