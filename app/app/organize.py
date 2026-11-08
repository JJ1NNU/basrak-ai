"""0927 #21: 원본 영상 자동 정리 — 결과를 확정할 때마다 그 영상을 올린 PC의 원본 이름을 바꾸고 종별 폴더로 옮긴다.

누가 · 어디서
- 폴더를 올릴 때(03 [업로드 시작]) 「원본 영상을 자동으로 정리할까요?」 → uploads.organize = 1 인 업로드만.
- 0927b(사용자 17:54 #12 「원본이 정리되지 않음 · 서버 영상을 정리하면 안 됨」): 정리하는 파일 = 그 PC 사용자의 원본
  (upload_files.orig_cur) — 경로로 올렸으면 그 폴더의 원본, 끌어다 놓았으면 사람이 고른 원본 폴더(uploads.set_origin)에서
  찾은 원본. 앱 저장소(work\\media) 사본 · 서버 보관소는 정리하지 않는다(전에는 앱 저장소 사본을 옮겼다).
  원본 자리를 모르면(끌어다 놓고 원본 폴더를 안 고름) 정리하지 않는다.
- 한 PC 모드(local): 같은 앱 DB의 확정 결과로. 올리기 도구(agent): 서버에서 확정 결과를 받아서
  (GET /api/organize/results — 이 모듈 results()). 서버 모드에는 원본이 없으므로 정리하지 않는다.

정리 뒤 자리 = <뿌리>\\<폴더 형식>\\<이름 형식>.<확장자>
- 뿌리: 원본 폴더(uploads.orig_root — 올린 폴더 · 고른 원본 폴더).
- 폴더 형식: {종} · {분류}\\{종} · {카메라}\\{종}. 여러 종이면 「여러 종」, 빈영상이면 「빈영상」.
- 이름 형식(계정 설정 organize.fmt): {지역} {카메라} {분류} {종} {날짜} {시각} {원래 이름}.
  {종} = 세부 종이 있으면 세부 종, 여러 종은 + 로 잇기. 세부 종을 안 고른 상위 분류군은 상위 분류군 이름.
- 같은 이름이 있으면 끝에 _2. 결과를 고치면 다시 바꾸고, 확정을 취소하면 처음 자리로 되돌린다.
"""
import re, shutil, threading, time, traceback
from datetime import datetime
from pathlib import Path

from .db import now

TOKENS = ("{지역}", "{카메라}", "{분류}", "{종}", "{날짜}", "{시각}", "{원래 이름}")
FOLDERS = ("{종}", "{분류}\\{종}", "{카메라}\\{종}")
DEFAULT = {"fmt": "{지역}_{카메라}_{분류}_{종}_{날짜}_{시각}", "folder": "{종}", "region": "무등"}
MULTI_DIR, EMPTY = "여러 종", "빈영상"
_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
POLL_SEC = 10


# ================================================================ 이름
def _safe(s, n=80):
    s = _BAD.sub("_", str(s or "")).strip().strip(".")
    s = re.sub(r"_{2,}", "_", s)
    return s[:n].strip(" ._") or "_"


def parts(res, orig_name, region):
    """확정 결과 → 토큰 값. res = {camera, shot_at, items[{species, sub_name, field}]}"""
    items = [x for x in (res.get("items") or []) if x.get("species") and x["species"] != EMPTY]
    fields = []
    for x in items:
        f = x.get("field") or ""
        if f and f not in fields:
            fields.append(f)
    fields.sort(key=lambda f: {"포유류": 0, "조류": 1}.get(f, 2))
    names = [x.get("sub_name") or x["species"] for x in items]
    t = None
    try:
        t = datetime.fromisoformat(str(res.get("shot_at"))) if res.get("shot_at") else None
    except ValueError:
        pass
    return {"{지역}": region or "", "{카메라}": res.get("camera") or "미지정",
            "{분류}": "+".join(fields), "{종}": "+".join(names) if items else EMPTY,   # 빈영상은 {분류} 비움
            "{날짜}": t.strftime("%Y%m%d") if t else "날짜없음", "{시각}": t.strftime("%H%M") if t else "",
            "{원래 이름}": Path(orig_name or "").stem, "_n": len(items)}


def _fill(fmt, p):
    s = fmt
    for k in TOKENS:
        s = s.replace(k, p[k])
    return s


def render(res, orig_name, conf):
    """→ (폴더 조각 목록, 파일 이름(확장자 제외))"""
    conf = {**DEFAULT, **(conf or {})}
    p = parts(res, orig_name, conf.get("region"))
    if p["_n"] > 1:
        dirs = [MULTI_DIR]
    elif p["_n"] == 0:
        dirs = [EMPTY]
    else:
        folder = conf["folder"] if conf.get("folder") in FOLDERS else DEFAULT["folder"]
        dirs = [_safe(_fill(x, p)) for x in folder.split("\\")]
    name = _fill(conf.get("fmt") or DEFAULT["fmt"], p)
    name = re.sub(r"^_+|_+$", "", re.sub(r"_{2,}", "_", name))      # 빈 토큰({시각} 없음 등)이 남긴 밑줄
    return dirs, _safe(name, 120)


def clean_conf(v) -> dict:
    """계정 설정 organize 검사 — prefs.put 이 부름"""
    from .prefs import PrefError
    d = {}
    if "fmt" in v:
        f = v["fmt"]
        if not isinstance(f, str) or not f.strip() or len(f) > 120:
            raise PrefError("이름 형식은 1~120자")
        if not any(t in f for t in TOKENS):
            raise PrefError("이름 형식에 {종} 같은 칸이 하나는 있어야 합니다")
        if _BAD.sub("", re.sub(r"\{[^}]*\}", "", f)) != re.sub(r"\{[^}]*\}", "", f):
            raise PrefError('이름에 쓸 수 없는 글자(\\ / : * ? " < > |)가 있습니다')
        bad = [t for t in re.findall(r"\{[^}]*\}", f) if t not in TOKENS]
        if bad:
            raise PrefError(f"모르는 칸: {', '.join(bad)}")
        d["fmt"] = f.strip()
    if "folder" in v:
        if v["folder"] not in FOLDERS:
            raise PrefError("폴더 형식은 " + " · ".join(FOLDERS))
        d["folder"] = v["folder"]
    if "region" in v:
        r = v["region"]
        if not isinstance(r, str) or len(r) > 20 or _BAD.search(r):
            raise PrefError("{지역}은 20자까지, 파일 이름에 쓸 수 있는 글자로")
        d["region"] = r.strip()
    return d


# ================================================================ 확정 결과(서버 · 한 PC 모드 공용)
def _item(conn, fid, vid):
    v = conn.execute("SELECT id, status, shot_at, site_folder, camera_id FROM videos WHERE id=?", (vid,)).fetchone() \
        if vid else None
    if not v:
        return {"id": fid, "status": "pending"}
    cam = v["site_folder"]
    if not cam and v["camera_id"]:
        s = conn.execute("SELECT folder_name FROM site_master WHERE id=?", (v["camera_id"],)).fetchone()
        cam = s["folder_name"] if s else None
    out = {"id": fid, "status": v["status"] or "pending", "camera": cam, "shot_at": v["shot_at"]}
    if out["status"] == "confirmed":
        out["items"] = [{"species": o["species"], "sub_name": o["sub_name"], "field": o["field"]}
                        for o in conn.execute("SELECT species, sub_name, field FROM observations WHERE video_id=?"
                                              " AND retracted_at IS NULL ORDER BY id", (vid,)).fetchall()]
        if not out["items"]:
            out["status"] = "pending"
    return out


def results(conn, upload_id, after=0, since=None) -> dict:
    """한 업로드의 파일별 확정 결과. after(change_log 번호) · since(시각)를 주면 그 뒤 바뀐 영상만.
    반환 {cursor, now, items[{id(받기 번호), status, camera, shot_at, items}]}"""
    cur = conn.execute("SELECT COALESCE(MAX(id), 0) m FROM change_log").fetchone()["m"]
    stamp = now()
    rows = conn.execute("SELECT id, video_id FROM upload_files WHERE upload_id=? AND video_id IS NOT NULL",
                        (upload_id,)).fetchall()
    if after:
        vids = {r["video_id"] for r in conn.execute(
            "SELECT DISTINCT video_id FROM change_log WHERE video_id IS NOT NULL AND (id>? OR undone_at>=?)",
            (int(after), since or "9999")).fetchall()}
        rows = [r for r in rows if r["video_id"] in vids]
    return {"cursor": cur, "now": stamp, "items": [_item(conn, r["id"], r["video_id"]) for r in rows]}


# ================================================================ 이 PC 원본 옮기기
def _free(dest: Path, me: Path) -> Path:
    if not dest.exists() or dest == me:
        return dest
    for i in range(2, 1000):
        d = dest.with_name(f"{dest.stem}_{i}{dest.suffix}")
        if not d.exists() or d == me:
            return d
    raise OSError("같은 이름이 너무 많습니다")


def _root(conn, u):
    """0927b #12: 원본 폴더(사용자 원본) — 모르면 None(정리하지 않음)"""
    r = u["orig_root"] if "orig_root" in u.keys() else None
    return Path(r) if r else None


def _sig(res, conf):
    if res.get("status") != "confirmed":
        return None
    dirs, name = render(res, "", conf)
    return "\\".join(dirs) + "|" + name + "|" + str(sorted((conf or {}).items()))


def apply(conn, u, f, res, conf) -> str | None:
    """한 편 — 확정이면 정리 자리로, 확정이 아니면(취소) 처음 자리로. 반환 = 한 일(로그) 또는 None"""
    cur = Path(f["orig_cur"]) if f["orig_cur"] else None          # 0927b #12: 사용자 원본(앱 저장소 사본 아님)
    fr = f["org_root"] if "org_root" in f.keys() else None        # 0928: 폴더마다 고른 원본 폴더
    root = Path(fr) if fr else _root(conn, u)
    if not cur or root is None or not cur.is_file():
        return None
    home = Path(f["org_home"]) if f["org_home"] else cur
    sig = _sig(res, conf)
    if sig == (f["org_sig"] or None):
        return None
    if sig is None:
        if not f["org_home"] or cur == home:
            conn.execute("UPDATE upload_files SET org_sig=NULL WHERE id=?", (f["id"],))
            return None
        dest = _free(home, cur)
    else:
        dirs, name = render(res, f["filename"], conf)
        dest = _free(root.joinpath(*dirs) / (name + cur.suffix), cur)
    if dest != cur:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(cur), str(dest))
        conn.execute("UPDATE videos SET src_path=? WHERE src_path=?", (str(dest), str(cur)))   # 참조 방식 · 한 PC 모드 재생 경로
        conn.execute("UPDATE upload_files SET dest_path=? WHERE id=? AND dest_path=?", (str(dest), f["id"], str(cur)))
    conn.execute("UPDATE upload_files SET orig_cur=?, org_home=?, org_sig=?, org_at=? WHERE id=?",
                 (str(dest), None if sig is None else str(home), sig, now(), f["id"]))
    return f"{cur.name} → {dest.parent.name}\\{dest.name}"


def conf_for(conn, uid_user, client=None) -> dict:
    """정리 형식 = 올린 사람 계정 설정(한 PC 모드는 이 DB, 올리기 도구는 서버 계정 설정)"""
    if client is not None:
        try:
            return {**DEFAULT, **((client.get("/api/me/prefs") or {}).get("organize") or {})}
        except Exception:
            return None
    from .prefs import get_all
    return {**DEFAULT, **(get_all(conn, uid_user).get("organize") or {})}


_run_lock = threading.Lock()


def run_once(conn):
    """정리를 켠 업로드마다 — 바뀐 결과만 받아 원본을 옮긴다. 반환 = 옮긴 편 수"""
    with _run_lock:
        return _run(conn)


def _run(conn):
    from .config import cfg
    n = 0
    ups = conn.execute("SELECT * FROM uploads WHERE organize=1 AND status NOT IN ('pending_check','canceled')"
                       + (" AND server_upload_id IS NOT NULL" if cfg.is_agent else "")).fetchall()
    for u in ups:
        try:
            client = None
            if cfg.is_agent:
                from .agent import link
                tok = link.server_token(conn, u["created_by"])
                if not tok:
                    continue
                client = link.client(tok)
            conf = conf_for(conn, u["created_by"], client)
            if conf is None:
                continue
            sig_conf = str(sorted(conf.items()))
            full = u["org_conf"] != sig_conf              # 형식을 바꾸면 처음부터 다시(모두 새 이름)
            after, since = (0, None) if full else (u["org_cursor"] or 0, u["org_since"])
            if client is not None:
                from urllib.parse import urlencode
                q = {"upload_id": u["server_upload_id"], "after": after}
                if since:
                    q["since"] = since
                r = client.get("/api/organize/results?" + urlencode(q), retry=False)
                key = "server_file_id"
            else:
                r = results(conn, u["id"], after, since)
                key = "id"
            by = {x["id"]: x for x in r.get("items") or []}
            if by:
                ph = ",".join("?" * len(by))
                for f in conn.execute(f"SELECT * FROM upload_files WHERE upload_id=? AND {key} IN ({ph})",
                                      (u["id"], *by)).fetchall():
                    try:
                        msg = apply(conn, u, f, by[f[key]], conf)
                        if msg:
                            n += 1
                            print(f"[organize] 업로드 {u['id']} · {msg}", flush=True)
                    except Exception as e:
                        print(f"[organize] 업로드 {u['id']} · {f['filename']} 정리 실패: {e}", flush=True)
                    conn.commit()
            conn.execute("UPDATE uploads SET org_cursor=?, org_since=?, org_conf=? WHERE id=?",
                         (r.get("cursor") or 0, r.get("now"), sig_conf, u["id"]))
            conn.commit()
        except Exception as e:
            print(f"[organize] 업로드 {u['id']} 결과 받기 실패: {type(e).__name__}: {e}", flush=True)
    return n


_started = False


def start():
    """한 PC 모드 · 올리기 도구 — 뒤에서 POLL_SEC 마다"""
    global _started
    if _started:
        return
    _started = True

    def loop():
        from .db import connect
        conn = connect()
        while True:
            try:
                run_once(conn)
            except Exception:
                traceback.print_exc()
            time.sleep(POLL_SEC)
    threading.Thread(target=loop, daemon=True, name="organize").start()
