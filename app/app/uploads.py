"""S3: 업로드 · 자동 정리 — 폴더 파싱(카메라 매칭) · 업로드 전 날짜 점검.

흐름 (UI 기획안 03 작업 · 04 업로드 전 확인, 기술참고 §3-3)
    create_upload(폴더)  → 폴더를 걸어 카메라별로 묶고, 파일마다 촬영 시각을 **원래 자리에서** 읽어
                           날짜를 점검한다. uploads(pending_check) · upload_folders · upload_files
    set_folder           → 카메라 선택(0928 15:34 — 별칭으로 기억하지 않음) · 확인 체크
    apply_offset         → 썸네일에 찍힌 시각으로 폴더(또는 일부 파일) 날짜 보정, change_log(entity=shot)
    start                → 확인한 폴더만 앱 저장소로 복사 · 중복 건너뜀 → 판독(runner.start_upload_run)

서버 경로(src_root · rel_path · dest_path)는 이 모듈 밖으로 내보내지 않는다 — 화면용 값은 view_* 함수만 만든다.
함수들은 커밋까지 한다(한 동작 = 한 트랜잭션).
"""
import difflib, hashlib, json, os, re, shutil, threading, traceback, unicodedata
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from .db import now
from . import codes as C
from .mediameta import read_shot, PHOTO_EXTS, RangeFile, _open as _mopen, _size as _msize
from .pipeline import MEDIA_EXTS


# ================================================================ 카메라 매칭
_BRACKETS = re.compile(r"[\[\]\(\)\{\}【】「」『』<>〈〉《》]")
_SEPS = re.compile(r"[\s_\-\.·]+")
_TAIL_NUM = re.compile(r"(\d+)$")
# 카메라 안쪽 폴더(DCIM · 100MEDIA · 100BSTLF · 100_BTCF …)는 카메라 이름으로 보지 않는다
_GENERIC = re.compile(r"^(dcim|\d{3}[a-z0-9_]{0,8}|photos?|videos?|movies?|mp4|avi|jpg)$")
# 수거 회차 폴더(「0914수거」 · 「2차 회수」 · 「20260914」)
_ROUND = re.compile(r"수거|회수|회차|^\d{4,8}$")
FILES_ONLY = "(폴더 없이 파일만)"


def normalize_name(name) -> str:
    """폴더 이름 정규화 — 「이름 자동 보정」의 기준.
    전각 → 반각(NFKC) · 괄호류 제거 · 공백/_/-/. 제거 · 끝 숫자의 앞자리 0 제거 · 영문 소문자
    예) [평두메1] (평두메1) 평두메 1 평두메01 평두메１ 평두메_1 → 평두메1"""
    s = unicodedata.normalize("NFKC", str(name or ""))
    s = _BRACKETS.sub("", s)
    s = _SEPS.sub("", s)
    m = _TAIL_NUM.search(s)
    if m:
        s = s[:m.start()] + str(int(m.group(1)))
    return s.lower()


def _stem_num(n):
    m = _TAIL_NUM.search(n)
    return (n[:m.start()], m.group(1)) if m else (n, None)


def cameras(conn):
    """활성 카메라(site_master) · 별칭 목록 — 매칭 한 번에 한 번만 읽는다"""
    cams = [{"id": r["id"], "name": r["folder_name"], "norm": normalize_name(r["folder_name"])}
            for r in conn.execute("SELECT id, folder_name FROM site_master WHERE is_active=1"
                                  " ORDER BY folder_name").fetchall()]
    alias = [{"alias": r["alias"], "camera_id": r["camera_id"], "norm": normalize_name(r["alias"])}
             for r in conn.execute("SELECT alias, camera_id FROM camera_alias").fetchall()]
    return {"cams": cams, "alias": alias, "by_id": {c["id"]: c for c in cams}}


def match_camera(conn, name, ctx=None) -> dict:
    """폴더 이름 → 카메라.
    how: exact(정확 일치) · alias(등록 별칭) · fixed(이름 자동 보정) → camera_id 확정
         suggest(비슷한 이름 — 확인 필요) · unknown(카메라 선택 필수) → camera_id None"""
    ctx = ctx or cameras(conn)
    out = {"camera_id": None, "how": "unknown", "suggestions": []}
    raw = str(name or "").strip()
    if not raw or raw == FILES_ONLY:
        return out
    for c in ctx["cams"]:
        if c["name"] == raw:
            return {**out, "camera_id": c["id"], "how": "exact"}
    for a in ctx["alias"]:
        if a["alias"] == raw and a["camera_id"] in ctx["by_id"]:
            return {**out, "camera_id": a["camera_id"], "how": "alias"}
    n = normalize_name(raw)
    if n:
        for c in ctx["cams"]:
            if c["norm"] == n:
                return {**out, "camera_id": c["id"], "how": "fixed"}
        for a in ctx["alias"]:
            if a["norm"] == n and a["camera_id"] in ctx["by_id"]:
                return {**out, "camera_id": a["camera_id"], "how": "alias"}
    # 비슷한 이름 제안(자동 배정하지 않는다) — 「평두매1」 · 「평두메7」
    stem, num = _stem_num(n)
    sug = []
    for c in ctx["cams"]:
        sc = difflib.SequenceMatcher(None, n, c["norm"]).ratio()
        cs, cn = _stem_num(c["norm"])
        if num is not None and cn is not None:
            if cs == stem:
                sc = max(sc, 0.7)                  # 글자는 같고 번호만 다름
            elif cn == num and difflib.SequenceMatcher(None, stem, cs).ratio() >= 0.6:
                sc = max(sc, 0.85)                 # 번호가 같고 글자가 비슷함(오타)
        if sc >= 0.6:
            sug.append({"camera_id": c["id"], "name": c["name"], "score": round(sc, 2)})
    sug.sort(key=lambda x: (-x["score"], x["name"]))
    if sug:
        return {**out, "how": "suggest", "suggestions": sug[:3]}
    return out


_HOW_RANK = {"exact": 0, "alias": 1, "fixed": 2, "suggest": 3, "unknown": 4}


def _pick_camera_part(parts, root_name, ctx, conn):
    """파일 위 폴더들 → (카메라 폴더 이름, 매칭, 수거 회차).
    카메라 안쪽 폴더는 빼고, 카메라로 풀리는 가장 안쪽 폴더를 고른다. 없으면 회차가 아닌 가장 안쪽."""
    if not parts:
        rn = root_name or ""
        if _ROUND.search(rn) or not rn:
            return FILES_ONLY, match_camera(conn, None, ctx), (rn or None)
        return rn, match_camera(conn, rn, ctx), None
    p, m, rnd, _i = _camera_part_at(parts, root_name, ctx, conn)
    return p, m, rnd


def _camera_part_at(parts, root_name, ctx, conn):
    """_pick_camera_part + 고른 폴더의 자리(parts 안 번호, 없으면 -1) — 0927b: 올린 폴더마다 한 줄로 나누는 기준"""
    if not parts:
        p, m, rnd = _pick_camera_part(parts, root_name, ctx, conn)
        return p, m, rnd, -1
    cands = [(i, p) for i, p in enumerate(parts) if not _GENERIC.match(normalize_name(p))]
    best = None
    for i, p in reversed(cands):
        m = match_camera(conn, p, ctx)
        if m["camera_id"]:
            best = (i, p, m)
            break
    if best is None:
        nonround = [(i, p) for i, p in cands if not _ROUND.search(p)]
        if nonround:
            i, p = nonround[-1]
        elif cands:
            i, p = cands[-1]
        else:
            i, p = 0, parts[0]
        best = (i, p, match_camera(conn, p, ctx))
    i, p, m = best
    rnd = parts[i - 1] if i > 0 else (root_name if root_name and _ROUND.search(root_name) else None)
    return p, m, rnd, i


# ================================================================ 폴더 걷기
def _iso(dt):
    return dt.replace(microsecond=0).isoformat() if dt else None


def _dt(s):
    try:
        return datetime.fromisoformat(s) if s else None
    except ValueError:
        return None


# 0928(사용자 #12): 숨김 파일은 올리지 않는다 — 이름이 「.」으로 시작하는 것(맥 「._」)만 빼던 것을
# 윈도우 숨김 · 시스템 속성 파일 · 폴더와 SD 카드 · USB 의 휴지통($RECYCLE.BIN) · System Volume Information 까지.
# 숨김 폴더 안으로는 들어가지 않는다(지운 영상이 휴지통에서 올라가지 않게). 고른 폴더 자체는 숨김이어도 그대로 본다.
HIDDEN_DIRS = {"$recycle.bin", "recycler", "recycled", "system volume information", ".trashes", ".spotlight-v100",
               ".fseventsd", ".temporaryitems"}
_WIN_HIDDEN = 0x2 | 0x4                      # FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM


def hidden_name(name) -> bool:
    n = str(name or "")
    return n.startswith(".") or n.startswith("~$") or n.lower() in HIDDEN_DIRS


def _hidden_entry(e) -> bool:
    if hidden_name(e.name):
        return True
    if os.name == "nt":
        try:
            return bool(getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0) & _WIN_HIDDEN)
        except OSError:
            return False
    return False


def list_media(root):
    """영상 · 사진만(숨김 파일 · 숨김 폴더 제외 — 0928 #12). 그 밖의 파일은 무시"""
    root = Path(root)
    out = []

    def walk(d):
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            return
        for e in entries:
            if _hidden_entry(e):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    walk(e.path)
                elif e.is_file() and os.path.splitext(e.name)[1].lower() in MEDIA_EXTS:
                    out.append(Path(e.path))
            except OSError:
                continue
    walk(root)
    return sorted(out)


def _pkey(p):
    return os.path.normcase(os.path.abspath(str(p)))


def _cam_patterns(ctx):
    """0928(사용자 15:34): 카메라마다 폴더 이름에서 찾을 모양 — 전체 이름(「평두메1」 · 「평두메01」, 뒤에 숫자가 이어지면 아님)과
    줄임(「평1」 = 이름 첫 글자 + 번호, 앞이 글자가 아니고 뒤에 숫자가 이어지지 않을 때). 번호 없는 이름(「테스트」)은 폴더 이름 전체가 같을 때만"""
    out = []
    for c in ctx["cams"]:
        n = _SEPS.sub("", unicodedata.normalize("NFKC", c["name"] or ""))
        stem, num = _stem_num(n)
        if not n:
            continue
        if num is None:
            out.append((c["id"], None, n.lower()))
            continue
        k = str(int(num))
        pats = [re.compile(re.escape(stem) + "0*" + k + r"(?!\d)", re.I)]
        if stem:
            pats.append(re.compile(r"(?<![0-9A-Za-z\uac00-\ud7a3])" + re.escape(stem[0]) + "0*" + k + r"(?!\d)", re.I))
        out.append((c["id"], pats, None))
    return out


def detect_camera(pats, parts):
    """폴더 경로(위 → 아래) → 카메라 번호. 가장 안쪽 폴더부터 보고, 한 폴더에서 카메라 하나만 분명히 보일 때만(둘 이상이면 모름).
    별칭 · 비슷한 이름 · 이름 보정으로 짐작하지 않는다(0928 사용자 15:34 「명확하게 평1 또는 평두메1이 감지된 경우에만 자동으로」)"""
    for comp in reversed([p for p in parts if p]):
        s = _SEPS.sub("", unicodedata.normalize("NFKC", str(comp)))
        hits = set()
        for cid, ps, exact in pats:
            if exact is not None:
                if s.lower() == exact:
                    hits.add(cid)
            elif any(x.search(s) for x in ps):
                hits.add(cid)
        if len(hits) == 1:
            return hits.pop()
        if len(hits) > 1:
            return None
    return None


def scan_source(conn, root, mp4_local=None, only=None, probe=None, root_label=True) -> list:
    """폴더 → 카메라 폴더 묶음 목록. 0927b(사용자 18:36): 같은 카메라로 풀려도 올린 폴더가 다르면 합치지 않는다
    (전에는 「2020 무등산 포유류」 + 「2021 무등산 포유류」처럼 한 줄로 합쳐져 첫 · 마지막 영상과 두 시각 보정이 두 폴더에 걸쳤다).
    한 카메라 폴더 안의 DCIM · 100MEDIA 같은 안쪽 폴더는 그 카메라 폴더 하나로 본다.
    only(0928 사용자 04:51 폴더 여러 개 고르기) = root 안에서 고른 폴더 이름들 — 그 폴더들만 걷는다(root 를 고른 것과 같은 묶음).
    probe(0928 사용자 12:04 끌어다 놓기 — 받기 전에 날짜 확인) = {_pkey(자리): RangeFile} — 아직 빈 자리 파일이라 크기 · 수정 시각 ·
    촬영 시각 · 지문은 화면이 먼저 보낸 부분에서 읽고, 밤낮 표본(첫 프레임)은 다 받은 뒤(resample)"""
    from .master import org_flag
    if mp4_local is None:
        mp4_local = org_flag(conn, "shot_mp4_local", C.MP4_TIME_IS_LOCAL)
    root = Path(root)
    pats = _cam_patterns(cameras(conn))
    groups = {}
    # 0928(사용자 15:34 「2/2 별칭 시스템 없애고 올린 폴더들을 나열(직접 넣은 상위 폴더부터 — 평두메2/노루/*.mp4 면 「평두메2/노루」)」):
    # 영상 · 사진이 든 폴더마다 한 줄 · 이름 = 고른 폴더부터의 경로. 카메라는 그 경로에 카메라 이름(평두메1 · 평1)이 분명히 보일 때만 채운다
    top = [root.name] if (root_label and not only) else []
    for p in ([x for n in only for x in list_media(root / n)] if only else list_media(root)):
        rel = p.relative_to(root)
        dirs = list(rel.parts[:-1])
        key = ("dir",) + tuple(dirs)
        g = groups.get(key)
        if g is None:
            label = "/".join(top + dirs) or FILES_ONLY
            cid = detect_camera(pats, [root.name] + dirs)
            g = groups[key] = {"camera_id": cid, "how": "exact" if cid else "unknown", "suggestions": [],
                               "sources": [label], "rounds": [], "files": [], "label": label}
        vf = probe.get(_pkey(p)) if probe else None
        try:
            if vf is not None:
                size, mt = vf.size, _iso(datetime.fromtimestamp(vf.mtime))
            else:
                st = p.stat()
                size, mt = st.st_size, _iso(datetime.fromtimestamp(st.st_mtime))
        except (OSError, TypeError, ValueError):
            size, mt = None, None
        s = read_shot(vf if vf is not None else p, mp4_local=mp4_local)
        g["files"].append({"rel_path": rel.as_posix(), "filename": p.name, "size": size, "fp": quick_fp(vf if vf is not None else p, size),
                           "mtime": mt, "media_kind": s["media_kind"], "shot_raw": s["shot_raw"],
                           "shot_src": s["shot_src"], "shot_at0": s["shot_at"],
                           "duration_sec": s["duration_sec"]})
    # 0928(13:25): 밤낮 표본(_sample_sat)은 밤낮 불일치 경고에만 쓰였다 — 경고를 없애며 읽지 않는다
    return [groups[k] for k in sorted(groups)]


FP_PART = 65536


def quick_fp(path, size=None):
    """0928(사용자 12:11 「메타데이터 말고 해시로 중복 분별」): 빠른 지문 = sha256(크기 8바이트(little) + 앞 64KB + 뒤 64KB)
    앞 40자(128KB 이하 파일은 통째로). 파일을 끝까지 읽지 않아 폴더를 고르자마자 경고할 수 있다. 끌어다 놓은 파일은 화면이
    같은 부분만 먼저 보내므로(drop.probe) 같은 값. 실제로 올릴 때는 전체 해시(file_hash)로 한 번 더 걸러 건너뛴다"""
    try:
        size = _msize(path) if size is None else int(size)
        h = hashlib.sha256()
        h.update(int(size).to_bytes(8, "little"))
        with _mopen(path) as f:
            if size <= 2 * FP_PART:
                h.update(f.read(size))
            else:
                h.update(f.read(FP_PART))
                f.seek(size - FP_PART)
                h.update(f.read(FP_PART))
        return h.hexdigest()[:40]
    except (OSError, ValueError, TypeError):
        return None


def _sample_sat(root, files):
    """밤낮 대조용 표본 — 시각순으로 고르게 최대 CHECK_SAT_SAMPLES 편의 첫 프레임 채도"""
    from .pipeline import read_frames, frame_saturation
    dated = sorted([f for f in files if f["shot_at0"]], key=lambda f: f["shot_at0"])
    n = len(dated)
    if not n:
        return
    k = min(n, C.CHECK_SAT_SAMPLES)
    picks = sorted({round(i * (n - 1) / max(1, k - 1)) for i in range(k)})
    for i in picks:
        f = dated[i]
        try:
            frames, _wh = read_frames(Path(root) / f["rel_path"], 1, max_frames=1)
            f["sat_pre"] = frame_saturation(frames)
        except Exception:
            f["sat_pre"] = None


# ================================================================ 날짜 점검
def _eff(f, folder_off=0):
    """보정 반영 촬영 시각(datetime) · 출처"""
    d = _dt(f.get("shot_at0"))
    off = (folder_off or 0) + (f.get("shot_offset") or 0)
    if d is None:
        return None, f.get("shot_src")
    return d + timedelta(seconds=off), ("manual" if off else f.get("shot_src"))


_NUM = re.compile(r"^(.*?)(\d+)(\D*)$")


def _seq_key(f):
    """파일 이름의 (앞글자 · 번호) — 카메라가 매기는 일련번호(IMG_0012). 폴더(100MEDIA 등)별로 따로"""
    stem = os.path.splitext(f.get("filename") or "")[0]
    m = _NUM.match(stem)
    if not m:
        return None
    parent = os.path.dirname(f.get("rel_path") or "")
    return (parent, m.group(1).lower(), m.group(3).lower()), int(m.group(2))


def _order_breaks(eff):
    """번호가 이어지는데 촬영 시각이 1시간 넘게 거꾸로 가는 곳 → 그 뒤로 시각이 회복될 때까지의 파일.
    파일 이름의 날짜를 쓰는 것이 아니라, 카메라가 매긴 **순서**와 촬영 시각의 순서를 대조한다.
    MMDDnnnn 식 이름은 날이 바뀌면 번호가 크게 뛰므로(차이 > 3) 대조하지 않는다."""
    groups = {}
    for f, d, s in eff:
        if d is None:
            continue
        k = _seq_key(f)
        if k:
            groups.setdefault(k[0], []).append((k[1], d, f["id"]))
    back = timedelta(hours=C.CHECK_ORDER_BACK_H)
    out = []
    for items in groups.values():
        items.sort()
        peak = None
        for i, (num, d, fid) in enumerate(items):
            if i and num - items[i - 1][0] <= C.CHECK_ORDER_MAX_STEP and peak and d < peak - back:
                out.append(fid)            # 시계가 뒤로 간 구간(peak 를 넘을 때까지)
                continue
            peak = d if peak is None or d > peak else peak
    return out


def _daynight(eff, loc, th):
    """밤낮 대조: 표본(첫 프레임 채도)이 적외선 흑백인데 해가 높이 떠 있거나, 컬러인데 한밤이면 모순.
    모순이 많으면 몇 시간 어긋났는지(−12 ~ +12시간) 가장 잘 맞는 차이를 함께 돌려준다."""
    from .sun import altitude
    lat, lon = loc
    samp = [(d, f.get("sat_pre"), f["id"]) for f, d, s in eff if d and f.get("sat_pre") is not None]

    def verdict(d, sat):
        alt = altitude(d, lat, lon)
        if alt >= C.CHECK_DAY_ALT:
            return "bad" if sat < th else "ok"
        if alt <= C.CHECK_NIGHT_ALT:
            return "bad" if sat >= C.CHECK_DAY_COLOR_SAT else "ok"
        return None                     # 새벽 · 해 질 녘은 판단하지 않는다

    res = [(verdict(d, sat), fid) for d, sat, fid in samp]
    dec = [(v, fid) for v, fid in res if v]
    bad = [fid for v, fid in dec if v == "bad"]
    if len(dec) < C.CHECK_DAYNIGHT_MIN or len(bad) < len(dec) * C.CHECK_DAYNIGHT_SHARE:
        return [], None
    # 몇 시간을 옮기면 맞는지: 모순이 가장 적고 판단 가능한 표본이 가장 많은 차이들(여럿일 수 있다)
    score = {}
    for h in range(-12, 13):
        if h == 0:
            continue
        vs = [v for v in (verdict(d + timedelta(hours=h), sat) for d, sat, fid in samp) if v]
        nb, ng = sum(1 for v in vs if v == "bad"), sum(1 for v in vs if v == "ok")
        if ng >= C.CHECK_DAYNIGHT_MIN and nb <= 0.15 * (nb + ng):
            score[h] = (nb, -ng)
    if not score:
        return bad, None
    top = min(score.values())
    cands = sorted(h for h, v in score.items() if v == top)
    shift = {"candidates": cands, "ampm": 12 in cands or -12 in cands}
    return bad, shift


def _clusters(items):
    """[(시각, 파일)] 시각순 → 영상 간격이 14일을 넘는 곳에서 끊은 묶음들.
    센서카메라는 영상 간격이 길어야 2주다 — 그보다 떨어진 묶음은 날짜가 동떨어진 것."""
    out, cur = [], []
    gap = timedelta(days=C.CHECK_MAX_GAP_DAYS)
    for x in items:
        if cur and x[0] - cur[-1][0] > gap:
            out.append(cur); cur = []
        cur.append(x)
    if cur:
        out.append(cur)
    return out


def _seq_neighbor(f, good, before=True):
    """같은 번호 묶음에서 f 바로 앞(before) · 뒤 번호의 「맞는」 파일 시각 — 자동 보정 제안의 기준"""
    k = _seq_key(f)
    if not k:
        return None
    best = None
    for d, g in good:
        kg = _seq_key(g)
        if not kg or kg[0] != k[0]:
            continue
        if (before and kg[1] < k[1] and (best is None or kg[1] > best[0])) or \
           (not before and kg[1] > k[1] and (best is None or kg[1] < best[0])):
            best = (kg[1], d)
    return best[1] if best else None


def _suggest_place(group, good, a, b):
    """동떨어진 묶음(또는 시계가 바뀐 구간)을 어디로 옮기면 되는지:
    파일 번호가 바로 앞인 맞는 파일 뒤 1분(없으면 바로 뒤 번호 파일 앞)에 묶음 첫 파일을 두고, 묶음 안 간격은 그대로.
    옮긴 결과가 설치 기간 안에 들어갈 때만 제안한다."""
    d0, f0 = group[0]
    dn, fn = group[-1]
    prev = _seq_neighbor(f0, good, True)
    if prev:
        off = int((prev + timedelta(minutes=1) - d0).total_seconds())
    else:
        nxt = _seq_neighbor(fn, good, False)
        if not nxt:
            return None
        off = int((nxt - timedelta(minutes=1) - dn).total_seconds())
    if all(a <= d + timedelta(seconds=off) <= b for d, f in group):
        return off
    return None


def _window(dep):
    """설치 기간 → (시작 00:00, 끝 23:59:59) 또는 None"""
    if not dep or not dep.get("installed") or not dep.get("retrieved"):
        return None
    a = _dt(dep["installed"][:10] + "T00:00:00")
    b = _dt(dep["retrieved"][:10] + "T23:59:59")
    return (a, b) if a and b else None


def _md(d):
    return d.strftime("%m-%d") if d else ""


def precheck(files, folder_off=0) -> dict:
    """설치 기간 확인 창(03-1) — 0927: 설치 기간 추정값 = 메타데이터(없으면 파일 수정 시각)상 첫 영상 ~ 마지막 영상.
    이상이 있어도 늘 채운다(동떨어진 영상 · 시계 바뀜 등은 일별 분포를 보고 사람이 판단 — 경고는 deploy_notes 만).
    반환 {notes: [], range: (첫 날짜, 마지막 날짜) 또는 None, n}"""
    dated = sorted(d for d, s in (_eff(f, folder_off) for f in files) if d)
    rng = (dated[0].date().isoformat(), dated[-1].date().isoformat()) if dated else None
    return {"notes": [], "range": rng, "n": len(dated)}


def deploy_notes(files, folder_off, dep) -> list:
    """03-1 경고 — 0927: 사람이 넣은(기본은 자동으로 채운) 설치 기간으로만 본다. 둘뿐:
    ① 설치 기간 밖 영상 ② 첫 영상 · 마지막 영상이 설치일 · 수거일과 하루 넘게 차이(설치 뒤 · 수거 전 빈 날이 김).
    오늘 날짜와 비교하는 경고는 두지 않는다. 경고가 있는 폴더는 03-1 에서 [확인]을 눌러야 [다음]"""
    win = _window(dep)
    if not win:
        return []
    a, b = win
    dated = sorted(d for d, s in (_eff(f, folder_off) for f in files) if d)
    if not dated:
        return []
    out = []
    oor = sum(1 for d in dated if d < a or d > b)
    if oor:
        out.append({"code": "out_of_range", "n": oor, "msg": f"{oor}편 설치 기간 밖"})
    tol = timedelta(days=C.DEPLOY_EDGE_DAYS)
    inside = [d for d in dated if a <= d <= b]
    if inside:
        first, last = inside[0].date(), inside[-1].date()
        if first - a.date() > tol:
            out.append({"code": "first_late", "n": 0, "msg": f"첫 영상이 설치일보다 {(first - a.date()).days}일 늦음"})
        if b.date() - last > tol:
            out.append({"code": "last_early", "n": 0, "msg": f"마지막 영상이 수거일보다 {(b.date() - last).days}일 이름"})
    return out


def check_files(files, folder_off=0, window=None, loc=None, stored=0) -> dict:
    """업로드 전 날짜 점검(04) — 기준은 ① 03-1 에서 확인한 설치 기간 ② 영상 간격 14일, 두 가지뿐.
    files: [{id, filename, rel_path, shot_at0, shot_src, shot_offset, mtime, media_kind, sat_pre}]
    window: (설치일 00:00, 수거일 23:59:59) · loc: (위도, 경도) · stored: 설치 기간 안에 이미 저장소에 있는 편수
    반환: {issues:[{code, level, n, file_ids, msg, suggest}], level, can_confirm, daily, shot_min, shot_max}
      issue.suggest = {offset_sec, scope: files|folder, text} — 자동 보정 제안(W-46 [제안 적용])"""
    from .sun import DEFAULT_LAT, DEFAULT_LON
    from .codes import NIGHT_SAT_THRESHOLD
    loc = loc or (DEFAULT_LAT, DEFAULT_LON)
    eff = [(f, *_eff(f, folder_off)) for f in files]
    dated = sorted([(d, f) for f, d, s in eff if d], key=lambda x: x[0])
    daily = Counter(d.date().isoformat() for d, f in dated)
    base = {"daily": dict(sorted(daily.items())), "issues": []}
    if not window:                                  # 03-1 을 거치지 않았으면 점검하지 않는다
        return {**base, "level": None, "can_confirm": False,
                "shot_min": _iso(dated[0][0]) if dated else None,
                "shot_max": _iso(dated[-1][0]) if dated else None}
    a, b = window
    issues = []

    def add(code, level, ids, msg, suggest=None):
        if ids or code in ("gap", "already_stored"):
            it = {"code": code, "level": level, "n": len(ids), "file_ids": ids[:500], "msg": msg}
            if suggest:
                it["suggest"] = suggest
            issues.append(it)

    src = {f["id"]: s for f, d, s in eff}
    inside = [(d, f) for d, f in dated if a <= d <= b and src[f["id"]] != "mtime"]
    outside = [(d, f) for d, f in dated if not (a <= d <= b) and src[f["id"]] != "mtime"]
    nometa = [f["id"] for f, d, s in eff if d is None or s == "mtime"]

    # 1) 설치 기간 밖 — 14일 간격으로 묶어 묶음마다 하나(시계 초기화 · 일부만 튄 파일 · 미래 날짜가 모두 여기)
    groups = _clusters(outside)
    biggest = max(groups, key=len) if groups else None
    for g in groups:
        off = None
        if not inside and g is biggest:
            # 폴더 전체가 밀림 → 첫 영상을 설치일로 옮긴다(날짜만, 시각은 그대로 — 썸네일로 다듬을 수 있음)
            off = (a.date() - g[0][0].date()).days * 86400
            if not all(a <= d + timedelta(seconds=off) <= b for d, f in g):
                off = None
        elif inside:
            off = _suggest_place(g, inside, a, b)
        sug = {"offset_sec": off, "scope": "files",
               "text": f"{_md(g[0][0] + timedelta(seconds=off))} ~ {_md(g[-1][0] + timedelta(seconds=off))}로 옮김"} \
            if off is not None else None
        rng = f"{g[0][0]:%Y-%m-%d}" + (f" ~ {g[-1][0]:%Y-%m-%d}" if g[-1][0].date() != g[0][0].date() else "")
        add("out_of_range", "block", [f["id"] for d, f in g], f"{len(g)}편 기간 밖 ({rng})", sug)

    # 2) 도중에 시계가 바뀜 — 설치 기간 안에서도 파일 번호 순서와 시각 순서가 어긋나면
    ob = _order_breaks([(f, d, "meta") for d, f in inside])
    if ob:
        seg = [(d, f) for d, f in inside if f["id"] in ob]
        good = [(d, f) for d, f in inside if f["id"] not in ob]
        off = _suggest_place(seg, good, a, b)
        add("order_break", "fix", ob, f"{len(ob)}편 도중에 시계가 바뀜",
            {"offset_sec": off, "scope": "files", "text": "앞 번호 영상 바로 뒤로 옮김"} if off is not None else None)

    # 3) 밤낮 불일치 — 0928(사용자 13:25 「밤낮 불일치는 경고 삭제」): 경고하지 않는다(_daynight 는 남겨 둠).
    #    밤낮 표본(첫 프레임 채도)도 이 경고에만 쓰였으므로 더는 읽지 않는다(폴더 읽기가 빨라짐 — scan_source · resample)

    # 4) 촬영 시각 정보 없음 — 파일 안에 시각이 없어 파일 수정 시각(대개 복사 시각)을 씀. 썸네일로만 고칠 수 있다
    if nometa:
        add("no_meta", "fix", nometa, f"{len(nometa)}편 촬영 시각 정보 없음 — 영상 속 시각으로 입력")

    # 5) 설치 기간 안에서 14일 넘게 영상이 없음(설치 직후 · 수거 직전 포함) — 카메라 고장이거나 날짜가 밀림
    pts = [a] + [d for d, f in inside] + [b]
    gaps = [(x, y) for x, y in zip(pts, pts[1:]) if (y - x).days > C.CHECK_MAX_GAP_DAYS]
    if gaps:
        add("gap", "warn", [], "14일 넘게 영상 없음 (" + ", ".join(f"{_md(x)} ~ {_md(y)}" for x, y in gaps) + ")")

    # 6) 이 설치 기간의 영상이 이미 저장소에 있음(같은 파일은 올릴 때 건너뜀)
    if stored:
        add("already_stored", "warn", [], f"이 기간 영상 {stored}편이 이미 저장소에 있음")

    lv = [i["level"] for i in issues]
    level = next((x for x in C.CHECK_LEVELS if x in lv), "ok")
    ok = [d for d, f in inside] or [d for d, f in dated]
    return {**base, "issues": issues, "level": level, "can_confirm": "block" not in lv,
            "shot_min": _iso(min(ok)) if ok else None, "shot_max": _iso(max(ok)) if ok else None}


def _stored_in_window(conn, camera_id, uid, window):
    if not camera_id or not window:
        return 0
    return conn.execute("SELECT COUNT(*) c FROM videos WHERE camera_id=? AND shot_at BETWEEN ? AND ?"
                        " AND (upload_id IS NULL OR upload_id!=?)",
                        (camera_id, _iso(window[0]), _iso(window[1]), uid)).fetchone()["c"]


def _location(conn, camera_id):
    from .sun import valid_latlon, DEFAULT_LAT, DEFAULT_LON
    if camera_id:
        r = conn.execute("SELECT pos_x, pos_y FROM site_master WHERE id=?", (camera_id,)).fetchone()
        if r and valid_latlon(r["pos_y"], r["pos_x"]):
            return float(r["pos_y"]), float(r["pos_x"])
    return DEFAULT_LAT, DEFAULT_LON


def recheck_folder(conn, fid, commit=True) -> dict:
    """폴더 한 줄을 다시 점검해 check_json 등을 갱신.
    설치 기간: 사람이 넣지 않았으면 첫 영상 ~ 마지막 영상으로 채운다(0927 — 이상이 있어도).
    deploy.notes = 03-1 오른쪽 칸 경고(deploy_notes — 설치 기간 밖 · 첫/마지막 영상 ↔ 설치/수거일 차이)"""
    f = conn.execute("SELECT * FROM upload_folders WHERE id=?", (fid,)).fetchone()
    files = [dict(r) for r in conn.execute(
        "SELECT id, filename, rel_path, shot_at0, shot_src, shot_offset, mtime, media_kind, sat_pre"
        " FROM upload_files WHERE folder_id=? AND status NOT IN ('canceled')", (fid,)).fetchall()]
    cj = json.loads(f["check_json"] or "{}")
    dep = cj.get("deploy") or {}
    pre = precheck(files, f["offset_sec"])
    cj["pre_range"] = pre["range"]
    if not dep.get("edited") and not dep.get("confirmed"):
        # 0927: 사람이 고치지 않았으면 늘 첫 영상 ~ 마지막 영상(이상이 있어도 비우지 않는다)
        dep["installed"], dep["retrieved"] = pre["range"] or (None, None)
    win = _window(dep)
    stored = _stored_in_window(conn, f["camera_id"], f["upload_id"], win)
    res = check_files(files, f["offset_sec"], win, _location(conn, f["camera_id"]), stored)
    # 첫 · 마지막 영상에 찍힌 시각을 넣었으면 [다음]에서 그 두 시각으로 폴더 전체를 맞추므로 경고하지 않는다
    notes = [] if dep.get("read") and not dep.get("confirmed") else deploy_notes(files, f["offset_sec"], dep)
    dep["notes"] = notes
    cj.update(res)
    cj["deploy"] = dep
    nv = sum(1 for x in files if x["media_kind"] != "photo")
    conn.execute("UPDATE upload_folders SET check_json=?, shot_min=?, shot_max=?, n_videos=?, n_photos=?"
                 " WHERE id=?", (json.dumps(cj, ensure_ascii=False), res["shot_min"], res["shot_max"],
                                 nv, len(files) - nv, fid))
    if not res["can_confirm"] and f["confirmed_at"]:
        conn.execute("UPDATE upload_folders SET confirmed_by=NULL, confirmed_at=NULL,"
                     " status='pending_check' WHERE id=?", (fid,))
    if commit:
        conn.commit()
    return cj


def _check_dates(a0, b0):
    for v in (a0, b0):
        if not v or not _dt(v + "T00:00:00"):
            raise UploadError("날짜 형식이 올바르지 않습니다(예: 2026-08-01)")
    if a0 > b0:
        raise UploadError("설치일이 수거일보다 늦습니다")
    # 0927: 오늘 날짜와는 비교하지 않는다(카메라 시계가 앞선 영상도 첫 · 마지막 영상 날짜 그대로 받는다)


def set_deploy(conn, uid, fid, installed_at, retrieved_at, apply_all=False, read=None) -> list:
    """03-1 에서 달력으로 고른 설치 기간(W-42). apply_all=True 면 모든 폴더에 같은 기간(N-15 「모든 폴더에
    똑같이 적용할까요?」에 [예]). 바뀐 폴더 id 목록을 돌려준다(오른쪽 칸 이상 표시는 view 로 다시 읽음)."""
    a0, b0 = str(installed_at or "")[:10], str(retrieved_at or "")[:10]
    _check_dates(a0, b0)
    q = "SELECT * FROM upload_folders WHERE upload_id=? AND status IN ('pending_check','confirmed')"
    rows = conn.execute(q + ("" if apply_all else " AND id=?"), (uid,) if apply_all else (uid, fid)).fetchall()
    if not rows:
        raise UploadError("폴더가 없습니다")
    for f in rows:
        cj = json.loads(f["check_json"] or "{}")
        dep = cj.get("deploy") or {}
        dep.update(installed=a0, retrieved=b0, edited=True, confirmed=False)
        if read is not None and f["id"] == fid:
            # S5b: 03-1 첫 · 마지막 영상에 찍힌 시각 — [다음](confirm_deploy) 때 메타데이터와 다르면 폴더 전체 보정
            dep["read"] = read if read.get("first") else None
        cj["deploy"] = dep
        conn.execute("UPDATE upload_folders SET check_json=?, confirmed_by=NULL, confirmed_at=NULL,"
                     " status='pending_check' WHERE id=?", (json.dumps(cj, ensure_ascii=False), f["id"]))
        recheck_folder(conn, f["id"], commit=False)
    conn.commit()
    return [f["id"] for f in rows]


def confirm_deploy(conn, uid, actor) -> list:
    """03-1 [다음]: 모든 폴더의 설치 기간이 채워져 있어야 04 로 넘어간다."""
    rows = conn.execute("SELECT * FROM upload_folders WHERE upload_id=? AND status IN"
                        " ('pending_check','confirmed')", (uid,)).fetchall()
    if not rows:
        raise UploadError("확인할 폴더가 없습니다")
    empty = [f["folder_name"] for f in rows
             if not _window((json.loads(f["check_json"] or "{}").get("deploy")))]
    if empty:
        raise UploadError("설치 기간을 모두 입력하세요: " + ", ".join(empty))
    for f in rows:
        cj = json.loads(f["check_json"] or "{}")
        dep = cj["deploy"]
        _check_dates(dep["installed"][:10], dep["retrieved"][:10])
        if dep.get("read") and _read_differs(conn, f, dep["read"]):
            # S5b: 03-1 에서 읽어 넣은 시각이 메타데이터와 1분 넘게 다르면 두 시각으로 폴더 전체 보정(되돌리기 가능)
            apply_two_point(conn, f["id"], actor, dep["read"]["first"], dep["read"].get("last"), commit=False)
            f = conn.execute("SELECT * FROM upload_folders WHERE id=?", (f["id"],)).fetchone()
            cj = json.loads(f["check_json"] or "{}")
            dep = cj["deploy"]
        dep.update(confirmed=True, confirmed_by=actor, confirmed_at=now())
        conn.execute("UPDATE upload_folders SET check_json=? WHERE id=?",
                     (json.dumps(cj, ensure_ascii=False), f["id"]))
        recheck_folder(conn, f["id"], commit=False)
    conn.commit()
    return [f["id"] for f in rows]


# ================================================================ 업로드 만들기 · 폴더 확인
def multi_label(names) -> str:
    """폴더 여러 개를 한 업로드로 — 이름(최근 업로드 · 서버 업로드 이름)"""
    names = list(names)
    return " + ".join(names) if len(names) <= 3 else " + ".join(names[:3]) + f" 외 {len(names) - 3}개"


def create_upload(conn, root, actor, originals=True, only=None, probe=None, root_label=True) -> int:
    """폴더를 걸어 카메라별로 묶고 날짜를 점검한다. 파일은 아직 원래 자리에 있다(pending_check).
    originals(0927b) = root 가 사용자 원본 폴더인가(경로로 올림) — 원본 정리가 그 자리의 원본을 옮긴다.
    끌어다 놓은 파일(drop)은 앱이 받아 둔 임시 사본이라 False(원본 폴더는 사람이 따로 고른다 — set_origin).
    only(0928 사용자 04:51) = root 안에서 고른 폴더들(같은 폴더 안에 나란히 있는 폴더 여러 개를 한 업로드로) —
    그 폴더들만 걷고, 원본 정리 뿌리는 파일마다 그 파일이 든 고른 폴더(org_root — 하나씩 골랐을 때와 같은 자리)."""
    root = Path(root)
    groups = scan_source(conn, root, only=only, probe=probe, root_label=root_label)
    label = multi_label(only) if only else None
    cur = conn.execute(
        "INSERT INTO uploads(created_by, created_at, status, storage_mode, src_root, message, orig_root, src_label)"
        " VALUES(?,?,?,?,?,?,?,?)", (actor, now(), "pending_check", C.UPLOAD_STORAGE_DEFAULT,
                                     str(root), label or root.name, str(root) if originals else None, label))
    uid = cur.lastrowid
    for g in groups:
        cj = {"sources": g["sources"], "rounds": g["rounds"],
              "match": {"how": g["how"], "suggestions": g["suggestions"]}}
        fc = conn.execute(
            "INSERT INTO upload_folders(upload_id, folder_name, camera_id, name_fixed, check_json, status)"
            " VALUES(?,?,?,?,?, 'pending_check')",
            (uid, g.get("label") or " + ".join(g["sources"]), g["camera_id"], 1 if g["how"] == "fixed" else 0,
             json.dumps(cj, ensure_ascii=False)))
        fid = fc.lastrowid
        conn.executemany(
            "INSERT INTO upload_files(upload_id, folder_id, rel_path, filename, size, mtime, media_kind,"
            " shot_raw, shot_src, shot_at0, duration_sec, sat_pre, status, orig_cur, org_root, fp)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'pending', ?, ?, ?)",
            [(uid, fid, x["rel_path"], x["filename"], x["size"], x["mtime"], x["media_kind"],
              x["shot_raw"], x["shot_src"], x["shot_at0"], x["duration_sec"], x.get("sat_pre"),
              str(root / x["rel_path"]) if originals else None,
              str(root / Path(x["rel_path"]).parts[0]) if (originals and only) else None, x.get("fp"))
             for x in g["files"]])
        recheck_folder(conn, fid, commit=False)
    for r in conn.execute("SELECT id FROM upload_folders WHERE upload_id=?", (uid,)).fetchall():
        recheck_folder(conn, r["id"], commit=False)     # 두 번째 돌기: 다른 카메라와의 날짜 비교
    _refresh_counts(conn, uid)
    conn.commit()
    return uid


def resample(conn, uid) -> int:
    """0928(사용자 12:04): 끌어다 놓은 파일을 날짜 확인(1 / 2) 뒤에 다 받았으면 — 받기 전에는 못 본 것을 채운다.
    크기 · 빠른 지문을 실제 파일로 다시 읽고 폴더를 다시 점검(13:25 밤낮 불일치 경고 · 표본은 없앰).
    설치 기간 · 날짜 보정 · 확인은 그대로(recheck_folder). 반환 = 다시 읽은 파일 수"""
    u = conn.execute("SELECT src_root FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u or not u["src_root"]:
        return 0
    root = Path(u["src_root"])
    fids = [r["id"] for r in conn.execute(
        "SELECT id FROM upload_folders WHERE upload_id=? AND status IN ('pending_check','confirmed')", (uid,))]
    n = 0
    for fid in fids:
        files = [dict(r) for r in conn.execute(
            "SELECT id, rel_path, shot_at0, size, fp FROM upload_files WHERE folder_id=? AND status!='canceled'", (fid,))]
        for f in files:
            p = root / f["rel_path"]
            try:
                size = p.stat().st_size
            except OSError:
                continue
            fp = quick_fp(p, size)
            if size != f["size"] or (fp and fp != f["fp"]):
                conn.execute("UPDATE upload_files SET size=?, fp=? WHERE id=?", (size, fp or f["fp"], f["id"]))
            n += 1
    for _ in range(2):                                   # 두 번째 돌기: 다른 카메라와의 날짜 비교(create_upload 와 같이)
        for fid in fids:
            recheck_folder(conn, fid, commit=False)
    _refresh_counts(conn, uid)
    conn.commit()
    return n


def _refresh_counts(conn, uid):
    r = conn.execute(
        "SELECT SUM(media_kind!='photo') v, SUM(media_kind='photo') p FROM upload_files"
        " WHERE upload_id=? AND status NOT IN ('canceled','dup')", (uid,)).fetchone()
    cams = sorted({x["camera_id"] for x in conn.execute(
        "SELECT camera_id FROM upload_folders WHERE upload_id=? AND camera_id IS NOT NULL", (uid,))})
    nf = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status='failed'",
                      (uid,)).fetchone()["c"]
    conn.execute("UPDATE uploads SET n_videos=?, n_photos=?, n_failed=?, cameras_json=? WHERE id=?",
                 (r["v"] or 0, r["p"] or 0, nf, json.dumps(cams), uid))


class UploadError(Exception):
    """화면에 그대로 보여 줄 수 있는 거절 사유(API 가 400/409 로 바꾼다)"""


def set_folder(conn, fid, actor, camera_id=None, confirm=None) -> int:
    """카메라 선택(W-34) · 확인 체크(W-33). 반환 = 이 폴더의 id(0927b: 같은 카메라 폴더와 합치지 않으므로 늘 그대로).
    0928(사용자 15:34): 고른 카메라를 별칭(camera_alias)으로 기억하지 않는다."""
    f = conn.execute("SELECT * FROM upload_folders WHERE id=?", (fid,)).fetchone()
    if not f:
        raise UploadError("폴더가 없습니다")
    if f["status"] not in ("pending_check", "confirmed"):
        raise UploadError("이미 올린 폴더입니다")
    cj = json.loads(f["check_json"] or "{}")
    if camera_id is not None and camera_id != f["camera_id"]:
        if not conn.execute("SELECT 1 FROM site_master WHERE id=? AND is_active=1", (camera_id,)).fetchone():
            raise UploadError("등록되지 않은 카메라입니다")
        # 0928(사용자 15:34): 별칭으로 기억하지 않는다(다음 업로드도 폴더 이름에 카메라 이름이 분명할 때만 자동)
        cj.setdefault("match", {})["how"] = "chosen"
        conn.execute("UPDATE upload_folders SET camera_id=?, check_json=?, confirmed_by=NULL,"
                     " confirmed_at=NULL, status='pending_check' WHERE id=?",
                     (camera_id, json.dumps(cj, ensure_ascii=False), fid))
        # 0927b(사용자 18:36): 같은 카메라를 고른 폴더가 이미 있어도 합치지 않는다(폴더마다 설치 기간 · 날짜 보정 따로)
        recheck_folder(conn, fid, commit=False)
        _refresh_counts(conn, f["upload_id"])
    if confirm is not None:
        f = conn.execute("SELECT * FROM upload_folders WHERE id=?", (fid,)).fetchone()
        cj = json.loads(f["check_json"] or "{}")
        if confirm:
            if not f["camera_id"]:
                raise UploadError("카메라를 먼저 고르세요")
            if not cj.get("can_confirm", True):
                raise UploadError("설치 기간 밖 영상을 먼저 보정하세요")
            if not (cj.get("deploy") or {}).get("confirmed"):
                raise UploadError("설치 기간을 먼저 확인하세요")
            conn.execute("UPDATE upload_folders SET confirmed_by=?, confirmed_at=?, status='confirmed'"
                         " WHERE id=?", (actor, now(), fid))
        else:
            conn.execute("UPDATE upload_folders SET confirmed_by=NULL, confirmed_at=NULL,"
                         " status='pending_check' WHERE id=?", (fid,))
    conn.commit()
    return fid


def _merge_folders(conn, keep, fid):
    src = conn.execute("SELECT * FROM upload_folders WHERE id=?", (fid,)).fetchone()
    for row, off in ((keep, keep["offset_sec"] or 0), (src, src["offset_sec"] or 0)):
        if off:
            conn.execute("UPDATE upload_files SET shot_offset=COALESCE(shot_offset,0)+? WHERE folder_id=?",
                         (off, row["id"]))
    conn.execute("UPDATE upload_files SET folder_id=? WHERE folder_id=?", (keep["id"], fid))
    kj = json.loads(keep["check_json"] or "{}")
    sj = json.loads(src["check_json"] or "{}")
    kj["sources"] = (kj.get("sources") or []) + [x for x in sj.get("sources") or []
                                                 if x not in (kj.get("sources") or [])]
    kj["rounds"] = (kj.get("rounds") or []) + [x for x in sj.get("rounds") or []
                                               if x not in (kj.get("rounds") or [])]
    conn.execute("UPDATE upload_folders SET folder_name=?, check_json=?, offset_sec=0,"
                 " confirmed_by=NULL, confirmed_at=NULL, status='pending_check' WHERE id=?",
                 (" + ".join(kj["sources"]), json.dumps(kj, ensure_ascii=False), keep["id"]))
    conn.execute("DELETE FROM upload_folders WHERE id=?", (fid,))
    return keep["id"]


# ================================================================ 날짜 보정 · 되돌리기
def _shot_state(conn, fid):
    f = conn.execute("SELECT offset_sec FROM upload_folders WHERE id=?", (fid,)).fetchone()
    files = {str(r["id"]): r["shot_offset"] or 0 for r in conn.execute(
        "SELECT id, shot_offset FROM upload_files WHERE folder_id=?", (fid,)).fetchall()}
    return {"folder": f["offset_sec"] or 0, "files": files}


def _apply_state(conn, fid, state):
    """보정 상태를 폴더 · 파일 · (이미 판독된) videos 에 적용한다.
    videos: shot_at = 원래 값 + 보정, shot_offset = 보정 합(초), shot_src = manual(보정 0 이면 원래 출처),
    shot_raw 는 그대로 둔다."""
    conn.execute("UPDATE upload_folders SET offset_sec=? WHERE id=?", (state["folder"], fid))
    for k, v in state["files"].items():
        conn.execute("UPDATE upload_files SET shot_offset=? WHERE id=? AND folder_id=?", (v, int(k), fid))
    for r in conn.execute("SELECT * FROM upload_files WHERE folder_id=? AND video_id IS NOT NULL",
                          (fid,)).fetchall():
        d, src = _eff(dict(r), state["folder"])
        off = (state["folder"] or 0) + (r["shot_offset"] or 0)
        _video_shot_update(conn, r["video_id"], _iso(d), src, off)


def _video_shot_update(conn, vid, shot_at, shot_src, shot_offset):
    """판독된 영상의 촬영일시를 바꿀 때 함께 바뀌어야 하는 것을 한 곳에서:
    videos(shot_at · shot_src · shot_offset, shot_raw 는 그대로) · 앱 저장소 날짜 폴더(media/<카메라>/<촬영일>/)
    · 확정된 조사기록(취소 안 된 행)의 촬영일시 스냅샷. 커밋은 부르는 쪽."""
    v = conn.execute("SELECT id, src_path, filename, site_folder FROM videos WHERE id=?", (vid,)).fetchone()
    if not v:
        return
    conn.execute("UPDATE videos SET shot_at=?, shot_src=?, shot_offset=? WHERE id=?",
                 (shot_at, shot_src, shot_offset, vid))
    # 앱 저장소 안의 복사본이면 날짜 폴더를 옮긴다(원래 자리를 가리키는 0831 방식 영상은 그대로)
    try:
        src = Path(v["src_path"] or "")
        root = media_root().resolve()
        if shot_at and src.is_file() and root in src.resolve().parents:
            ddir = src.parent.parent / _dt(shot_at).strftime("%Y%m%d")
            if ddir != src.parent:
                ddir.mkdir(parents=True, exist_ok=True)
                dst = _free_name(ddir, src.name)
                shutil.move(str(src), str(dst))
                conn.execute("UPDATE videos SET src_path=?, filename=? WHERE id=?", (str(dst), dst.name, vid))
                conn.execute("UPDATE upload_files SET dest_path=?, stored_name=? WHERE video_id=?",
                             (str(dst), dst.name, vid))
                conn.execute("UPDATE observations SET filename=? WHERE video_id=?", (dst.name, vid))
                try:
                    src.parent.rmdir()          # 비었을 때만
                except OSError:
                    pass
    except Exception:
        traceback.print_exc()
    conn.execute("UPDATE observations SET shot_at=?, shot_date=?, shot_time=?, shot_src=?, updated_at=?"
                 " WHERE video_id=? AND retracted_at IS NULL",
                 (shot_at, (shot_at or "")[:10] or None, (shot_at or "")[11:16] or None, shot_src, now(), vid))


def set_video_shot(conn, vid, actor, true_at) -> dict:
    """판독 뒤 영상 한 편의 촬영일시 수정(개별 검수 05 화면). 원래 값(shot_raw)은 보존하고 보정 차이를
    shot_offset 에 남긴다. 저장소 날짜 폴더 · 확정된 조사기록도 함께. change_log(entity=shot, field=video)로 되돌린다."""
    v = conn.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
    if not v:
        raise UploadError("영상이 없습니다")
    t = _dt(str(true_at).replace(" ", "T")) if true_at else None
    if t is None:
        raise UploadError("시각 형식이 올바르지 않습니다(예: 2026-09-14T06:32:10)")
    if t > datetime.now() + timedelta(days=1):
        raise UploadError("미래 날짜는 넣을 수 없습니다")
    cur = _dt(v["shot_at"])
    base = cur - timedelta(seconds=v["shot_offset"] or 0) if cur else None
    off = int((t - base).total_seconds()) if base else 0
    before = {"shot_at": v["shot_at"], "shot_src": v["shot_src"], "shot_offset": v["shot_offset"] or 0}
    after = {"shot_at": _iso(t), "shot_src": "manual", "shot_offset": off}
    _video_shot_update(conn, vid, after["shot_at"], "manual", off)
    uf = conn.execute("SELECT uf.id, f.offset_sec FROM upload_files uf JOIN upload_folders f ON f.id=uf.folder_id"
                      " WHERE uf.video_id=?", (vid,)).fetchone()
    if uf:                                       # 업로드 기록도 맞춘다(폴더 보정 + 파일 보정 = 영상 보정)
        conn.execute("UPDATE upload_files SET shot_offset=? WHERE id=?", (off - (uf["offset_sec"] or 0), uf["id"]))
    from .records import change
    cid = change(conn, "shot", vid, vid, "video", before, after, actor)
    conn.commit()
    r = conn.execute("SELECT shot_at, shot_src, filename FROM videos WHERE id=?", (vid,)).fetchone()
    return {"change_id": cid, "shot_at": r["shot_at"], "shot_src": r["shot_src"], "filename": r["filename"],
            "before": before["shot_at"]}


def apply_offset(conn, fid, actor, true_at=None, ref_file_id=None, file_ids=None, issue=None,
                 use_suggest=False) -> dict:
    """썸네일에 찍힌 시각(true_at)을 넣으면 차이를 계산해 적용한다(W-35 · W-36).
    file_ids 없음 → 폴더 전체(시계 초기화 · 복사 시각): upload_folders.offset_sec
    file_ids 있음 → 그 파일들만(일부만 튐 — 보통 한 편씩): upload_files.shot_offset
    shot_raw · shot_at0(원래 값)은 보존, 보정된 파일의 출처는 manual. change_log(entity=shot)로 되돌린다."""
    f = conn.execute("SELECT * FROM upload_folders WHERE id=?", (fid,)).fetchone()
    if not f:
        raise UploadError("폴더가 없습니다")
    if use_suggest:
        return _apply_suggest(conn, f, actor, issue)
    t = _dt(str(true_at).replace(" ", "T")) if true_at else None
    if t is None:
        raise UploadError("시각 형식이 올바르지 않습니다(예: 2026-09-14T06:32:10)")
    ids = [int(x) for x in (file_ids or [])]
    if issue and not ids:
        # 점검 결과 한 묶음에만(예: 도중에 시계가 바뀐 구간 · 시계 초기화된 파일만) — 기준은 그 묶음의 가장 이른 파일
        it = next((i for i in json.loads(f["check_json"] or "{}").get("issues") or [] if i["code"] == issue), None)
        if not it or not it.get("file_ids"):
            raise UploadError("그 점검 결과가 이 폴더에 없습니다")
        ids = [r["id"] for r in conn.execute(
            f"SELECT id FROM upload_files WHERE id IN ({','.join('?' * len(it['file_ids']))})"
            " ORDER BY shot_at0, filename", it["file_ids"]).fetchall()]
    ref_id = int(ref_file_id) if ref_file_id else (ids[0] if ids else None)
    if ref_id is None:
        r = conn.execute("SELECT id FROM upload_files WHERE folder_id=? AND shot_at0 IS NOT NULL"
                         " ORDER BY shot_at0, filename LIMIT 1", (fid,)).fetchone()
        ref_id = r["id"] if r else None
    ref = conn.execute("SELECT * FROM upload_files WHERE id=? AND folder_id=?", (ref_id, fid)).fetchone()
    if not ref:
        raise UploadError("기준 파일이 이 폴더에 없습니다")
    before = _shot_state(conn, fid)
    after = json.loads(json.dumps(before))
    base = _dt(ref["shot_at0"])
    if base is None:
        # 날짜를 못 읽은 파일: 넣은 시각을 그 파일의 원래 값으로 삼는다(다른 파일에는 적용하지 않음)
        conn.execute("UPDATE upload_files SET shot_at0=?, shot_src='manual' WHERE id=?", (_iso(t), ref_id))
        after["files"][str(ref_id)] = -(before["folder"] or 0)
    elif ids:
        delta = int((t - base).total_seconds()) - (before["folder"] or 0)
        for i in ids:
            if str(i) in after["files"]:
                after["files"][str(i)] = delta
    else:
        after["folder"] = int((t - base).total_seconds()) - (ref["shot_offset"] or 0)
    _apply_state(conn, fid, after)
    from .records import change
    cid = change(conn, "shot", fid, None, "offset", before, after, actor,
                 batch_id=f"upload{f['upload_id']}")
    cj = recheck_folder(conn, fid, commit=False)
    conn.commit()
    return {"change_id": cid, "offset_sec": after["folder"],
            "file_offsets": {k: v for k, v in after["files"].items() if v},
            "shot_min": cj.get("shot_min"), "shot_max": cj.get("shot_max"), "check": _pub_check(cj)}


def _apply_suggest(conn, f, actor, issue):
    """자동 보정 제안(W-46 [제안 적용]) — 점검 결과에 붙은 차이를 그 묶음(또는 폴더 전체)에 더한다"""
    fid = f["id"]
    it = next((i for i in json.loads(f["check_json"] or "{}").get("issues") or [] if i["code"] == issue), None)
    sug = (it or {}).get("suggest")
    if not sug or sug.get("offset_sec") is None:
        raise UploadError("이 점검 결과에는 자동 보정 제안이 없습니다 — 영상 속 시각을 입력하세요")
    off = int(sug["offset_sec"])
    before = _shot_state(conn, fid)
    after = json.loads(json.dumps(before))
    if sug.get("scope") == "folder":
        after["folder"] = (before["folder"] or 0) + off
    else:
        for i in it["file_ids"]:
            if str(i) in after["files"]:
                after["files"][str(i)] = (after["files"][str(i)] or 0) + off
    _apply_state(conn, fid, after)
    from .records import change
    cid = change(conn, "shot", fid, None, "offset", before, after, actor, batch_id=f"upload{f['upload_id']}")
    cj = recheck_folder(conn, fid, commit=False)
    conn.commit()
    return {"change_id": cid, "offset_sec": after["folder"], "applied": off,
            "file_offsets": {k: v for k, v in after["files"].items() if v},
            "shot_min": cj.get("shot_min"), "shot_max": cj.get("shot_max"), "check": _pub_check(cj)}


def _ordered_files(conn, fid):
    """메타데이터 순서(원래 촬영 시각 → 파일 이름) — 03-1 · 04 의 「첫 · 마지막 영상」과 같은 순서.
    촬영 시각이 사실상 모두 같으면(1분 이내 — 시각 정보 없이 복사 시각 − 길이만 있는 폴더) 파일 이름 순서.
    길이가 조금씩 다른 영상은 「수정 시각 − 길이」가 몇 초씩 거꾸로 벌어져 번호 순서가 뒤집히기 때문"""
    rows = conn.execute("SELECT * FROM upload_files WHERE folder_id=? AND status!='canceled'"
                        " ORDER BY shot_at0 IS NULL, shot_at0, filename", (fid,)).fetchall()
    ts = [_dt(r["shot_at0"]) for r in rows if r["shot_at0"]]
    if len(ts) == len(rows) and ts and (max(ts) - min(ts)).total_seconds() <= 60:
        rows = sorted(rows, key=lambda r: (os.path.dirname(r["rel_path"] or ""), r["filename"]))
    return rows


def apply_two_point(conn, fid, actor, first_at, last_at=None, commit=True) -> dict:
    """S5b: 첫 · 마지막 영상 두 편의 첫 프레임에 찍힌 시각으로 폴더 전체를 보정한다(W-35 · W-36, 시연판 확정 규칙).
    사이 영상은 메타데이터 간격 비율대로 두 시각 사이에 놓는다 — 메타데이터가 모두 같으면(시각 정보 없음)
    파일 순서대로 고르게. 원래 값(shot_at0 · shot_raw)은 그대로, 파일마다 보정 차이를 shot_offset 에 둔다.
    change_log(entity=shot, field=offset) 한 줄 — 되돌리기는 POST /api/changes/{id}/undo(S3 경로 그대로)."""
    f = conn.execute("SELECT * FROM upload_folders WHERE id=?", (fid,)).fetchone()
    if not f:
        raise UploadError("폴더가 없습니다")
    if f["status"] not in ("pending_check", "confirmed"):
        raise UploadError("이미 올린 폴더입니다")
    A = _dt(str(first_at or "").replace(" ", "T"))
    B = _dt(str(last_at or first_at or "").replace(" ", "T"))
    if A is None or B is None:
        raise UploadError("시각 형식이 올바르지 않습니다(예: 2026-09-14T06:32)")
    if B < A:
        raise UploadError("마지막 영상 시각이 첫 영상보다 앞섭니다")
    if B > datetime.now() + timedelta(days=1):
        raise UploadError("미래 날짜는 넣을 수 없습니다")
    rows = _ordered_files(conn, fid)
    if not rows:
        raise UploadError("파일이 없습니다")
    n = len(rows)
    orig = [_dt(r["shot_at0"]) for r in rows]
    o0, o1 = orig[0], orig[-1]
    span = (o1 - o0).total_seconds() if o0 and o1 else 0
    total = (B - A).total_seconds()
    before = _shot_state(conn, fid)
    after = {"folder": 0, "files": dict(before["files"])}
    # 0927b(사용자 18:36): 첫 · 마지막 영상의 시계 오차가 서로 다르면(1시간 · 기간의 1% 넘게) 폴더 안에 시계가 다른 영상이
    # 섞인 것(카메라 시계 초기화 · 날짜가 다른 폴더 · 복사 날짜로 읽힌 파일) — 한 직선으로 늘이거나 줄이면 맞는 영상까지 틀어진다.
    # 그때는 14일 넘게 끊긴 묶음으로 나눠 앞 묶음은 첫 영상 기준, 뒤 묶음은 마지막 영상 기준으로 옮기기만 하고 가운데는 그대로
    mode, split = "linear", None
    if n > 1 and span > 60 and o0 and o1:
        dA, dB = (A - o0).total_seconds(), (B - o1).total_seconds()
        if abs(dA - dB) > max(3600, 0.01 * span):
            runs, cur = [], [0]
            gap = C.CHECK_MAX_GAP_DAYS * 86400
            for k in range(1, n):
                prev = next((orig[j] for j in range(k - 1, -1, -1) if orig[j] is not None), None)
                if orig[k] is not None and prev is not None and (orig[k] - prev).total_seconds() > gap:
                    runs.append(cur); cur = []
                cur.append(k)
            runs.append(cur)
            if len(runs) > 1:
                mode = "split"
                split = {k: dA for k in runs[0]}
                split.update({k: dB for k in runs[-1]})
    for k, (r, o) in enumerate(zip(rows, orig)):
        if mode == "split":
            if k not in split:
                continue                                  # 가운데 묶음 — 그대로
            t = (o + timedelta(seconds=split[k])) if o is not None else (A if k in runs[0] else B)
        elif n == 1:
            t = A
        elif span > 60 and o is not None:
            t = A + timedelta(seconds=(o - o0).total_seconds() * total / span)
        else:
            t = A + timedelta(seconds=total * k / (n - 1))
        if o is None:              # 날짜를 못 읽은 파일: 계산한 시각을 그 파일의 원래 값으로 삼는다
            conn.execute("UPDATE upload_files SET shot_at0=?, shot_src='manual' WHERE id=?", (_iso(t), r["id"]))
            after["files"][str(r["id"])] = 0
        else:
            after["files"][str(r["id"])] = int(round((t - o).total_seconds()))
    _apply_state(conn, fid, after)
    from .records import change
    cid = change(conn, "shot", fid, None, "offset", before, after, actor, batch_id=f"upload{f['upload_id']}")
    cj = recheck_folder(conn, fid, commit=False)
    if commit:
        conn.commit()
    out = {"change_id": cid, "offset_sec": 0, "mode": mode,
           "file_offsets": {k: v for k, v in after["files"].items() if v},
           "shot_min": cj.get("shot_min"), "shot_max": cj.get("shot_max"), "check": _pub_check(cj)}
    if mode == "split":
        out["split"] = {"first": len(runs[0]), "last": len(runs[-1]), "kept": n - len(runs[0]) - len(runs[-1])}
    return out


def _read_differs(conn, f, read) -> bool:
    """03-1 에서 읽어 넣은 첫 · 마지막 시각이 지금 값(보정 반영)과 1분 넘게 다른가"""
    rows = _ordered_files(conn, f["id"])
    if not rows or not read or not read.get("first"):
        return False
    pairs = [(rows[0], read.get("first"))] + ([(rows[-1], read.get("last"))] if len(rows) > 1 and read.get("last") else [])
    for r, v in pairs:
        cur, _ = _eff(dict(r), f["offset_sec"])
        t = _dt(str(v).replace(" ", "T"))
        if t is None or cur is None or abs((t - cur).total_seconds()) > 60:
            return True
    return False


def undo_change(conn, cid, actor) -> dict:
    """변경 이력 한 줄 되돌리기. S3 는 entity=shot(날짜 보정)만 — 나머지는 S4.
    같은 폴더에 그 뒤 보정이 남아 있으면 순서가 꼬이므로 가장 최근 것부터 되돌린다."""
    r = conn.execute("SELECT * FROM change_log WHERE id=?", (cid,)).fetchone()
    if not r:
        raise UploadError("변경 이력이 없습니다")
    if r["undone_at"]:
        raise UploadError("이미 되돌렸습니다")
    if r["entity"] != "shot":
        raise NotImplementedError(r["entity"])
    grp = r["grp"] if "grp" in r.keys() else None
    if grp and r["field"] == "offset":
        return _undo_shot_grp(conn, grp, actor)          # 0928(04:51): 설치 기간에 맞게 조정(폴더 여러 개 한 번에)
    later = conn.execute("SELECT id FROM change_log WHERE entity='shot' AND entity_id=? AND field=? AND id>?"
                         " AND undone_at IS NULL", (r["entity_id"], r["field"], cid)).fetchone()
    if later:
        raise UploadError("나중에 한 보정부터 되돌리세요")
    if r["field"] == "video":                    # 영상 한 편 수정(05 화면)
        b = json.loads(r["before"])
        _video_shot_update(conn, r["entity_id"], b["shot_at"], b["shot_src"], b["shot_offset"])
        uf = conn.execute("SELECT uf.id, f.offset_sec FROM upload_files uf JOIN upload_folders f"
                          " ON f.id=uf.folder_id WHERE uf.video_id=?", (r["entity_id"],)).fetchone()
        if uf:
            conn.execute("UPDATE upload_files SET shot_offset=? WHERE id=?",
                         ((b["shot_offset"] or 0) - (uf["offset_sec"] or 0), uf["id"]))
        conn.execute("UPDATE change_log SET undone_by=?, undone_at=? WHERE id=?", (actor, now(), cid))
        conn.commit()
        v = conn.execute("SELECT shot_at, shot_src FROM videos WHERE id=?", (r["entity_id"],)).fetchone()
        return {"ok": True, "video_id": r["entity_id"], "shot_at": v["shot_at"], "shot_src": v["shot_src"]}
    fid = r["entity_id"]
    if not conn.execute("SELECT 1 FROM upload_folders WHERE id=?", (fid,)).fetchone():
        raise UploadError("폴더가 없어졌습니다")
    _apply_state(conn, fid, json.loads(r["before"]))
    conn.execute("UPDATE change_log SET undone_by=?, undone_at=? WHERE id=?", (actor, now(), cid))
    cj = recheck_folder(conn, fid, commit=False)
    conn.commit()
    return {"ok": True, "folder_id": fid, "shot_min": cj.get("shot_min"),
            "shot_max": cj.get("shot_max"), "check": _pub_check(cj)}


def _undo_shot_grp(conn, grp, actor) -> dict:
    """한 동작으로 여러 폴더를 보정한 것(같은 grp)을 한 번에 되돌린다 — 폴더마다 그 뒤 보정이 남아 있으면 거절"""
    rows = conn.execute("SELECT * FROM change_log WHERE grp=? AND entity='shot' AND field='offset' AND undone_at IS NULL"
                        " ORDER BY id DESC", (grp,)).fetchall()
    if not rows:
        raise UploadError("이미 되돌렸습니다")
    ids = [x["id"] for x in rows]
    for x in rows:
        later = conn.execute("SELECT id FROM change_log WHERE entity='shot' AND entity_id=? AND field='offset' AND id>?"
                             f" AND undone_at IS NULL AND id NOT IN ({','.join('?' * len(ids))})",
                             (x["entity_id"], x["id"], *ids)).fetchone()
        if later:
            raise UploadError("나중에 한 보정부터 되돌리세요")
    t = now()
    out = []
    for x in rows:
        fid = x["entity_id"]
        if not conn.execute("SELECT 1 FROM upload_folders WHERE id=?", (fid,)).fetchone():
            continue
        _apply_state(conn, fid, json.loads(x["before"]))
        conn.execute("UPDATE change_log SET undone_by=?, undone_at=? WHERE id=?", (actor, t, x["id"]))
        recheck_folder(conn, fid, commit=False)
        out.append(fid)
    conn.commit()
    return {"ok": True, "folder_ids": out, "undone": ids}


# ================================================================ 0928(사용자 05:08) 설치 기간에 맞게 조정 · 영상별 직접 입력
def _fit_moves(dated, a, b):
    """설치 기간 밖 영상(시각순 [(시각, 파일)], 시각 정보 없는 파일 제외)을 기간 안으로 옮길 차이(초) {파일 id: 더할 초}.
    기간 안 영상은 그대로. 기간 밖 묶음(14일 넘게 끊긴 곳에서 나눔)마다:
    ① 파일 번호가 바로 앞 · 뒤인 기간 안 영상 곁으로(점검 결과의 자동 보정 제안과 같음)
    ② 그렇게 못 하면 기간보다 앞 묶음은 설치일, 뒤 묶음은 수거일로 날짜만 옮김(시각 · 묶음 안 간격 그대로)
    ③ 그래도 기간에 다 안 들어가면(묶음이 기간보다 김) 기간 안에 비율대로 펼침.
    기간 안 영상이 하나도 없으면(폴더 전체가 밀림) 폴더 전체를 한 묶음으로 — 첫 영상을 설치일로."""
    inside = [(d, f) for d, f in dated if a <= d <= b]
    outside = [(d, f) for d, f in dated if not (a <= d <= b)]
    groups = [outside] if outside and not inside else _clusters(outside)
    moves = {}
    for g in groups:
        g0, gn = g[0][0], g[-1][0]
        off = _suggest_place(g, inside, a, b) if inside else None
        if off is None:
            if not inside or g0 < a:
                off = int((datetime.combine(a.date(), g0.time()) - g0).total_seconds())
            else:
                off = int((datetime.combine(b.date(), gn.time()) - gn).total_seconds())
        if all(a <= d + timedelta(seconds=off) <= b for d, f in g):
            for d, f in g:
                moves[f["id"]] = off
            continue
        A = datetime.combine(a.date(), g0.time())
        B = datetime.combine(b.date(), gn.time())
        if B < A:
            A, B = a, b
        span = (gn - g0).total_seconds()
        for k, (d, f) in enumerate(g):
            frac = ((d - g0).total_seconds() / span) if span > 0 else (k / max(1, len(g) - 1))
            t = A + timedelta(seconds=frac * (B - A).total_seconds())
            moves[f["id"]] = int((t - d).total_seconds())
    return moves


def fit_period(conn, uid, actor, folder_ids=None) -> dict:
    """04(2 / 2): 03-1(1 / 2)에서 넣은 설치 기간에 맞게 기간 밖 영상을 옮긴다(사람이 [조정]을 누른 때만).
    파일마다 보정 차이(upload_files.shot_offset)에 더한다 — 원래 값은 그대로. 폴더마다 change_log 한 줄(같은 grp —
    되돌리기 한 번에 모두). 반환 {change_id, folders: [{id, name, n}], n}"""
    from .records import change, new_grp
    q = "SELECT * FROM upload_folders WHERE upload_id=? AND status IN ('pending_check','confirmed')"
    rows = conn.execute(q, (uid,)).fetchall()
    if folder_ids:
        want = {int(x) for x in folder_ids}
        rows = [f for f in rows if f["id"] in want]
    grp, cid, out = new_grp(), None, []
    for f in rows:
        cj = json.loads(f["check_json"] or "{}")
        win = _window(cj.get("deploy"))
        if not win:
            continue
        files = [dict(r) for r in conn.execute(
            "SELECT id, filename, rel_path, shot_at0, shot_src, shot_offset FROM upload_files"
            " WHERE folder_id=? AND status NOT IN ('canceled')", (f["id"],))]
        dated = sorted([(d, x) for x in files for d, s in [_eff(x, f["offset_sec"])] if d and s != "mtime"],
                       key=lambda y: (y[0], y[1]["filename"]))
        moves = _fit_moves(dated, *win)
        if not moves:
            continue
        before = _shot_state(conn, f["id"])
        after = json.loads(json.dumps(before))
        for i, mv in moves.items():
            if str(i) in after["files"]:
                after["files"][str(i)] = (after["files"][str(i)] or 0) + mv
        _apply_state(conn, f["id"], after)
        cid = change(conn, "shot", f["id"], None, "offset", before, after, actor,
                     batch_id=f"upload{f['upload_id']}", grp=grp)
        recheck_folder(conn, f["id"], commit=False)
        out.append({"id": f["id"], "name": f["folder_name"], "n": len(moves)})
    conn.commit()
    return {"change_id": cid, "folders": out, "n": sum(x["n"] for x in out)}


def odd_files(conn, fid, limit=300) -> dict:
    """04(2 / 2) 영상별 직접 입력 — 설치 기간 밖이었거나(원래 시각) 지금 기간 밖이거나 따로 고친 영상.
    반환 {items: [{id, filename, media_kind, original, at, out, fixed}], total}"""
    f = conn.execute("SELECT * FROM upload_folders WHERE id=?", (fid,)).fetchone()
    if not f:
        raise UploadError("폴더가 없습니다")
    win = _window(json.loads(f["check_json"] or "{}").get("deploy"))
    rows = [dict(r) for r in conn.execute(
        "SELECT id, filename, rel_path, media_kind, shot_at0, shot_src, shot_offset FROM upload_files"
        " WHERE folder_id=? AND status NOT IN ('canceled') ORDER BY shot_at0 IS NULL, shot_at0, filename", (fid,))]
    items = []
    for r in rows:
        d, s = _eff(r, f["offset_sec"])
        o = _dt(r["shot_at0"])
        out_now = bool(win) and (d is None or not (win[0] <= d <= win[1]))
        out_orig = bool(win) and (o is None or not (win[0] <= o <= win[1]))
        if out_now or out_orig or (r["shot_offset"] or 0):
            items.append({"id": r["id"], "filename": r["filename"], "media_kind": r["media_kind"],
                          "original": r["shot_at0"], "at": _iso(d), "src": s, "out": out_now,
                          "fixed": bool(r["shot_offset"])})
    return {"items": items[:limit], "total": len(items)}


def _pub_check(cj):
    """check_json → 화면용(파일 id 목록은 그대로 — 파일 이름은 view 에서 붙인다)"""
    return {k: cj.get(k) for k in ("issues", "level", "can_confirm", "daily", "shot_min", "shot_max")}


# ================================================================ 전송 · 정리 · 중복
_jobs_lock = threading.Lock()
_jobs = {}            # upload_id -> {"stop": bool}
SAFE = re.compile(r'[\\/:*?"<>|]+')
CHUNK = 1 << 20


def media_root():
    """앱 저장소 = 설치 폴더 work\\media. 0928(사용자 04:31 「사본 만드는 곳 다시 C 드라이브 옛날 위치로」): c3.8 의 D:\\CamTrap\\media 를 되돌림"""
    from .config import cfg
    return cfg.work_dir / "media"


def _legacy_media():
    """c3.8(0928 04:09 판)이 프로그램 사본을 두던 D:\\CamTrap\\media — 남은 사본 정리용(새 사본은 만들지 않음)"""
    from .config import cfg
    if cfg.is_agent and os.name == "nt":
        p = Path("D:\\CamTrap\\media")
        try:
            if p.is_dir():
                return p
        except OSError:
            pass
    return None


def copy_roots() -> list:
    """이 PC 사본이 있을 수 있는 곳(앱 저장소 · 설치 폴더 work\\media · c3.8 의 D:\\CamTrap\\media) — 이 밖의 파일은 지우지 않는다"""
    from .config import cfg
    out = []
    for r in (media_root(), cfg.work_dir / "media", _legacy_media()):
        if r is None:
            continue
        try:
            rr = Path(r).resolve()
        except OSError:
            continue
        if rr not in out:
            out.append(rr)
    return out


def _safe(name):
    return SAFE.sub("_", str(name)).strip() or "미분류"


def _copy_hash(src, dst):
    """복사하면서 내용 해시(blake2b-160). 원본을 두 번 읽지 않는다"""
    h = hashlib.blake2b(digest_size=20)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        while True:
            b = fi.read(CHUNK)
            if not b:
                break
            h.update(b)
            fo.write(b)
    st = os.stat(src)
    os.utime(dst, (st.st_atime, st.st_mtime))       # 수정 시각 유지(원본 정보)
    return h.hexdigest()


def _hash_only(src):
    h = hashlib.blake2b(digest_size=20)
    with open(src, "rb") as fi:
        for b in iter(lambda: fi.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest()


def _free_name(d, name):
    """이름 같고 내용 다르면 「이름(2).확장자」"""
    p = d / name
    if not p.exists():
        return p
    stem, ext = os.path.splitext(name)
    k = 2
    while (d / f"{stem}({k}){ext}").exists():
        k += 1
    return d / f"{stem}({k}){ext}"


class SpaceError(UploadError):
    """0928(사용자 #18): 이 PC 저장 공간이 모자라 원본을 앱 저장소에 복사할 수 없음 — 화면이 「복사하지 않고 올리기」를 묻는다"""

    def __init__(self, need, free, can_ref):
        self.need, self.free, self.can_ref = need, free, can_ref
        gb = lambda b: f"{b / 2**30:.1f}GB"
        super().__init__(f"이 PC 저장 공간이 모자랍니다 — 원본 복사에 약 {gb(need)} 필요 · 남은 공간 {gb(free)}")


SPACE_MARGIN = 1 << 30                  # 복사하고도 1GB 는 남긴다(프레임 · DB · 윈도우)


def _copy_need(conn, uid, folders) -> int:
    """이 업로드(고른 폴더)와 앞에서 올리는 중 · 대기 중인 업로드가 앱 저장소에 새로 복사할 바이트"""
    q = ",".join("?" * len(folders))
    mine = conn.execute(f"SELECT COALESCE(SUM(size),0) b FROM upload_files WHERE folder_id IN ({q}) AND status='pending'",
                        folders).fetchone()["b"]
    others = conn.execute(
        "SELECT COALESCE(SUM(uf.size),0) b FROM upload_files uf JOIN uploads u ON u.id=uf.upload_id"
        " JOIN upload_folders f ON f.id=uf.folder_id WHERE u.id!=? AND u.status IN ('waiting','transferring')"
        " AND u.storage_mode!='ref' AND COALESCE(u.src_kind,'')!='drop' AND f.status='transferring' AND uf.status='pending'",
        (uid,)).fetchone()["b"]
    return int(mine or 0) + int(others or 0)


def start(conn, uid, actor, cancel_rest=False, split_rest=False, organize=None, no_copy=False) -> dict:
    """확인한 폴더만 올린다(W-37). 확인 안 한 폴더는 창에 남고(pending_check),
    cancel_rest=True 면 그 폴더들을 취소한다. 실제 전송은 백그라운드 스레드.
    0928(사용자 #18 · 100GB 업로드): 경로로 올린 업로드는 시작 전에 이 PC 공간을 본다 — 모자라면 SpaceError(아무것도 바꾸지 않음),
    no_copy=True 면 원본을 앱 저장소에 복사하지 않고 원본 폴더에서 바로 프레임을 뽑아 보낸다(storage_mode ref).
    끌어다 놓은 업로드는 이미 앱 저장소에 받아 둔 파일을 옮기기만 하므로(복사 없음) 보지 않는다."""
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise UploadError("업로드가 없습니다")
    with _jobs_lock:
        if uid in _jobs:
            raise UploadError("이미 진행 중입니다")
    ready = [r["id"] for r in conn.execute(
        "SELECT id FROM upload_folders WHERE upload_id=? AND status='confirmed'", (uid,)).fetchall()]
    rest = [r["id"] for r in conn.execute(
        "SELECT id FROM upload_folders WHERE upload_id=? AND status='pending_check'", (uid,)).fetchall()]
    if not ready:
        raise UploadError("확인한 폴더가 없습니다")
    from .config import cfg
    if u["storage_mode"] != "ref" and (u["src_kind"] or "") != "drop":
        if no_copy or cfg.is_agent:            # 0928(사용자 03:47): 프로그램의 [폴더 고르기]는 늘 사본 없이(원래 폴더에서 바로 읽음)
            conn.execute("UPDATE uploads SET storage_mode='ref' WHERE id=?", (uid,))
        else:
            need = _copy_need(conn, uid, ready)
            try:
                media_root().mkdir(parents=True, exist_ok=True)
                free = shutil.disk_usage(str(media_root())).free
            except OSError:
                free = None
            if need and free is not None and free < need + SPACE_MARGIN:
                raise SpaceError(need + SPACE_MARGIN, free, True)
    if cancel_rest and rest:
        q = ",".join("?" * len(rest))
        conn.execute(f"UPDATE upload_folders SET status='canceled' WHERE id IN ({q})", rest)
        conn.execute(f"UPDATE upload_files SET status='canceled' WHERE folder_id IN ({q})", rest)
        rest = []
    rest_uid = None
    if split_rest and rest:
        rest_uid = _split_rest(conn, uid, rest)
        rest = []
    q = ",".join("?" * len(ready))
    conn.execute(f"UPDATE upload_folders SET status='transferring' WHERE id IN ({q})", ready)
    if organize is not None:              # 0927 #21: 원본 자동 정리 — 올릴 때 물은 답
        conn.execute("UPDATE uploads SET organize=? WHERE id=?", (1 if organize else 0, uid))
    _refresh_counts(conn, uid)
    with _slot_lock:                      # 0927b: 다른 업로드를 올리는 중이면 대기(waiting) — 앞 업로드가 끝나면 kick_next 가 시작
        wait = uploading(conn, uid)
        if wait:
            conn.execute("UPDATE uploads SET status='waiting', message=NULL, wait_at=? WHERE id=?", (now(), uid))
        else:                             # 업로드 시작 시각 = 실제로 올리기 시작한 때
            conn.execute("UPDATE uploads SET status='transferring', message=NULL, started_at=COALESCE(started_at, ?),"
                         " wait_at=NULL WHERE id=?", (now(), uid))
        conn.commit()
        if not wait:
            _spawn(uid)
    out = {"folders": len(ready), "left": len(rest), "status": "waiting" if wait else "transferring"}
    if rest_uid:
        out["rest_upload_id"] = rest_uid
    return out


# ================================================================ 0927b(사용자 17:54): 원본 영상 열기(05 [원본 영상 보기])
def original_path(conn, file_hash=None, video_id=None):
    """이 PC 에 있는 그 영상의 원본 파일 — 사용자가 올린 원래 자리(원본 자동 정리로 옮겼으면 옮긴 자리) → 앱 저장소 복사본.
    올리기 도구는 영상 번호가 서버 번호라 내용 해시(file_hash)로 찾는다. 없으면 None"""
    from .config import cfg
    cands = []
    h = re.sub(r"[^0-9a-f]", "", str(file_hash or "").lower())
    if h:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(upload_files)")}
        for r in conn.execute("SELECT uf.*, u.src_root, u.src_kind FROM upload_files uf JOIN uploads u ON u.id=uf.upload_id"
                              " WHERE uf.file_hash=? ORDER BY uf.id DESC", (h,)).fetchall():
            if "orig_cur" in cols and r["orig_cur"]:
                cands.append(r["orig_cur"])
            if r["src_kind"] != "drop" and r["src_root"] and r["rel_path"]:
                cands.append(str(Path(r["src_root"]) / r["rel_path"]))
            if r["dest_path"]:
                cands.append(r["dest_path"])
    if video_id and not cfg.is_agent:
        v = conn.execute("SELECT src_path FROM videos WHERE id=?", (int(video_id),)).fetchone()
        if v and v["src_path"]:
            cands.append(v["src_path"])
    for c in cands:
        try:
            if c and Path(c).is_file():
                return Path(c)
        except OSError:
            continue
    return None


def open_file(p: Path) -> bool:
    """윈도우 기본 프로그램으로 연다(동영상 = 기본 미디어 플레이어). 윈도우가 아니면 열지 않고 False"""
    if os.name == "nt":
        os.startfile(str(p))              # noqa — 윈도우 전용
        return True
    return False


# ================================================================ 0927b(사용자 17:54): 업로드 대기열
# 「업로드 중에 다른 파일 업로드를 신청하면 대기에 올라갔다가 추후에 되도록 · 업로드가 시작되는 그 시간이 업로드 시작 시간」
# 한 번에 하나만 올린다 = 전송 · 정리(이 PC 저장소로), 올리기 도구는 서버로 프레임을 다 보낼 때까지. 판독(서버 · 한 PC 판독 줄)은
# 따로 차례를 기다리므로 여기서 잡지 않는다. 바쁜지는 이 프로세스에서 실제로 도는 일(전송 스레드 · 보내기 스레드)로 본다 —
# 비정상 종료로 DB 에 「전송 중」이 남아도 대기열이 막히지 않는다.
_slot_lock = threading.RLock()


def uploading(conn, exclude=None) -> bool:
    with _jobs_lock:
        if any(u != exclude for u in _jobs):
            return True
    from .config import cfg
    if cfg.is_agent:
        from .agent import sender
        for u in sender.active_ids():
            if u == exclude:
                continue
            r = conn.execute("SELECT uploaded_at FROM uploads WHERE id=?", (u,)).fetchone()
            if r and not r["uploaded_at"]:
                return True
    return False


def recover_interrupted() -> list:
    """0928(사용자 #18 · 100GB 업로드): 전송(복사 · 정리) 중에 프로그램이 꺼졌던(PC 재시작 · 강제 종료) 업로드 —
    전에는 「전송 중」으로 남아 멈춘 채였다([이어서]도 안 뜸). 다시 켜면 대기열 맨 앞에 두고 이어서 올린다(남은 파일부터)."""
    from .db import connect
    conn = connect()
    ids = []
    for r in conn.execute("SELECT id FROM uploads WHERE status IN ('transferring','organizing') ORDER BY id").fetchall():
        with _jobs_lock:
            if r["id"] in _jobs:
                continue
        conn.execute("UPDATE uploads SET status='waiting', wait_at='', message=NULL WHERE id=?", (r["id"],))
        ids.append(r["id"])
    conn.commit()
    return ids


def kick_next():
    """앞 업로드가 끝났으면 대기 중인 업로드 하나를 (들어온 차례대로) 시작한다. 반환 = 시작한 업로드 번호 또는 None"""
    from .db import connect
    conn = connect()
    with _slot_lock:
        if uploading(conn):
            return None
        r = conn.execute("SELECT id FROM uploads WHERE status='waiting' ORDER BY wait_at, id LIMIT 1").fetchone()
        if not r:
            return None
        conn.execute("UPDATE uploads SET status='transferring', message=NULL, started_at=COALESCE(started_at, ?),"
                     " wait_at=NULL WHERE id=?", (now(), r["id"]))
        conn.commit()
        _spawn(r["id"])
    return r["id"]


def cancel_wait(conn, uid) -> dict:
    """대기 중인 업로드를 올리기 전(확인 대기)으로 되돌린다 — 폴더 확인 · 날짜 보정은 그대로(다시 [업로드] 하거나 지울 수 있음)"""
    with _slot_lock:
        u = conn.execute("SELECT status FROM uploads WHERE id=?", (uid,)).fetchone()
        if not u:
            raise UploadError("업로드가 없습니다")
        if u["status"] != "waiting":
            raise UploadError("대기 중인 업로드가 아닙니다 — 이미 시작했습니다")
        conn.execute("UPDATE upload_folders SET status='confirmed' WHERE upload_id=? AND status='transferring'", (uid,))
        conn.execute("UPDATE uploads SET status='pending_check', wait_at=NULL WHERE id=?", (uid,))
        conn.commit()
    return {"ok": True, "status": "pending_check"}


def _split_rest(conn, uid, rest) -> int:
    """S5b(W-37 · N-4): 확인하지 않은 폴더를 새 업로드(확인 대기)로 떼어 낸다 — 올린 묶음은 그대로 전송 · 판독하고
    (업로드 하나 = 실행 하나), 남은 폴더는 작업 화면 「확인 대기」에서 나중에 확인해 따로 올린다.
    원본 자리(src_root) · 이름 · 끌어다 놓기 여부는 같다. 폴더의 설치 기간 · 보정 · 확인 상태는 그대로 옮긴다."""
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    cur = conn.execute(
        "INSERT INTO uploads(created_by, created_at, status, storage_mode, src_root, message, src_label, src_kind, orig_root)"
        " VALUES(?,?,?,?,?,?,?,?,?)", (u["created_by"], now(), "pending_check", u["storage_mode"], u["src_root"],
                                       u["message"], u["src_label"], u["src_kind"], u["orig_root"]))
    nid = cur.lastrowid
    q = ",".join("?" * len(rest))
    conn.execute(f"UPDATE upload_folders SET upload_id=? WHERE id IN ({q})", (nid, *rest))
    conn.execute(f"UPDATE upload_files SET upload_id=? WHERE folder_id IN ({q})", (nid, *rest))
    _refresh_counts(conn, nid)
    return nid


def set_origin(conn, uid, path) -> dict:
    """0927b(사용자 17:54 #12): 끌어다 놓은 업로드의 원본 폴더 — 브라우저는 파일의 원래 경로를 알려 주지 않으므로 사람이
    원본 폴더를 고른다. 받은 파일의 상대 경로 · 크기가 같은 원본을 찾아 upload_files.orig_cur 에 적는다
    (원본 정리가 그 원본을 옮긴다). 고른 폴더 = 끌어다 놓은 폴더 그 자체이거나 그 위 폴더 둘 다 받는다.
    0928(사용자 01:20): 폴더 여러 개를 한 번에 끌어다 놓으면 받은 파일의 상대 경로가 「폴더A/…」 · 「폴더B/…」라서
    폴더A 하나를 고르면 한 편도 못 찾았다(폴더A/폴더A/… 를 찾음). 이제 고른 폴더 이름과 같은 앞쪽 폴더는 떼고 찾고,
    여러 번 불러 폴더마다 원본 폴더를 따로 고를 수 있다(앞에서 찾은 파일은 그대로 · 파일마다 정리 뿌리 org_root).
    반환 {matched(지금까지 찾은 수), total, added(이번에 찾은 수), root, missing(아직 못 찾은 폴더 이름)}"""
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise UploadError("업로드가 없습니다")
    p = Path(str(path or "").strip())
    if not str(path or "").strip() or not p.is_dir():
        raise UploadError("폴더가 없습니다")
    rows = conn.execute("SELECT id, rel_path, size, orig_cur FROM upload_files WHERE upload_id=? AND status!='canceled'",
                        (uid,)).fetchall()
    if not rows:
        raise UploadError("파일이 없습니다")
    drop = u["src_kind"] == "drop"
    label = (u["src_label"] or "").strip()
    known = {r["id"] for r in rows if r["orig_cur"]} if drop else set()
    multi = drop and len({Path(r["rel_path"]).parts[0] for r in rows if len(Path(r["rel_path"]).parts) > 1}) > 1

    def ok(f, size):
        try:
            return f.is_file() and (size is None or f.stat().st_size == size)
        except OSError:
            return False

    def find(r):
        """→ (원본 파일, 정리 뿌리) 또는 None"""
        parts = Path(r["rel_path"]).parts
        cands = [(p / r["rel_path"], p / parts[0] if multi and len(parts) > 1 else p)]   # 여러 폴더의 위 폴더 — 정리는 폴더마다 그 안에서
        if drop and label and (p / label).is_dir():
            cands.append((p / label / r["rel_path"], p / label))     # 끌어다 놓은 폴더의 위 폴더를 골랐을 때
        for k in range(1, len(parts)):                                # 고른 폴더 = 상대 경로 앞쪽의 한 폴더(여러 폴더를 놓음)
            if parts[k - 1] == p.name:
                cands.append((p.joinpath(*parts[k:]), p))
        for f, base in cands:
            if ok(f, r["size"]):
                return str(f), str(base)
        return None
    hit = {}
    for r in rows:
        if r["id"] in known:
            continue
        h = find(r)
        if h:
            hit[r["id"]] = h
    matched = len(known) + len(hit)
    missing = sorted({Path(r["rel_path"]).parts[0] for r in rows if r["id"] not in known and r["id"] not in hit
                      and len(Path(r["rel_path"]).parts) > 1})
    if not hit:
        return {"matched": matched, "total": len(rows), "added": 0, "root": None, "missing": missing}
    roots = {b for _, b in hit.values()}
    root = next(iter(roots)) if len(roots) == 1 else str(p)
    conn.execute("UPDATE uploads SET orig_root=COALESCE(orig_root, ?) WHERE id=?", (root, uid)) if known else \
        conn.execute("UPDATE uploads SET orig_root=? WHERE id=?", (root, uid))
    conn.executemany("UPDATE upload_files SET orig_cur=?, org_root=? WHERE id=?", [(f, b, k) for k, (f, b) in hit.items()])
    conn.commit()
    return {"matched": matched, "total": len(rows), "added": len(hit), "root": root, "missing": missing}


# ================================================================ 0928(사용자 01:20): 같은 파일을 또 올리는지
DUP_STATUS = ("copied", "done", "dup", "queued")


def dup_hits(conn, files, exclude_upload=None) -> list:
    """[(이름, 크기, 촬영 시각 원문, 빠른 지문)] → 이미 올린 적이 있는 것 [{i, at, by, pc, label, how}].
    0928(사용자 12:11 「메타데이터 말고 해시로」): 빠른 지문(quick_fp — 크기 + 앞 · 뒤 64KB)이 같으면 같은 파일(how=fp).
    지문이 없는 옛 기록(지문을 남기기 전 업로드) · 지문을 못 만든 파일만 전처럼 이름 · 크기 · 메타데이터 촬영 시각으로(how=meta).
    실제로 올릴 때는 내용 전체 해시(file_hash)로 한 번 더 걸러 건너뛴다"""
    items = []
    for i, f in enumerate(files):
        f = tuple(f) + (None,) * (4 - len(f))
        items.append((i, f[0], None if f[1] is None else int(f[1]), f[2] or None, f[3] or None))
    if not items:
        return []
    users = {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}
    ex = (" AND u.id!=?" if exclude_upload else "")
    exa = (exclude_upload,) if exclude_upload else ()
    st = ",".join("?" * len(DUP_STATUS))
    sel = ("SELECT uf.filename, uf.size, uf.shot_raw, uf.fp, u.id uid, u.created_at, u.created_by, u.src_pc, u.src_label"
           " FROM upload_files uf JOIN uploads u ON u.id=uf.upload_id WHERE ")
    hit = {}

    def put(i, r, how):
        if i not in hit:
            hit[i] = {"i": i, "at": r["created_at"], "by": users.get(r["created_by"]), "pc": r["src_pc"],
                      "label": r["src_label"], "upload_id": r["uid"], "how": how}
    fps = {}
    for i, n, sz, shot, fp in items:
        if fp:
            fps.setdefault(fp, []).append(i)
    keys = list(fps)
    for k in range(0, len(keys), 500):
        chunk = keys[k:k + 500]
        for r in conn.execute(sel + f"uf.fp IN ({','.join('?' * len(chunk))}) AND uf.status IN ({st})" + ex +
                              " ORDER BY u.created_at", (*chunk, *DUP_STATUS, *exa)).fetchall():
            for i in fps.get(r["fp"], ()):
                put(i, r, "fp")
    by_name = {}
    for i, n, sz, shot, fp in items:
        if i not in hit and n and sz is not None:
            by_name.setdefault(str(n), []).append((i, sz, shot, fp))
    names = list(by_name)
    for k in range(0, len(names), 500):
        chunk = names[k:k + 500]
        rows = conn.execute(sel + f"uf.filename IN ({','.join('?' * len(chunk))}) AND uf.status IN ({st})" + ex +
                            " ORDER BY u.created_at", (*chunk, *DUP_STATUS, *exa)).fetchall()
        seen = {}
        for r in rows:
            seen.setdefault((r["filename"], r["size"]), []).append(r)
        for n in chunk:
            for i, sz, shot, fp in by_name[n]:
                # 한쪽이라도 지문이 있으면 지문으로만 본다(위에서 못 찾았으면 다른 파일) — 둘 다 없을 때만 메타데이터
                r = next((x for x in seen.get((n, sz), ()) if not (fp and x["fp"])
                          and (not shot or not x["shot_raw"] or x["shot_raw"] == shot)), None)
                if r:
                    put(i, r, "meta")
    return [hit[i] for i in sorted(hit)]


def dup_report(conn, uid) -> dict:
    """확인 대기 업로드의 파일 중 이미 올린 적이 있는 것 — 이 PC 기록 + (올리기 도구면) 서버 기록.
    반환 {total, folders: [{id, name, n, at, where}]}"""
    from .config import cfg
    rows = conn.execute("SELECT uf.id, uf.folder_id, uf.filename, uf.size, uf.shot_raw, uf.fp FROM upload_files uf"
                        " WHERE uf.upload_id=? AND uf.status IN ('pending','copied')", (uid,)).fetchall()
    files = [(r["filename"], r["size"], r["shot_raw"], r["fp"]) for r in rows]
    hits = {h["i"]: dict(h, where="이 PC") for h in dup_hits(conn, files, exclude_upload=uid)}
    server_err = None
    if cfg.is_agent and rows:
        try:
            from .agent import link
            u = conn.execute("SELECT created_by FROM uploads WHERE id=?", (uid,)).fetchone()
            tok = link.server_token(conn, u["created_by"]) if u else None
            if tok:
                for k in range(0, len(files), 5000):
                    r = link.client(tok).post("/api/ingest/dupcheck",
                                              {"files": [{"name": n, "size": sz, "shot": sh, "fp": fp} for n, sz, sh, fp in files[k:k + 5000]]})
                    for h in (r or {}).get("hits") or []:
                        i = h["i"] + k
                        if i not in hits or (h.get("at") or "") < (hits[i].get("at") or ""):
                            hits[i] = dict(h, where="서버")
        except Exception as e:              # 서버에 못 물어봐도 올리기는 막지 않는다
            server_err = str(e)[:200]
    names = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM upload_folders WHERE upload_id=?", (uid,))}
    fo = {}
    for i, h in hits.items():
        fid = rows[i]["folder_id"]
        d = fo.setdefault(fid, {"id": fid, "name": names.get(fid), "n": 0, "at": None, "who": None, "files": []})
        d["n"] += 1
        if len(d["files"]) < 5:
            d["files"].append(rows[i]["filename"])
        if not d["at"] or (h.get("at") or "") > d["at"]:
            d["at"], d["who"] = h.get("at"), " · ".join(x for x in (h.get("by"), h.get("pc")) if x)
    return {"total": len(hits), "files": len(rows), "folders": sorted(fo.values(), key=lambda x: x["id"]), "server_error": server_err}


def discard(conn, uid, actor) -> dict:
    """S5b: 확인 대기 업로드 지우기(03-1 · 04 를 닫고 남은 것, [확인한 폴더만 올리기] 뒤 남은 폴더 묶음).
    올리기 전(pending_check)만 — 전송을 시작한 업로드는 지우지 않는다. 기록(upload_files · upload_folders ·
    uploads 행)을 지우고, 끌어다 놓은 업로드는 앱이 받아 둔 임시 파일(media/.drop/…)도 지운다.
    경로로 올린 업로드의 원래 폴더 파일은 절대 건드리지 않는다. 날짜 보정 이력(change_log)은 남긴다(감사)."""
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise UploadError("업로드가 없습니다")
    if u["status"] != "pending_check" or u["run_id"]:
        raise UploadError("올리기 시작한 업로드는 지울 수 없습니다")
    with _jobs_lock:
        if uid in _jobs:
            raise UploadError("이미 진행 중입니다")
    busy = conn.execute("SELECT COUNT(*) c FROM upload_folders WHERE upload_id=? AND status NOT IN"
                        " ('pending_check','confirmed','canceled')", (uid,)).fetchone()["c"]
    if busy:
        raise UploadError("올리기 시작한 폴더가 있어 지울 수 없습니다")
    rels = [r["rel_path"] for r in conn.execute("SELECT rel_path FROM upload_files WHERE upload_id=?", (uid,))]
    nf = conn.execute("SELECT COUNT(*) c FROM upload_folders WHERE upload_id=? AND status!='canceled'",
                      (uid,)).fetchone()["c"]
    conn.execute("DELETE FROM upload_files WHERE upload_id=?", (uid,))
    conn.execute("DELETE FROM upload_folders WHERE upload_id=?", (uid,))
    conn.execute("DELETE FROM uploads WHERE id=?", (uid,))
    from .db import log
    log(conn, actor, "upload_delete", "upload", uid, f"{u['src_label'] or Path(u['src_root'] or '').name} · 폴더 {nf} · 파일 {len(rels)}")
    conn.commit()
    removed = 0
    if u["src_kind"] == "drop" and u["src_root"]:
        try:
            from .drop import discard_files
            removed = discard_files(Path(u["src_root"]), rels)
        except Exception:
            traceback.print_exc()
    return {"ok": True, "deleted": uid, "folders": nf, "files": len(rels), "removed_files": removed}


def retry(conn, uid) -> dict:
    """S5b(⚠ 오류 [다시 시도]): 실패한 파일을 다시 전송 · 판독한다. 저장소로 옮겨진 파일은 판독만,
    아니면 전송부터. 진행 중이면 거절."""
    u = conn.execute("SELECT status, src_kind FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise UploadError("업로드가 없습니다")
    if u["status"] not in ("error", "stopped", "done"):
        raise UploadError("진행 중에는 다시 시도할 수 없습니다")
    if u["src_kind"] == "agent":           # C1: 보관소에 받은 파일은 판독만 다시(받지 못한 파일은 올리기 도구가 다시 보냄)
        n = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status='failed'",
                         (uid,)).fetchone()["c"]
        if not n:
            raise UploadError("실패한 파일이 없습니다")
        conn.execute("UPDATE uploads SET status='stopped', n_failed=0, finished_at=NULL WHERE id=?", (uid,))
        conn.commit()
        return {**resume(conn, uid), "retried": n}
    rows = conn.execute("SELECT id, folder_id, dest_path, stored_name FROM upload_files"
                        " WHERE upload_id=? AND status='failed'", (uid,)).fetchall()
    if not rows:
        raise UploadError("실패한 파일이 없습니다")
    from .config import cfg
    if cfg.is_agent:                       # C2: 서버에 보낸 뒤 판독이 실패한 편 — 서버에서 판독만 다시
        n_all = len(rows)
        srv = conn.execute("SELECT uf.id, u.server_upload_id, u.created_by FROM upload_files uf JOIN uploads u"
                           " ON u.id=uf.upload_id WHERE uf.upload_id=? AND uf.status='failed'"
                           " AND uf.server_file_id IS NOT NULL", (uid,)).fetchall()
        if srv:
            from .agent import link
            from .agent.client import ServerRejected
            try:
                link.client(link.server_token(conn, srv[0]["created_by"])).post(
                    f"/api/uploads/{srv[0]['server_upload_id']}/retry")
            except ServerRejected:
                pass                         # 서버에서 이미 다시 하는 중 · 실패 편 없음
            q = ",".join("?" * len(srv))
            conn.execute(f"UPDATE upload_files SET status='copied', error=NULL WHERE id IN ({q})",
                         tuple(r["id"] for r in srv))
        rows = [r for r in rows if r["id"] not in {x["id"] for x in srv}]
        if not rows:
            conn.execute("UPDATE uploads SET status='stopped', n_failed=0, finished_at=NULL WHERE id=?", (uid,))
            conn.commit()
            return {**resume(conn, uid), "retried": n_all}
    folders = set()
    for r in rows:
        if r["stored_name"] and r["dest_path"] and Path(r["dest_path"]).is_file():
            conn.execute("UPDATE upload_files SET status='copied', error=NULL WHERE id=?", (r["id"],))
        else:
            conn.execute("UPDATE upload_files SET status='pending', error=NULL, dest_path=NULL, stored_name=NULL"
                         " WHERE id=?", (r["id"],))
            folders.add(r["folder_id"])
    if folders:
        q = ",".join("?" * len(folders))
        conn.execute(f"UPDATE upload_folders SET status='transferring' WHERE id IN ({q}) AND status='uploaded'",
                     tuple(folders))
    conn.execute("UPDATE uploads SET status='stopped', n_failed=0, finished_at=NULL WHERE id=?", (uid,))
    conn.commit()
    return {**resume(conn, uid), "retried": len(rows)}


def dismiss_failed(conn, uid, file_ids=None) -> dict:
    """0928(사용자 15:26 「오류난 항목은 없는 것 처리 → 오류를 해소하면 완료로」): 실패한 파일을 이 업로드에서 뺀다
    (status canceled — 수 · 진행에서 빠짐, 실패 사유 error 는 기록으로 남김). file_ids 가 없으면 실패한 파일 모두.
    실패가 더 없고 「오류」로 끝난 업로드면 「완료」로. 프로그램(올리기 도구)이면 서버의 그 업로드에서도 같은 파일을 뺀다.
    반환 {dismissed, left, status}"""
    from .config import cfg
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise UploadError("업로드가 없습니다")
    if u["status"] not in ("error", "done", "stopped"):
        raise UploadError("진행 중에는 실패한 파일을 뺄 수 없습니다 — 끝난 뒤에 하세요")
    q = "SELECT id, server_file_id FROM upload_files WHERE upload_id=? AND status='failed'"
    rows = conn.execute(q, (uid,)).fetchall()
    if file_ids:
        want = {int(x) for x in file_ids}
        rows = [r for r in rows if r["id"] in want]
    if not rows:
        raise UploadError("뺄 실패 파일이 없습니다")
    if cfg.is_agent and u["server_upload_id"]:
        sids = [r["server_file_id"] for r in rows if r["server_file_id"]]
        if sids:
            from .agent import link
            from .agent.client import ServerRejected
            from .inference.remote import ServerUnavailable
            tok = link.server_token(conn, u["created_by"])
            if not tok:
                raise UploadError("서버 로그인이 끊겼습니다 — 다시 로그인한 뒤 하세요")
            try:
                link.client(tok).post(f"/api/uploads/{u['server_upload_id']}/failed/dismiss", {"file_ids": sids})
            except ServerRejected:
                pass                               # 서버에서는 이미 뺐거나 실패가 아님 — 이 PC 만 맞춘다
            except ServerUnavailable as e:
                raise UploadError(f"서버에 연결할 수 없습니다: {e}")
    ids = [r["id"] for r in rows]
    for k in range(0, len(ids), 500):
        ch = ids[k:k + 500]
        conn.execute(f"UPDATE upload_files SET status='canceled' WHERE status='failed' AND id IN ({','.join('?' * len(ch))})", ch)
    _refresh_counts(conn, uid)
    left = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status='failed'", (uid,)).fetchone()["c"]
    st = u["status"]
    if st == "error" and not left:
        st = "done"
        conn.execute("UPDATE uploads SET status='done', n_failed=0, message=NULL,"
                     " finished_at=COALESCE(finished_at, ?) WHERE id=?", (now(), uid))
    else:
        conn.execute("UPDATE uploads SET n_failed=? WHERE id=?", (left, uid))
    conn.commit()
    return {"dismissed": len(ids), "left": left, "status": st}


def _spawn(uid):
    with _jobs_lock:
        _jobs[uid] = {"stop": False}
    threading.Thread(target=_transfer_worker, args=(uid,), daemon=True).start()


def stop_requested(uid):
    with _jobs_lock:
        return bool(_jobs.get(uid, {}).get("stop"))


def _transfer_worker(uid):
    try:
        _transfer_body(uid)
    finally:
        try:                                   # 0927b: 올리기가 끝났으면(또는 멈췄으면) 대기 중인 다음 업로드
            kick_next()
        except Exception:
            traceback.print_exc()


def _transfer_body(uid):
    from .db import connect
    conn = connect()
    try:
        halt = transfer(conn, uid)
        if halt:                               # 0928 #18: 공간 부족 · 원본 폴더 끊김 — 멈추고 [이어서]를 기다린다(남은 파일은 그대로)
            conn.execute("UPDATE uploads SET status='stopped', message=? WHERE id=?", (halt[:300], uid))
            conn.commit()
            return
        if stop_requested(uid):
            conn.execute("UPDATE uploads SET status='stopped' WHERE id=?", (uid,))
            conn.commit()
            return
        organize(conn, uid)
        try:                                   # S4: 끌어다 놓은 파일은 옮긴 뒤 임시 칸에서 지운다
            from .drop import after_transfer
            after_transfer(conn, uid)
        except Exception:
            traceback.print_exc()
        after_organize(conn, uid)
    except Exception as e:
        traceback.print_exc()
        conn.execute("UPDATE uploads SET status='error', message=? WHERE id=?", (str(e)[:300], uid))
        conn.commit()
    finally:
        with _jobs_lock:
            _jobs.pop(uid, None)


def _disk_full(e) -> bool:
    import errno
    return isinstance(e, OSError) and (e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112))


def _move_hash(src, dst):
    """0928 #18: 끌어다 놓은 파일(앱이 받아 둔 임시 파일)은 복사하지 않고 옮긴다 — 같은 드라이브라 곧바로 · 공간을 두 배로 쓰지 않음"""
    h = _hash_only(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return h


def transfer(conn, uid):
    """② 전송: 올릴 폴더의 파일을 앱 저장소 임시 칸(media/.incoming/u{id})으로 복사하며 해시를 잰다.
    참조(ref) 방식이면 복사 없이 해시만. 실패한 파일은 failed 로 두고 나머지는 계속.
    0928(사용자 #18 · 100GB 업로드): 이 PC 공간이 차거나 원본 폴더(외장 디스크 · USB)가 끊기면 남은 파일을 모두 실패로
    두지 않고 멈춘다 — 반환 = 멈춘 까닭(없으면 None). [이어서] 하면 남은 파일부터."""
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    root = Path(u["src_root"])
    inc = media_root() / ".incoming" / f"u{uid}"
    drop = (u["src_kind"] or "") == "drop"
    rows = conn.execute(
        "SELECT uf.* FROM upload_files uf JOIN upload_folders f ON f.id=uf.folder_id"
        " WHERE uf.upload_id=? AND f.status='transferring' AND uf.status='pending'"
        " ORDER BY uf.id", (uid,)).fetchall()
    gone = "원본 폴더에 연결할 수 없습니다(외장 디스크 · USB 연결을 확인하세요) — 다시 연결한 뒤 [이어서]를 누르세요"
    for r in rows:
        if stop_requested(uid):
            return None
        if not root.is_dir():
            return gone
        src = root / r["rel_path"]
        dest = None
        try:
            if not src.is_file():
                raise FileNotFoundError("원본 없음")
            if u["storage_mode"] == "ref":
                h, dest = _hash_only(src), src
            else:
                dest = inc / f"{r['id']}{src.suffix.lower()}"
                h = _move_hash(src, dest) if drop else _copy_hash(src, dest)
            conn.execute("UPDATE upload_files SET file_hash=?, dest_path=?, status='copied', error=NULL"
                         " WHERE id=?", (h, str(dest), r["id"]))
        except Exception as e:
            if _disk_full(e):
                if dest is not None and dest != src:
                    try:
                        dest.unlink()                  # 반쯤 쓴 사본
                    except OSError:
                        pass
                conn.commit()
                return "이 PC 저장 공간이 모자랍니다 — 공간을 비운 뒤 [이어서]를 누르세요"
            if not root.is_dir():                      # 읽는 중에 끊김
                conn.commit()
                return gone
            conn.execute("UPDATE upload_files SET status='failed', error=? WHERE id=?",
                         (str(e)[:200], r["id"]))
        conn.commit()
    return None


def organize(conn, uid):
    """③ 정리: 중복(같은 내용 해시)은 건너뛰고, 나머지는 media/<카메라>/<촬영일>/ 로 옮긴다.
    이름 같고 내용 다르면 「(2)」. 촬영일은 보정을 반영한 값(날짜를 모르면 nodate)."""
    conn.execute("UPDATE uploads SET status='organizing' WHERE id=?", (uid,))
    conn.commit()
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    rows = conn.execute(
        "SELECT uf.*, f.offset_sec folder_off, f.camera_id, s.folder_name cam_name"
        " FROM upload_files uf JOIN upload_folders f ON f.id=uf.folder_id"
        " LEFT JOIN site_master s ON s.id=f.camera_id"
        " WHERE uf.upload_id=? AND f.status='transferring' AND uf.status='copied' AND uf.stored_name IS NULL"
        " ORDER BY uf.id", (uid,)).fetchall()
    from .config import cfg
    agent = cfg.is_agent            # 올리기 도구: 중복은 서버가 가린다(이 PC DB의 옛 영상 · 지난 회차로 막지 않는다)
    for r in rows:
        try:
            dup = None if agent else conn.execute("SELECT id FROM videos WHERE file_hash=? LIMIT 1",
                                                  (r["file_hash"],)).fetchone()
            dup_f = None if dup else conn.execute(
                "SELECT id FROM upload_files WHERE file_hash=? AND id!=? AND status IN ('copied','done')"
                " AND stored_name IS NOT NULL" + (" AND upload_id=?" if agent else "") + " LIMIT 1",
                (r["file_hash"], r["id"], uid) if agent else (r["file_hash"], r["id"])).fetchone()
            if dup or dup_f:
                if u["storage_mode"] != "ref":
                    try:
                        Path(r["dest_path"]).unlink()      # 앱이 만든 임시 복사본만 지운다
                    except OSError:
                        pass
                conn.execute("UPDATE upload_files SET status='dup', dup_of=?, dest_path=NULL WHERE id=?",
                             (dup["id"] if dup else dup_f["id"], r["id"]))
                conn.commit()
                continue
            d, _src = _eff(dict(r), r["folder_off"])
            if u["storage_mode"] == "ref":
                final = Path(r["dest_path"])
            else:
                ddir = media_root() / _safe(r["cam_name"] or "미지정") / (d.strftime("%Y%m%d") if d else "nodate")
                ddir.mkdir(parents=True, exist_ok=True)
                final = _free_name(ddir, r["filename"])
                shutil.move(r["dest_path"], str(final))
            conn.execute("UPDATE upload_files SET dest_path=?, stored_name=? WHERE id=?",
                         (str(final), final.name, r["id"]))
        except Exception as e:
            conn.execute("UPDATE upload_files SET status='failed', error=? WHERE id=?", (str(e)[:200], r["id"]))
        conn.commit()
    # 확인한 설치 기간을 카메라 설치 기록으로 남긴다(다음 회차의 「앞 수거 회차보다 이른 날짜」 · 일평균 분모)
    fs = conn.execute("SELECT id, camera_id, check_json FROM upload_folders WHERE upload_id=?"
                      " AND status='transferring' AND camera_id IS NOT NULL", (uid,)).fetchall()
    for cam in {f["camera_id"] for f in fs}:           # 0927b: 같은 카메라 폴더가 여럿이면 폴더마다 한 줄(지우기는 한 번)
        conn.execute("DELETE FROM camera_deployments WHERE upload_id=? AND camera_id=?", (uid, cam))
    for f in fs:
        dep = (json.loads(f["check_json"] or "{}").get("deploy") or {})
        conn.execute("INSERT INTO camera_deployments(camera_id, installed_at, retrieved_at, upload_id, note,"
                     " created_by, created_at) VALUES(?,?,?,?,?,?,?)",
                     (f["camera_id"], dep.get("installed"), dep.get("retrieved"), uid,
                      "자동 추정" if not dep.get("edited") else "사람이 고침",
                      dep.get("confirmed_by"), now()))
    conn.execute("UPDATE upload_folders SET status='uploaded' WHERE upload_id=? AND status='transferring'",
                 (uid,))
    _refresh_counts(conn, uid)
    conn.commit()
    try:
        (media_root() / ".incoming" / f"u{uid}").rmdir()      # 비었을 때만
    except OSError:
        pass


def after_organize(conn, uid):
    """④ 판독 대기 → ⑤ 판독. 판독할 파일이 없으면(전부 중복 · 실패) 바로 끝낸다.
    C2: 올리기 도구(mode agent)는 여기서 서버로 보낸다(프레임만 — 판독은 서버)."""
    from .config import cfg
    if cfg.is_agent:
        conn.execute("UPDATE uploads SET status='queued' WHERE id=?", (uid,))
        conn.commit()
        from .agent import sender
        sender.spawn(uid)
        return
    left = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status='copied'"
                        " AND stored_name IS NOT NULL AND video_id IS NULL", (uid,)).fetchone()["c"]
    if not left:
        nf = conn.execute("SELECT COUNT(*) c FROM upload_files WHERE upload_id=? AND status='failed'",
                          (uid,)).fetchone()["c"]
        conn.execute("UPDATE uploads SET status=?, finished_at=?, uploaded_at=COALESCE(uploaded_at, ?) WHERE id=?",
                     ("error" if nf else "done", now(), now(), uid))
        conn.commit()
        return
    conn.execute("UPDATE uploads SET status='queued', uploaded_at=COALESCE(uploaded_at, ?) WHERE id=?", (now(), uid))
    conn.commit()
    from .runner import start_upload_run
    start_upload_run(uid)


def stop(conn, uid) -> dict:
    """[판독 중지](N-3) — 판독된 편수는 유지, 「이어서 판독」을 기다린다(stopped)."""
    from . import runner
    u = conn.execute("SELECT status, src_kind FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise UploadError("업로드가 없습니다")
    from .config import cfg
    if cfg.is_agent:                       # C2: 올리기 도구 — 보내기 · 서버 따라가기를 멈춘다(보낸 편은 서버가 판독)
        from .agent import sender
        if sender.stop(uid):
            return {"status": "stopping"}
    if u["src_kind"] == "agent":           # C1: 서버 판독 줄 — 기다리는 편을 붙잡아 둔다(판독 중인 편은 끝까지)
        if u["status"] not in ("transferring", "inferring", "queued"):
            raise UploadError("멈출 단계가 아닙니다")
        from . import worker
        worker.hold(conn, uid)
        return {"status": "stopped"}
    st = runner.status()
    if st.get("upload_id") == uid:
        runner.cancel()                     # 워커가 지금 편을 마치고 stopped 로 둔다
        return {"status": "stopping"}
    with _jobs_lock:
        if uid in _jobs:
            _jobs[uid]["stop"] = True       # 전송 중이면 지금 파일을 마치고 stopped
            return {"status": "stopping"}
    if u["status"] in ("queued",):
        conn.execute("UPDATE uploads SET status='stopped' WHERE id=?", (uid,))
        conn.commit()
        return {"status": "stopped"}
    raise UploadError("멈출 단계가 아닙니다")


def resume(conn, uid) -> dict:
    """「이어서 판독」 — 전송이 덜 끝났으면 전송부터, 아니면 남은 파일만 판독."""
    u = conn.execute("SELECT status, src_kind FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u:
        raise UploadError("업로드가 없습니다")
    if u["status"] not in ("stopped", "error"):
        raise UploadError("이어서 할 단계가 아닙니다")
    if u["src_kind"] == "agent":           # C1: 붙잡아 둔 편 · 실패한 편을 다시 판독 줄에
        from . import worker
        worker.release(conn, uid)
        r = conn.execute("SELECT status FROM uploads WHERE id=?", (uid,)).fetchone()
        return {"status": r["status"]}
    conn.execute("UPDATE uploads SET message=NULL WHERE id=?", (uid,))     # S7: 「GPU 서버 연결 안 됨」 안내 지움
    pending_tx = conn.execute(
        "SELECT COUNT(*) c FROM upload_files uf JOIN upload_folders f ON f.id=uf.folder_id"
        " WHERE uf.upload_id=? AND f.status='transferring'"
        " AND (uf.status='pending' OR (uf.status='copied' AND uf.stored_name IS NULL))",
        (uid,)).fetchone()["c"]
    from .config import cfg
    sending = cfg.is_agent and not conn.execute("SELECT uploaded_at FROM uploads WHERE id=?", (uid,)).fetchone()["uploaded_at"]
    if pending_tx or sending:               # 0927b: 올리기(전송 · 서버로 보내기)가 남았으면 대기열 차례를 따른다
        with _slot_lock:
            if uploading(conn, uid):
                conn.execute("UPDATE uploads SET status='waiting', wait_at=? WHERE id=?", (now(), uid))
                conn.commit()
                return {"status": "waiting"}
            if pending_tx:
                conn.execute("UPDATE uploads SET status='transferring' WHERE id=?", (uid,))
                conn.commit()
                _spawn(uid)
                return {"status": "transferring"}
            after_organize(conn, uid)          # 올리기 도구: 서버로 보내기(보내기 스레드가 차례를 잡는다)
            r = conn.execute("SELECT status FROM uploads WHERE id=?", (uid,)).fetchone()
            return {"status": r["status"]}
    after_organize(conn, uid)
    r = conn.execute("SELECT status FROM uploads WHERE id=?", (uid,)).fetchone()
    return {"status": r["status"]}


# ================================================================ 작업 = 카메라 × 촬영 날짜
def work_grid(conn, month=None) -> list:
    """작업 목록의 뼈대(결정 4: 사용자가 작업을 만들지 않는다). 예전 실행 · 새 업로드를 가리지 않고
    videos 전체를 카메라 × 촬영일로 묶는다. 촬영일이 없는 영상은 date=None 한 칸.
    API · 화면은 S4 · S5b — 여기서는 「한 목록 · 한 통계」 확인과 S4 의 재료."""
    q = ("SELECT v.camera_id, s.folder_name camera, substr(v.shot_at,1,10) d,"
         " COUNT(*) n, SUM(COALESCE(v.status,'pending')='confirmed') confirmed,"
         " SUM(COALESCE(v.status,'pending')='hold') hold, SUM(v.media_kind='photo') photos,"
         " COUNT(DISTINCT v.run_id) runs, COUNT(DISTINCT v.upload_id) uploads"
         " FROM videos v LEFT JOIN site_master s ON s.id=v.camera_id")
    args = []
    if month:
        q += " WHERE substr(v.shot_at,1,7)=?"
        args.append(month)
    q += " GROUP BY v.camera_id, d ORDER BY camera, d"
    return [{"camera_id": r["camera_id"], "camera": r["camera"], "date": r["d"], "n": r["n"],
             "confirmed": r["confirmed"] or 0, "hold": r["hold"] or 0, "photos": r["photos"] or 0,
             "pending": r["n"] - (r["confirmed"] or 0) - (r["hold"] or 0),
             "runs": r["runs"], "uploads": r["uploads"]} for r in conn.execute(q, args).fetchall()]


# ================================================================ 0928(사용자 03:47): 이 PC 사본 정리
def cleanup_copies(conn, upload_id=None) -> dict:
    """프로그램(올리기 도구): 서버로 다 보낸 파일(중복 포함)의 이 PC 사본을 지운다 — 앱 저장소(설치 폴더 work\\media ·
    c3.8 이 쓰던 D:\\CamTrap\\media) 안의 파일만. 사용자 원본 폴더의 파일은 절대 지우지 않는다. [원본 영상 보기]는 원래 자리
    (원본 정리로 옮겼으면 옮긴 자리)에서 연다. 반환 {files, bytes}"""
    roots = copy_roots()
    q = ("SELECT uf.id, uf.dest_path FROM upload_files uf WHERE uf.dest_path IS NOT NULL"
         " AND (uf.sent_at IS NOT NULL OR uf.status='dup')")
    rows = conn.execute(q + (" AND uf.upload_id=?" if upload_id else ""), (upload_id,) if upload_id else ()).fetchall()
    n = size = 0
    for r in rows:
        try:
            p = Path(r["dest_path"]).resolve()
        except (OSError, ValueError):
            continue
        if not any(root in p.parents for root in roots):
            continue                               # 원래 폴더(복사하지 않고 올림) — 그대로 둔다
        try:
            if p.is_file():
                size += p.stat().st_size
                p.unlink()
                n += 1
            conn.execute("UPDATE upload_files SET dest_path=NULL WHERE id=?", (r["id"],))
        except OSError:
            continue
    conn.commit()
    for root in roots:                             # 빈 폴더(카메라 · 날짜 · .incoming/u…) 정리 — .drop(받는 중) 은 그대로
        if not root.is_dir():
            continue
        for d, subs, fs in os.walk(root, topdown=False):
            dp = Path(d)
            if dp == root or ".drop" in dp.relative_to(root).parts[:1]:
                continue
            try:
                if not any(dp.iterdir()):
                    dp.rmdir()
            except OSError:
                pass
    lg = _legacy_media()                           # c3.8 의 D:\\CamTrap\\media 가 비었으면 폴더도 지움(받는 중인 .drop 이 있으면 그대로)
    if lg is not None:
        for d in (lg, lg.parent):
            try:
                d.rmdir()
            except OSError:
                break
    return {"files": n, "bytes": size}
