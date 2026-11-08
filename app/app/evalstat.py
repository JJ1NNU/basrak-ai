"""임시 — AI 성능 · 처리 시간 평가(0928 사용자 22:22 「제가 검수를 하면 알아서 AI 성능을 기록 · 지금만 임시로 · 배포 때는 안 넣음」).

배포 전에 뺄 것(이 기능의 전부): 이 파일 · app/api.py 끝의 「임시 — AI 성능 평가」 두 줄 ·
app/api_review.py save_last_review 안의 evalstat.log_view 한 줄 · gpu_server/server.py /v1/admin/eval ·
관리자 도구 서버_AI평가.bat · server_eval.ps1 · 시험 tnew/t0928t_eval.py. 표 eval_views 는 남아도 아무도 읽지 않는다.

모든 통계는 영상 단위 · 최종 결과(되돌리기 반영, 지금 DB 상태) 기준.
- AI 결과 = 검수 화면이 처음 보여 주는 「최종 결과」 줄과 같은 규칙(review.js initItems):
  AI 대표 종이 빈영상이면 빈영상, 아니면 개체수 표(count_json)의 동물 종들(없으면 대표 종 하나).
- 사람 결과 = 확정한 조사기록(취소 안 된 줄)의 종들.
- 정답 = 두 종 집합이 같음(개체수만 고친 것 · 상위 분류군에 세부 종만 고른 것도 정답). 오답 = 종이 하나라도 다름.
- 사람이 검수한 영상 = 조사기록에 manual(개별 검수) 줄이 있거나 사후 확인한 영상. 일괄 처리(사람이 안 본 것)는 빼고 따로 셈.
- 평두메 = 올린 폴더 경로 · 카메라 이름에 「평두메1~6」(평두메01 · 평1 포함)이 있는 영상, 나머지 = 그 외 조사지역.
- 검수 시간 = 계정마다 검수 화면에서 영상을 연 때(eval_views — 이 기능이 기록) · 검수 동작(change_log)을 시간순으로 이어
  사이 간격을 그 영상에 붙임. 간격이 IDLE_SEC 를 넘으면 쉰 것으로 보고 세지 않음.
"""
import csv
import io
import json
import re
from collections import Counter, defaultdict
from datetime import datetime

from .db import now
from .species import (KOR, INTERNAL_ONLY, EMPTY_SP, canon, canon_counts, video_name, is_empty, kor, merge, display)

IDLE_SEC = 600            # 이보다 긴 간격 = 쉼(검수 시간에 넣지 않음)
NIGHT_SAT = 15.0          # 0928 23:21: 낮 / 밤 = 판독 때 잰 대표 프레임 채도(videos.sat_mean) < 15 이면 밤(야간 자동 보정과 같은 기준, 메타데이터 안 씀)
_NOT_ANIMAL = {EMPTY_SP, KOR["background"], KOR["heron_reflection"], ""}
_PD = re.compile(r"평두메\s*0*([1-6])(?!\d)")
_PS = re.compile(r"(?<![0-9A-Za-z가-힣])평\s*0*([1-6])(?!\d)")

_ready = False


def _ensure(conn):
    global _ready
    if _ready:
        return
    conn.execute("CREATE TABLE IF NOT EXISTS eval_views (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                 " user_id INTEGER, video_id INTEGER, at TEXT NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_eval_views ON eval_views(user_id, at)")
    conn.execute("CREATE TABLE IF NOT EXISTS eval_meta (k TEXT PRIMARY KEY, v TEXT)")
    _ready = True


def _since(conn):
    """검수 기록을 처음으로 되돌린 때(reset) — 검수 시간은 이 뒤 기록만 센다"""
    r = conn.execute("SELECT v FROM eval_meta WHERE k='reset_at'").fetchone()
    return r["v"] if r else ""


def log_view(conn, user_id, video_id):
    """검수 화면에서 영상을 열었다(POST /api/me/last-review — 연 뒤 0.8초 머물면 화면이 부른다). 실패해도 조용히"""
    if not video_id:
        return
    try:
        _ensure(conn)
        conn.execute("INSERT INTO eval_views(user_id, video_id, at) VALUES(?,?,?)", (user_id, int(video_id), now()))
        conn.commit()
    except Exception:
        pass


# ---------------------------------------------------------------- 도움
def _t(s):
    try:
        return datetime.fromisoformat(str(s)) if s else None
    except ValueError:
        return None


def _sec(a, b):
    ta, tb = _t(a), _t(b)
    return (tb - ta).total_seconds() if ta and tb and tb >= ta else None


def _pct(a, b):
    return f"{a / b * 100:.1f}%" if b else "—"


def _dur(s):
    if s is None:
        return "—"
    s = int(round(s))
    if s < 60:
        return f"{s}초"
    if s < 3600:
        return f"{s // 60}분 {s % 60:02d}초"
    return f"{s // 3600}시간 {s % 3600 // 60:02d}분"


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def domain_of(*texts):
    """평두메 1~6 이면 ("평두메", "평두메N"), 아니면 ("그 외", None)"""
    for t in texts:
        if not t:
            continue
        t = str(t).replace("\\", "/")
        m = _PD.search(t) or _PS.search(t)
        if m:
            return "평두메", f"평두메{m.group(1)}"
    return "그 외", None


def ai_items(v):
    """AI 결과 {종: 개체수} — 검수 화면이 처음 채우는 최종 결과와 같은 규칙. 빈영상이면 {}"""
    sp = video_name(v["dominant"])
    if is_empty(sp):
        return {}
    try:
        counts = canon_counts(json.loads(v["count_json"] or "{}"))
    except Exception:
        counts = {}
    cs = {k: n for k, n in counts.items() if k not in _NOT_ANIMAL and (n or 0) > 0}
    return cs or {canon(sp): 1}


def ai_known(conn):
    """AI 가 아는 종(내놓을 수 있는 종) 이름 — 기본 클래스 + DB 에 AI 가 낸 적 있는 종(새 버전에서 는 클래스)"""
    names = {kor(c) for c in KOR if c not in INTERNAL_ONLY}
    for r in conn.execute("SELECT DISTINCT cls FROM detections WHERE added_by IS NULL AND cls IS NOT NULL"):
        if r["cls"] not in INTERNAL_ONLY:
            names.add(display(merge(r["cls"]), None))
    for r in conn.execute("SELECT DISTINCT dominant FROM videos WHERE dominant IS NOT NULL"):
        names.add(video_name(r["dominant"]))
    return {canon(n) for n in names} - _NOT_ANIMAL


# ---------------------------------------------------------------- 영상별 판정
def _category(A, F):
    if A == F:
        return "correct"
    if not A:
        return "missed"             # AI 빈영상 → 동물 있음
    if not F:
        return "false_pos"          # AI 동물 → 빈영상
    if not (A & F):
        return "wrong_species"
    if F - A and not (A - F):
        return "partial_missed"     # AI 가 일부 종을 놓침(사람이 종을 더함)
    if A - F and not (F - A):
        return "partial_extra"      # AI 가 없는 종을 더 냄(사람이 뺌)
    return "partial_mixed"


CAT_LABEL = {
    "correct": "정답",
    "missed": "AI 빈영상 → 동물 있음(놓침)",
    "false_pos": "AI 동물 → 빈영상(오탐)",
    "wrong_species": "종을 바꿈",
    "partial_missed": "종 일부를 놓침(사람이 종을 더함)",
    "partial_extra": "AI가 없는 종을 더 냄(사람이 뺌)",
    "partial_mixed": "종 일부를 바꿈(더하고 뺌)",
}
WRONG = ("missed", "false_pos", "wrong_species", "partial_missed", "partial_extra", "partial_mixed")


def collect(conn):
    """영상마다 한 줄(dict) — 판정 · 박스 · 폴더 · 검수 시간"""
    _ensure(conn)
    known = ai_known(conn)
    cams = {r["id"]: r["folder_name"] for r in conn.execute("SELECT id, folder_name FROM site_master")}
    ups = {r["id"]: r for r in conn.execute("SELECT * FROM uploads")}
    fold = {}
    for r in conn.execute("SELECT f.video_id, f.rel_path, d.folder_name FROM upload_files f"
                          " LEFT JOIN upload_folders d ON d.id=f.folder_id WHERE f.video_id IS NOT NULL"):
        fold[r["video_id"]] = (r["folder_name"], r["rel_path"])
    obs = defaultdict(list)
    for r in conn.execute("SELECT video_id, species, count, source, verified_at, sub_name, free_name FROM observations"
                          " WHERE retracted_at IS NULL AND video_id IS NOT NULL"):
        obs[r["video_id"]].append(r)
    auto = set()                                # 0928 23:06: 일괄 처리(자동 확정)로 확정된 적 있는 영상(되돌린 묶음 · 초기화 전 제외)
    for r in conn.execute("SELECT video_id, after FROM change_log WHERE entity='video' AND field='review'"
                          " AND batch_id IS NOT NULL AND undone_at IS NULL AND at>=?", (_since(conn),)):
        try:
            if ((json.loads(r["after"] or "{}").get("video") or {}).get("status")) == "confirmed":
                auto.add(r["video_id"])
        except Exception:
            pass
    box = defaultdict(lambda: {"ai": 0, "deleted": 0, "added": 0, "relabel": 0, "added_sp": set()})
    for r in conn.execute("SELECT video_id, cls, final_cls, added_by, deleted_at FROM detections"):
        b = box[r["video_id"]]
        if r["added_by"] is not None:
            if not r["deleted_at"]:
                b["added"] += 1
                if r["final_cls"]:
                    b["added_sp"].add(canon(r["final_cls"]))
            continue
        if r["cls"] in ("background", "heron_reflection"):
            continue
        b["ai"] += 1
        if r["deleted_at"]:
            b["deleted"] += 1
        elif r["final_cls"] and canon(r["final_cls"]) != display(merge(r["cls"]), None):
            b["relabel"] += 1
    rows = []
    for v in conn.execute("SELECT id, filename, upload_id, camera_id, site_folder, src_path, dominant, confidence,"
                          " count_json, COALESCE(status,'pending') status, reviewed_by, reviewed_at, media_kind, sat_mean"
                          " FROM videos ORDER BY id"):
        fn, rel = fold.get(v["id"], (None, None))
        u = ups.get(v["upload_id"])
        cam = cams.get(v["camera_id"])
        dom, pd = domain_of(fn, rel, cam, u["src_label"] if u is not None and "src_label" in u.keys() else None)
        A_c = ai_items(v)
        os_ = obs.get(v["id"]) or []
        F_c = Counter()
        subs = 0
        for o in os_:
            sp = canon(o["species"])
            if sp in _NOT_ANIMAL:
                continue
            F_c[sp] += o["count"] or 0
            if o["sub_name"]:
                subs += 1
        srcs = {o["source"] for o in os_}
        human = v["status"] == "confirmed" and bool(os_) and (
            "manual" in srcs or any(o["verified_at"] for o in os_))
        if v["status"] == "confirmed" and not human:
            kind = "batch" if "batch" in srcs else "other"
        else:
            kind = "human" if human else v["status"]         # pending · hold
        A, F = set(A_c), set(F_c)
        top = canon(video_name(v["dominant"]))           # 0929: 일괄 처리는 대표 종 + 개체수 표 종을 확정 — 그것과 같아도 AI 그대로
        if A and top not in A and F == A | {top}:
            A_c = {**A_c, top: 1}
            A = set(A_c)
        b = box.get(v["id"]) or {"ai": 0, "deleted": 0, "added": 0, "relabel": 0, "added_sp": set()}
        new_sp = sorted(F - known)
        row = {"id": v["id"], "filename": v["filename"], "upload_id": v["upload_id"],
               "folder": fn or v["site_folder"] or "", "camera": cam or "", "domain": dom, "site": pd or (cam or fn or ""),
               "kind": kind, "status": v["status"], "media": v["media_kind"] or "video",
               "ai": A_c, "ai_top": video_name(v["dominant"]), "conf": v["confidence"],
               "final": dict(F_c), "reviewed_at": v["reviewed_at"], "reviewed_by": v["reviewed_by"],
               "n_ai_box": b["ai"], "n_del": b["deleted"], "n_add": b["added"], "n_relabel": b["relabel"],
               "added_sp": sorted(b["added_sp"]), "new_sp": new_sp, "subs": subs, "review_sec": None,
               "auto": v["id"] in auto, "edited": v["id"] in auto and "manual" in srcs,
               "verified": any(o["verified_at"] and o["source"] == "batch" for o in os_),
               "mk": "사진" if v["media_kind"] == "photo" else "영상",
               "sat": v["sat_mean"], "dn": "모름" if v["sat_mean"] is None else ("밤" if v["sat_mean"] < NIGHT_SAT else "낮")}
        if kind == "human":
            cat = _category(A, F)
            row["cat"] = cat
            row["top1_ok"] = (not A and not F) or (canon(row["ai_top"]) in F)
            row["count_changed"] = cat == "correct" and any((F_c[s] or 0) != (A_c.get(s) or 0) for s in F)
            row["added_new_sp"] = bool(set(row["added_sp"]) - A)
        rows.append(row)
    return rows


# ---------------------------------------------------------------- 검수 시간
def review_times(conn, rows):
    """계정마다 시간순 이벤트(영상 열기 · 검수 동작) → 영상별 검수 초(rows 의 review_sec) · 세션 목록"""
    _ensure(conn)
    ev = defaultdict(list)          # actor → [(at, order, video_id, kind)]
    since = _since(conn)
    for r in conn.execute("SELECT user_id, video_id, at FROM eval_views WHERE at>=?", (since,)):
        ev[r["user_id"]].append((r["at"], 1, r["video_id"], "view"))
    for r in conn.execute("SELECT actor, video_id, at, entity, field, batch_id, after FROM change_log"
                          " WHERE actor IS NOT NULL AND video_id IS NOT NULL AND at>=?", (since,)):
        k = "batch" if r["batch_id"] else "act"
        if not r["batch_id"] and r["entity"] == "video" and r["field"] == "review":
            try:
                st = ((json.loads(r["after"] or "{}").get("video") or {}).get("status"))
            except Exception:
                st = None
            if st == "confirmed":
                k = "confirm"
        ev[r["actor"]].append((r["at"], 0, r["video_id"], k))
    per_video = defaultdict(float)
    touched = set()
    human = {r["id"] for r in rows if r["kind"] == "human"}
    users = {r["id"]: r["username"] for r in conn.execute("SELECT id, username FROM users")}
    out = []
    for actor, es in ev.items():
        es.sort(key=lambda e: (e[0], e[1]))
        sessions, cur = [], None
        prev = None
        for e in es:
            t = _t(e[0])
            if t is None:
                continue
            if e[3] != "batch":
                touched.add(e[2])
            if prev is not None:
                gap = (t - prev[0]).total_seconds()
                if gap > IDLE_SEC:
                    cur = None
                elif e[3] != "batch" and prev[2] != "batch":
                    vid = prev[1] if e[3] == "view" else e[2]
                    per_video[vid] += gap
                    cur["active"] += gap
            if cur is None:
                cur = {"start": e[0], "end": e[0], "active": 0.0, "confirms": set(), "views": 0, "batch": set()}
                sessions.append(cur)
            cur["end"] = e[0]
            if e[3] == "confirm":
                cur["confirms"].add(e[2])
            elif e[3] == "view":
                cur["views"] += 1
            elif e[3] == "batch":
                cur["batch"].add(e[2])
            prev = (t, e[2], e[3])
        for s in sessions:                  # 확정했다가 되돌린 영상(지금 사람이 검수한 영상이 아님)은 빼고 셈
            s["confirms"] &= human
        n_conf = len({v for s in sessions for v in s["confirms"]})
        if not n_conf and not any(s["views"] for s in sessions):
            continue
        out.append({"user": users.get(actor, str(actor)), "sessions": sessions,
                    "active": sum(s["active"] for s in sessions), "n_confirm": n_conf,
                    "n_views": sum(s["views"] for s in sessions)})
    for r in rows:
        if r["kind"] == "human":
            r["review_sec"] = round(per_video[r["id"]], 1) if r["id"] in per_video else None
    return out


# ---------------------------------------------------------------- 처리 시간(업로드)
def upload_times(conn, rows):
    from .timing import upload_stats
    by_up = defaultdict(list)
    for r in rows:
        by_up[r["upload_id"]].append(r)
    out = []
    for uid in sorted(k for k in by_up if k):
        s = upload_stats(conn, uid)
        if not s:
            continue
        rs = by_up[uid]
        b = conn.execute("SELECT COALESCE(SUM(size),0) b, COUNT(*) n FROM upload_files WHERE upload_id=?"
                         " AND COALESCE(status,'') NOT IN ('canceled','dup')", (uid,)).fetchone()
        hum = [r for r in rs if r["kind"] == "human"]
        rv = [r["reviewed_at"] for r in hum if r["reviewed_at"]]
        s.update(bytes=b["b"], n_files=b["n"], n_rows=len(rs),
                 n_pd=sum(1 for r in rs if r["domain"] == "평두메"),
                 n_human=len(hum), n_batch=sum(1 for r in rs if r["kind"] == "batch"),
                 n_pending=sum(1 for r in rs if r["kind"] in ("pending", "hold")),
                 review_sec=sum(r["review_sec"] or 0 for r in hum),
                 review_first=min(rv) if rv else None, review_last=max(rv) if rv else None)
        out.append(s)
    return out


# ---------------------------------------------------------------- 보고서
def _block(rows, mode="all"):
    """정확도 줄들. mode: auto = 일괄 처리(자동 확정)한 영상 · manual = 그 밖(개별 검수) · all = 둘 다(사람이 본 영상 전체)"""
    L = []
    allv = rows
    hum = [r for r in allv if r["kind"] == "human"]
    n = len(hum)
    cnt = Counter(r["kind"] for r in allv)
    if mode == "auto":
        L.append(f"  자동 확정 {len(allv)}편 · 다시 봄 {n}편(그대로 확인 {sum(1 for r in hum if not r['edited'])} · 고침 {sum(1 for r in hum if r['edited'])})"
                 f" · 아직 안 봄 {cnt.get('batch', 0)} · 보류로 보냄 {cnt.get('hold', 0)} · 확정 취소 {cnt.get('pending', 0)}")
    elif mode == "manual":
        L.append(f"  영상 {len(allv)}편 · 사람이 검수 {n}편 · 미검수 {cnt.get('pending', 0)} · 보류 {cnt.get('hold', 0)}"
                 + (f" · 기타 확정 {cnt['other']}" if cnt.get("other") else ""))
    else:
        L.append(f"  전체 {len(allv)}편 · 사람이 본 영상 {n}편(자동 처리 뒤 다시 봄 {sum(1 for r in hum if r['auto'])} · 개별 검수 {sum(1 for r in hum if not r['auto'])})"
                 f" · 미검수 {cnt.get('pending', 0)} · 보류 {cnt.get('hold', 0)} · 자동 확정 뒤 아직 안 봄 {cnt.get('batch', 0)}")
    if not n:
        return L
    cats = Counter(r["cat"] for r in hum)
    ok = cats["correct"]
    ok_empty = sum(1 for r in hum if r["cat"] == "correct" and not r["ai"])
    ok_cnt = sum(1 for r in hum if r["count_changed"])
    ok_sub = sum(1 for r in hum if r["cat"] == "correct" and r["subs"])
    L.append(f"  ● 정답 {ok}편 ({_pct(ok, n)})  — 빈영상을 빈영상으로 {ok_empty} · 동물 종 그대로 {ok - ok_empty}"
             f" (그중 개체수만 고침 {ok_cnt} · 세부 종 고름 {ok_sub})")
    wr = n - ok
    L.append(f"  ● 오답 {wr}편 ({_pct(wr, n)})")
    for c in WRONG:
        if cats[c]:
            L.append(f"      {CAT_LABEL[c]} {cats[c]}편 ({_pct(cats[c], n)})")
    ani = [r for r in hum if r["ai"] or r["final"]]
    ok_ani = sum(1 for r in ani if r["cat"] == "correct")
    L.append(f"  ● 동물이 있다고 본 영상만(AI 또는 사람) {len(ani)}편 → 정답 {ok_ani} ({_pct(ok_ani, len(ani))})")
    emp_f = [r for r in hum if not r["final"]]
    emp_ok = sum(1 for r in emp_f if not r["ai"])
    ani_f = [r for r in hum if r["final"]]
    ani_det = sum(1 for r in ani_f if r["ai"])
    L.append(f"  ● 빈영상 가려내기: 사람이 빈영상으로 확정한 {len(emp_f)}편 중 AI도 빈영상 {emp_ok} ({_pct(emp_ok, len(emp_f))})"
             f" · 동물이 있는 {len(ani_f)}편 중 AI가 동물을 냄 {ani_det} ({_pct(ani_det, len(ani_f))})")
    t1 = sum(1 for r in hum if r["top1_ok"])
    L.append(f"  ● AI 대표 종(1순위)이 사람 결과에 있음 {t1}편 ({_pct(t1, n)})")
    if mode == "auto":
        for lab, f in (("AI 빈영상", lambda r: not r["ai"]), ("AI 동물 · 확신 90% 이상", lambda r: r["ai"] and (r["conf"] or 0) >= 0.9),
                       ("AI 동물 · 확신 80~90%", lambda r: r["ai"] and 0.8 <= (r["conf"] or 0) < 0.9),
                       ("AI 동물 · 확신 80% 미만", lambda r: r["ai"] and (r["conf"] or 0) < 0.8)):
            xs = [r for r in hum if f(r)]
            if xs:
                o = sum(1 for r in xs if r["cat"] == "correct")
                L.append(f"      {lab} {len(xs)}편 → 정답 {o} ({_pct(o, len(xs))})")
    for head, key, vals in ((f"낮 / 밤(판독 때 잰 채도 {NIGHT_SAT:g} 미만 = 밤)", "dn", ("낮", "밤", "모름")),
                            ("사진 / 영상", "mk", ("영상", "사진"))):
        dl_ = []
        for dn in vals:
            xs = [r for r in hum if r[key] == dn]
            if not xs:
                continue
            c = Counter(r["cat"] for r in xs)
            an = [r for r in xs if r["ai"] or r["final"]]
            oa = sum(1 for r in an if r["cat"] == "correct")
            wr_ = " · ".join(f"{CAT_LABEL[k].split('(')[0]} {c[k]}" for k in WRONG if c[k])
            dl_.append(f"      {dn} {len(xs)}편 → 정답 {c['correct']} ({_pct(c['correct'], len(xs))})"
                       f" · 동물 영상만 {oa}/{len(an)} ({_pct(oa, len(an))})" + (f" · 오답: {wr_}" if wr_ else ""))
        if dl_:
            L.append(f"  ● {head}")
            L += dl_
    newv = [r for r in hum if r["new_sp"]]
    if newv:
        nc = Counter(s for r in newv for s in r["new_sp"])
        rest = [r for r in hum if not r["new_sp"]]
        ok_r = sum(1 for r in rest if r["cat"] == "correct")
        L.append(f"  ● AI가 모르는 종이 나온 영상 {len(newv)}편 — " + " · ".join(f"{k} {v}편" for k, v in nc.most_common()))
        L.append(f"      이 영상을 빼면 {len(rest)}편 중 정답 {ok_r} ({_pct(ok_r, len(rest))})")
    else:
        L.append("  ● AI가 모르는 종이 나온 영상 0편")
    ad = [r for r in hum if r["n_add"]]
    ad_new = [r for r in ad if r["added_new_sp"]]
    dl = [r for r in hum if r["n_del"]]
    rl = [r for r in hum if r["n_relabel"]]
    L.append(f"  ● 박스: 사람이 박스를 그린 영상 {len(ad)}편(박스 {sum(r['n_add'] for r in ad)}개 · 그중 AI 결과에 없던 종을 그린 영상 {len(ad_new)}편)"
             f" · AI 박스를 지운 영상 {len(dl)}편(박스 {sum(r['n_del'] for r in dl)}개)"
             f" · AI 박스 종을 고친 영상 {len(rl)}편(박스 {sum(r['n_relabel'] for r in rl)}개)")
    miss = [r for r in hum if r["cat"] == "missed"]
    if miss:
        L.append(f"      AI 빈영상 → 동물 있음 {len(miss)}편 중 사람이 박스를 그린 영상 {sum(1 for r in miss if r['n_add'])}편")
    # 종별(영상 기준)
    sp = defaultdict(lambda: [0, 0, 0])      # 맞음(둘 다) · AI만 · 사람만
    for r in hum:
        A, F = set(r["ai"]), set(r["final"])
        for s in A & F: sp[s][0] += 1
        for s in A - F: sp[s][1] += 1
        for s in F - A: sp[s][2] += 1
    if sp and mode == "all":
        L.append("  ● 종별(영상 기준)  종 | 둘 다 | AI만(오탐) | 사람만(놓침) | 정밀도 | 재현율")
        for s, (tp, fp, fn) in sorted(sp.items(), key=lambda x: -(x[1][0] + x[1][1] + x[1][2])):
            L.append(f"      {s} | {tp} | {fp} | {fn} | {_pct(tp, tp + fp)} | {_pct(tp, tp + fn)}")
    pairs = Counter()
    for r in hum:
        if r["cat"] != "correct":
            a = " + ".join(sorted(r["ai"])) or EMPTY_SP
            f = " + ".join(sorted(r["final"])) or EMPTY_SP
            pairs[(a, f)] += 1
    if pairs:
        L.append("  ● 자주 틀린 짝(AI → 사람)")
        for (a, f), c in pairs.most_common(25 if mode == "all" else 10):
            L.append(f"      {a} → {f}  {c}편")
    return L


def report(conn) -> dict:
    rows = collect(conn)
    users = review_times(conn, rows)
    ups = upload_times(conn, rows)
    L = [f"=== AI 성능 평가(임시) {now().replace('T', ' ')}",
         "기준: 영상 한 편 = 한 건 · 지금의 최종 결과(되돌리기 반영) · 사람이 검수(확정)한 영상만",
         "정답 = AI가 낸 종을 그대로 확정(개체수만 고친 것 · 세부 종만 고른 것 포함) · 오답 = 종을 바꾸거나 더하거나 뺌",
         "자동 처리 = 일괄 처리로 확정한 영상(훑어보기에서 [확인] = 정답 · 종을 고침 = 오답 · 아직 안 본 영상은 뺌) · 개별 검수 = 그 밖", ""]
    def parts(rs):
        out = []
        au = [r for r in rs if r["auto"]]
        if au:
            out.append("  ─ 자동 처리(일괄 확정한 영상 — 다시 봐서 고치지 않았으면 정답)")
            out += _block(au, "auto")
            out.append("  ─ 개별 검수(자동 처리하지 않은 영상)")
            out += _block([r for r in rs if not r["auto"]], "manual")
            out.append("  ─ 합계(사람이 본 영상 전체)")
        out += _block(rs, "all")
        return out
    for dom, title in (("평두메", "평두메1~6"), ("그 외", "그 외 조사지역")):
        rs = [r for r in rows if r["domain"] == dom]
        L.append(f"[{title}]")
        L += parts(rs)
        if rs:
            sites = Counter(r["site"] or "(폴더 모름)" for r in rs)
            L.append("  ● 폴더 · 카메라별 편수(검수/전체): " + " · ".join(
                f"{k} {sum(1 for r in rs if (r['site'] or '(폴더 모름)') == k and r['kind'] == 'human')}/{v}"
                for k, v in sites.most_common(30)))
        L.append("")
    hum = [r for r in rows if r["kind"] == "human"]
    L.append("[전체]")
    L += parts(rows)
    for dn in ("낮", "밤"):
        rs = [r for r in rows if r["dn"] == dn]
        if rs:
            L.append("")
            L.append(f"[전체 · {dn}]  (판독 때 잰 채도 {NIGHT_SAT:g} 미만 = 밤)")
            L += parts(rs)
    nd = sum(1 for r in rows if r["dn"] == "모름")
    if nd:
        L.append(f"  (채도 기록이 없어 낮 / 밤을 모르는 영상 {nd}편)")
    for mk in ("영상", "사진"):                      # 0928 23:59: 사진 / 영상 따로
        rs = [r for r in rows if r["mk"] == mk]
        if rs:
            L.append("")
            L.append(f"[전체 · {mk}]")
            L += parts(rs)
    L.append("")
    # 처리 시간
    L.append("=== 업로드 · AI 판독 시간(서버 기록)")
    tv = tt = 0
    for s in ups:
        L.append(f"  업로드 {s['id']} {s.get('label') or ''} · {s.get('pc') or ''} · 영상 {s['n_rows']}편(평두메 {s['n_pd']})"
                 f" · {s['bytes'] / 2**30:.1f}GB · 시작 {str(s['started_at'] or '')[:16]} · 다 받음 {str(s['uploaded_at'] or '')[:16]}"
                 f" · 판독 끝 {str(s['finished_at'] or '')[:16]}")
        L.append(f"      받기 {_dur(s['receive_sec'])} · 판독(한 편씩 합) {_dur(s['infer_sec'])} · 판독 처음~끝 {_dur(s['infer_span_sec'])}"
                 f" · 올리기 시작~판독 끝 {_dur(s['total_sec'])} · 편당 판독 {s['sec_per_video'] or '—'}초"
                 f" · 검수 {s['n_human']}편/{s['n_rows']}편(일괄 {s['n_batch']}) · 검수 시간 {_dur(s['review_sec'])}"
                 + (f" · 검수 {str(s['review_first'])[:16]} ~ {str(s['review_last'])[:16]}" if s["review_first"] else ""))
        if s["total_sec"] is not None and s["n_rows"]:
            tv += s["n_rows"]; tt += s["total_sec"]
    # 검수 시간
    L.append("")
    L.append(f"=== 검수 시간(계정별 · {IDLE_SEC // 60}분 넘게 아무 동작이 없으면 쉰 것으로 보고 뺌)")
    for u in users:
        L.append(f"  {u['user']}: 실제 검수 {_dur(u['active'])} · 확정 {u['n_confirm']}편 · 영상 열기 {u['n_views']}번 · 세션 {len(u['sessions'])}개"
                 + (f" · 확정 한 편당 {_dur(u['active'] / u['n_confirm'])} · 시간당 {u['n_confirm'] / (u['active'] / 3600):.0f}편"
                    if u["n_confirm"] and u["active"] else ""))
        for s in u["sessions"][-15:]:
            L.append(f"      {str(s['start'])[:16]} ~ {str(s['end'])[11:16]}  검수 {_dur(s['active'])} · 확정 {len(s['confirms'])}편"
                     + (f" · 일괄 처리 {len(s['batch'])}건" if s["batch"] else ""))
    timed = [r for r in hum if r["review_sec"]]
    if timed:
        L.append(f"  영상별(시간을 잰 {len(timed)}편 / 검수 {len(hum)}편): 중앙값 {_dur(_median(r['review_sec'] for r in timed))}"
                 f" · 평균 {_dur(sum(r['review_sec'] for r in timed) / len(timed))}")
        for lab, f in (("정답 영상", lambda r: r["cat"] == "correct"), ("오답 영상", lambda r: r["cat"] != "correct"),
                       ("AI 빈영상", lambda r: not r["ai"]), ("AI 동물", lambda r: bool(r["ai"])),
                       ("평두메", lambda r: r["domain"] == "평두메"), ("그 외 조사지역", lambda r: r["domain"] != "평두메"),
                       ("박스를 그린 영상", lambda r: r["n_add"] > 0),
                       ("자동 처리 뒤 다시 봄", lambda r: r["auto"]), ("개별 검수", lambda r: not r["auto"]),
                       ("낮", lambda r: r["dn"] == "낮"), ("밤", lambda r: r["dn"] == "밤"),
                       ("영상", lambda r: r["mk"] == "영상"), ("사진", lambda r: r["mk"] == "사진")):
            xs = [r["review_sec"] for r in timed if f(r)]
            if xs:
                L.append(f"      {lab} {len(xs)}편: 중앙값 {_dur(_median(xs))} · 평균 {_dur(sum(xs) / len(xs))}")
    # 1000편 기준
    L.append("")
    L.append("=== 1000편 기준 어림")
    if tv:
        L.append(f"  올리기 시작 ~ AI 판독 끝: {_dur(tt / tv * 1000)} (업로드 {len([s for s in ups if s['total_sec'] is not None])}개 · {tv}편 평균 — 올리는 PC · 네트워크 · 영상 길이에 따라 다름)")
    act = sum(u["active"] for u in users); nc = sum(u["n_confirm"] for u in users)
    if act and nc:
        L.append(f"  검수: {_dur(act / nc * 1000)} (확정 {nc}편 · 실제 검수 {_dur(act)} 기준 · 일괄 처리 빼고)")
    for lab, f in (("자동 처리 뒤 다시 보기", lambda r: r["auto"]), ("개별 검수", lambda r: not r["auto"])):
        xs = [r["review_sec"] for r in timed if f(r)]
        if xs:
            L.append(f"  {lab}: 편당 평균 {_dur(sum(xs) / len(xs))} → 1000편 {_dur(sum(xs) / len(xs) * 1000)} ({len(xs)}편 기준)")
    return {"text": "\n".join(L), "csv": to_csv(rows)}


def to_csv(rows):
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow(["video_id", "파일", "업로드", "폴더", "카메라", "지역", "상태", "평가", "AI 결과", "AI 확신", "사람 결과",
                "판정", "대표종 맞음", "개체수만 고침", "AI 모르는 종", "AI 박스", "지운 AI 박스", "그린 박스", "그린 박스 종",
                "종 고친 AI 박스", "세부 종", "검수 초", "확정 시각", "자동 처리", "자동 뒤 고침", "사후 확인", "낮밤", "채도", "사진/영상"])
    fmt = lambda d: " + ".join(f"{k} {v}" for k, v in sorted(d.items())) or EMPTY_SP
    for r in rows:
        w.writerow([r["id"], r["filename"], r["upload_id"], r["folder"], r["camera"], r["domain"], r["status"], r["kind"],
                    fmt(r["ai"]), r["conf"], fmt(r["final"]) if r["kind"] in ("human", "batch", "other") else "",
                    CAT_LABEL.get(r.get("cat"), ""), {True: "O", False: "X"}.get(r.get("top1_ok"), ""),
                    "O" if r.get("count_changed") else "", " · ".join(r["new_sp"]), r["n_ai_box"], r["n_del"], r["n_add"],
                    " · ".join(r["added_sp"]), r["n_relabel"], r["subs"], r["review_sec"] if r["review_sec"] is not None else "",
                    r["reviewed_at"] or "", "O" if r["auto"] else "", "O" if r["edited"] else "", "O" if r["verified"] else "", r["dn"], "" if r["sat"] is None else round(r["sat"], 1), r["mk"]])
    return f.getvalue()


# ---------------------------------------------------------------- 검수 기록을 처음으로(0928 사용자 22:32)
# 「이미 검수 완료한 것도 다시 검수 — 검수 완료된 것들 기록을 검수 이전으로」. 관리자 도구 서버_검수초기화.bat → /v1/admin/eval/reset.
# 확정 · 보류 영상 → 미검수(평소 확정 취소와 같은 길: 조사기록 취소 · 보류 해제 · 학습 후보 다시 계산 · 변경 이력 —
# 원본 자동 정리를 켠 업로드는 올린 PC가 원본을 처음 자리로 되돌림), 최종 종 · 개체수 · 검수자 칸 비움,
# 사람이 고친 박스(종 고침 · 지움)는 AI 결과로, 사람이 그린 박스는 지움. 먼저 DB 사본을 뜬다.
def _reset_targets(conn):
    vids = [r["id"] for r in conn.execute("SELECT id FROM videos WHERE COALESCE(status,'pending') IN ('confirmed','hold') ORDER BY id")]
    boxv = [r["video_id"] for r in conn.execute(
        "SELECT DISTINCT video_id FROM detections WHERE added_by IS NOT NULL OR final_cls IS NOT NULL"
        " OR final_sub IS NOT NULL OR deleted_at IS NOT NULL")]
    return vids, boxv


def reset_plan(conn) -> dict:
    _ensure(conn)
    vids, boxv = _reset_targets(conn)
    st = Counter(r["s"] for r in conn.execute("SELECT COALESCE(status,'pending') s FROM videos"))
    ups = []
    for r in conn.execute("SELECT v.upload_id u, COUNT(*) n, SUM(CASE WHEN v.status='confirmed' THEN 1 ELSE 0 END) c,"
                          " SUM(CASE WHEN v.status='hold' THEN 1 ELSE 0 END) h FROM videos v"
                          " WHERE COALESCE(v.status,'pending') IN ('confirmed','hold') GROUP BY v.upload_id ORDER BY v.upload_id"):
        u = conn.execute("SELECT src_label, src_pc, created_at FROM uploads WHERE id=?", (r["u"],)).fetchone() if r["u"] else None
        ups.append({"id": r["u"], "n": r["n"], "confirmed": r["c"], "hold": r["h"],
                    "label": u["src_label"] if u else None, "pc": u["src_pc"] if u else None, "created_at": u["created_at"] if u else None})
    b = conn.execute("SELECT SUM(CASE WHEN added_by IS NOT NULL THEN 1 ELSE 0 END) a,"
                     " SUM(CASE WHEN added_by IS NULL AND (final_cls IS NOT NULL OR final_sub IS NOT NULL OR deleted_at IS NOT NULL) THEN 1 ELSE 0 END) e"
                     " FROM detections").fetchone()
    obs = conn.execute("SELECT COUNT(*) FROM observations WHERE retracted_at IS NULL").fetchone()[0]
    return {"videos": len(vids), "confirmed": st.get("confirmed", 0), "hold": st.get("hold", 0), "total": sum(st.values()),
            "observations": obs, "box_videos": len(boxv), "boxes_added": b["a"] or 0, "boxes_edited": b["e"] or 0,
            "uploads": ups, "reset_at": _since(conn) or None}


def reset_reviews(conn, db_path) -> dict:
    """검수 기록을 처음으로. 반환 = 되돌린 수 · DB 사본"""
    from .purge import _backup
    from .reviewing import apply_review
    from . import records
    _ensure(conn)
    bk = _backup(str(db_path), "검수초기화")
    vids, boxv = _reset_targets(conn)
    grp = records.new_grp()
    n = 0
    for vid in vids:
        v = conn.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
        apply_review(conn, v, None, status="pending", source="manual", grp=grp)
        n += 1
        if n % 200 == 0:
            conn.commit()
    q = ",".join("?" * len(vids)) if vids else "NULL"
    conn.execute(f"UPDATE videos SET final_species=NULL, final_count=NULL, reviewed_by=NULL, reviewed_at=NULL,"
                 f" review_note=NULL WHERE id IN ({q})", vids)
    added = conn.execute("DELETE FROM detections WHERE added_by IS NOT NULL").rowcount
    edited = conn.execute("UPDATE detections SET final_cls=NULL, final_sub=NULL, deleted_by=NULL, deleted_at=NULL"
                          " WHERE final_cls IS NOT NULL OR final_sub IS NOT NULL OR deleted_at IS NOT NULL").rowcount
    from . import train
    for vid in sorted(set(boxv) - set(vids)):
        train.on_change(conn, vid, grp)
    t = now()
    conn.execute("INSERT INTO eval_meta(k, v) VALUES('reset_at', ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (t,))
    conn.commit()
    left = conn.execute("SELECT COUNT(*) FROM videos WHERE COALESCE(status,'pending')<>'pending'").fetchone()[0]
    print(f"[eval] 검수 기록을 처음으로 — 영상 {n}편 · 그린 박스 {added}개 지움 · 고친 박스 {edited}개 되돌림 · 사본 {bk}", flush=True)
    return {"videos": n, "boxes_added": added, "boxes_edited": edited, "left": left, "backup": str(bk), "reset_at": t}


# ---------------------------------------------------------------- 화면에서(관리자 로그인) — 서버 주소/api/admin/ai-eval
from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse, Response

from .auth import require

router = APIRouter()


@router.get("/api/admin/ai-eval", response_class=PlainTextResponse)
def ai_eval_text(user=Depends(require("admin"))):
    from .db import connect
    return report(connect())["text"]


@router.get("/api/admin/ai-eval.csv")
def ai_eval_csv(user=Depends(require("admin"))):
    from .db import connect
    body = "﻿" + report(connect())["csv"]
    return Response(body.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=ai_eval_videos.csv"})
