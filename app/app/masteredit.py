"""S4: 설정(18)의 종 목록 · 조사지점 변경 뒷일 — 승인자만(2026-09-24 결정), 변경은 audit_log 에 남긴다.

- 종 이름 변경(C-4): 조사기록(observations)은 확정 순간의 스냅샷이라 그대로 두고, 검수 중인 값만
  정확히 같은 이름끼리 바꾼다 — videos.final_species · count_json 키 · best_photos.species ·
  video_thumbs.species · detections.final_cls · 학습 후보 label(대기 · 선정). 바꾸기 전에 DB 전체 사본(db.backup).
  AI 판정 이름(영문 코드 → 한국어)도 종 목록 이름을 따르게 species.set_names 로 알린다.
- 조사지점 엑셀 일괄 등록(C-9): 폴더명 · 대상지코드 · 대상지구분 · 위경도 · 비고. 먼저 미리보기(dry_run),
  적용하면 새 지점은 추가 · 있는 지점은 바뀐 칸만 고친다(이름은 「평두메 1」 → 「평두메1」 식 보정으로 맞춤).
"""
import csv
import io
import json

from . import master
from .db import backup, now, log
from .species import set_names_from


class MasterError(ValueError):
    def __init__(self, msg, status=400, detail=None):
        super().__init__(msg)
        self.status = status
        self.detail = detail


# ---------------------------------------------------------------- 종 이름 변경
def rename_plan(conn, old, new) -> dict:
    n = {"videos": conn.execute("SELECT COUNT(*) c FROM videos WHERE final_species=?", (old,)).fetchone()["c"]}
    n["counts"] = 0
    for r in conn.execute("SELECT id, count_json FROM videos WHERE count_json LIKE ?", (f'%"{old}"%',)):
        try:
            if old in json.loads(r["count_json"] or "{}"):
                n["counts"] += 1
        except Exception:
            pass
    n["best"] = conn.execute("SELECT COUNT(*) c FROM best_photos WHERE species=?", (old,)).fetchone()["c"]
    n["thumbs"] = conn.execute("SELECT COUNT(*) c FROM video_thumbs WHERE species=?", (old,)).fetchone()["c"]
    n["boxes"] = conn.execute("SELECT COUNT(*) c FROM detections WHERE final_cls=?", (old,)).fetchone()["c"]
    n["candidates"] = conn.execute("SELECT COUNT(*) c FROM train_candidates WHERE label=? AND status IN"
                                   " ('pending','selected')", (old,)).fetchone()["c"]
    return n


def rename_species(conn, old, new) -> dict:
    """커밋은 부르는 쪽(종 목록 UPDATE 와 한 트랜잭션)"""
    plan = rename_plan(conn, old, new)
    todo = sum(plan.values())
    path = backup(conn, "species_rename") if todo else None
    conn.execute("UPDATE videos SET final_species=? WHERE final_species=?", (new, old))
    for r in conn.execute("SELECT id, count_json FROM videos WHERE count_json LIKE ?", (f'%"{old}"%',)).fetchall():
        try:
            d = json.loads(r["count_json"] or "{}")
        except Exception:
            continue
        if old in d:
            d2 = {}
            for k, v in d.items():
                k2 = new if k == old else k
                d2[k2] = max(d2.get(k2) or 0, v or 0) if k2 in d2 else v
            conn.execute("UPDATE videos SET count_json=? WHERE id=?", (json.dumps(d2, ensure_ascii=False), r["id"]))
    conn.execute("UPDATE best_photos SET species=? WHERE species=?", (new, old))
    conn.execute("UPDATE OR IGNORE video_thumbs SET species=? WHERE species=?", (new, old))
    conn.execute("DELETE FROM video_thumbs WHERE species=?", (old,))       # 같은 영상에 새 이름 칸이 이미 있던 경우
    conn.execute("UPDATE detections SET final_cls=? WHERE final_cls=?", (new, old))
    conn.execute("UPDATE train_candidates SET label=? WHERE label=? AND status IN ('pending','selected')", (new, old))
    return {"counts": plan, "backup": bool(path)}


def edit_species(conn, sid, body, actor) -> dict:
    allow = ["name_ko", "sci_name", "grade", "field", "is_active", "sort_order", "code", "natmon", "ksl_code"]
    f = [k for k in allow if k in body]
    if not f:
        return {"ok": True}
    r = conn.execute("SELECT * FROM species_master WHERE id=?", (sid,)).fetchone()
    if not r:
        raise MasterError("없는 종", 404)
    out = {"ok": True}
    new = (body.get("name_ko") or "").strip() if "name_ko" in body else None
    if new is not None:
        if not new:
            raise MasterError("종명을 입력하세요")
        if new != r["name_ko"] and conn.execute("SELECT 1 FROM species_master WHERE name_ko=? AND id!=?"
                                                " AND is_active=1", (new, sid)).fetchone():
            raise MasterError(f"「{new}」은(는) 이미 종 목록에 있습니다", 409)
        body = {**body, "name_ko": new}
    try:
        if new is not None and new != r["name_ko"]:
            out["renamed"] = rename_species(conn, r["name_ko"], new)
        conn.execute(f"UPDATE species_master SET {','.join(k + '=?' for k in f)}, updated_by=?, updated_at=?"
                     " WHERE id=?", (*[body[k] for k in f], actor, now(), sid))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    set_names_from(conn)
    detail = {k: body[k] for k in f}
    if out.get("renamed"):
        detail["before"] = r["name_ko"]
        detail["renamed"] = out["renamed"]["counts"]
    log(conn, actor, "species_edit", "species", sid, json.dumps(detail, ensure_ascii=False))
    return out


# ---------------------------------------------------------------- 조사지점 엑셀
HEAD = {
    "folder_name": ("폴더명", "폴더", "카메라", "카메라명", "조사지점", "조사지점명", "지점", "지점명", "folder",
                    "foldername", "camera"),
    "site_code": ("대상지코드", "코드", "지점코드", "sitecode", "code"),
    "site_type": ("대상지구분", "구분", "sitetype", "type"),
    "pos_x": ("위치x", "경도", "x", "lon", "lng", "longitude", "posx"),
    "pos_y": ("위치y", "위도", "y", "lat", "latitude", "posy"),
    "note": ("비고", "메모", "note"),
}


def _norm_head(s):
    return "".join(str(s or "").split()).replace("_", "").replace("-", "").replace("(", "").replace(")", "").lower()


def _read_table(data: bytes, filename: str) -> list:
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise MasterError("이 PC 에서는 엑셀 파일을 읽을 수 없습니다 — CSV 로 저장해 올려 주세요")
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    if name.endswith(".csv") or name.endswith(".txt"):
        for enc in ("utf-8-sig", "cp949"):
            try:
                return [r for r in csv.reader(io.StringIO(data.decode(enc)))]
            except UnicodeDecodeError:
                continue
        raise MasterError("CSV 글자 인코딩을 알 수 없습니다(UTF-8 또는 CP949)")
    raise MasterError("엑셀(.xlsx) 또는 CSV 파일만 올릴 수 있습니다")


def parse_sites(data: bytes, filename: str) -> list:
    rows = _read_table(data, filename)
    want = {k: {_norm_head(x) for x in v} for k, v in HEAD.items()}
    for hi, row in enumerate(rows[:10]):
        cols = {}
        for ci, cell in enumerate(row):
            h = _norm_head(cell)
            for k, names in want.items():
                if h in names and k not in cols:
                    cols[k] = ci
        if "folder_name" in cols and ("site_code" in cols or "pos_x" in cols):
            break
    else:
        raise MasterError("머리글(폴더명 · 대상지코드 · 위치_X · 위치_Y)을 찾지 못했습니다")
    out = []
    for i, row in enumerate(rows[hi + 1:], start=hi + 2):
        vals = {k: (row[c] if c < len(row) else None) for k, c in cols.items()}
        if all(v in (None, "") for v in vals.values()):
            continue
        out.append({"line": i, **{k: (str(v).strip() if isinstance(v, str) else v) for k, v in vals.items()}})
    return out


def _num(v, lo, hi):
    if v in (None, ""):
        return None, None
    try:
        f = float(str(v).replace(",", ""))
    except ValueError:
        return None, "숫자가 아닙니다"
    if not lo <= f <= hi:
        return None, "범위를 벗어났습니다"
    return f, None


def plan_sites(conn, items) -> dict:
    from .uploads import normalize_name
    sites = [dict(r) for r in conn.execute("SELECT * FROM site_master")]
    by_name = {s["folder_name"]: s for s in sites}
    by_norm = {normalize_name(s["folder_name"]): s for s in sites}
    types = set(master.options(conn, "site_type").get("site_type", []))
    seen, plan = set(), {"new": [], "update": [], "same": [], "errors": [], "warnings": []}
    for it in items:
        name = str(it.get("folder_name") or "").strip()
        err = []
        if not name:
            err.append("폴더명이 비었습니다")
        key = normalize_name(name)
        if key in seen:
            err.append("파일 안에 같은 폴더명이 두 번 있습니다")
        seen.add(key)
        x, ex = _num(it.get("pos_x"), -180, 180)
        y, ey = _num(it.get("pos_y"), -90, 90)
        if ex:
            err.append(f"위치_X {ex}")
        if ey:
            err.append(f"위치_Y {ey}")
        cur = by_name.get(name) or by_norm.get(key)
        code = str(it.get("site_code") or "").strip() or None
        if not cur and not code:
            err.append("새 지점은 대상지코드가 필요합니다")
        if err:
            plan["errors"].append({"line": it["line"], "folder_name": name, "errors": err})
            continue
        stype = str(it.get("site_type") or "").strip() or None
        if stype and types and stype not in types:
            plan["warnings"].append({"line": it["line"], "folder_name": name,
                                     "warning": f"대상지구분 「{stype}」은(는) 선택 항목에 없습니다"})
        vals = {"site_code": code, "site_type": stype, "pos_x": x, "pos_y": y,
                "note": str(it.get("note")).strip() if it.get("note") not in (None, "") else None}
        vals = {k: v for k, v in vals.items() if v is not None}
        if cur:
            diff = {k: {"before": cur.get(k), "after": v} for k, v in vals.items() if cur.get(k) != v}
            e = {"line": it["line"], "id": cur["id"], "folder_name": cur["folder_name"], "input_name": name,
                 "changes": diff}
            (plan["update"] if diff or not cur["is_active"] else plan["same"]).append(e)
        else:
            plan["new"].append({"line": it["line"], "folder_name": name, **vals})
    return plan


def apply_sites(conn, plan, actor) -> dict:
    if plan["update"]:
        backup(conn, "site_import")
    t = now()
    try:
        for e in plan["new"]:
            conn.execute("INSERT INTO site_master(folder_name, site_code, site_type, pos_x, pos_y, note, updated_by,"
                         " updated_at) VALUES(?,?,?,?,?,?,?,?)",
                         (e["folder_name"], e["site_code"], e.get("site_type") or "탐방로", e.get("pos_x"),
                          e.get("pos_y"), e.get("note"), actor, t))
        for e in plan["update"]:
            ch = {k: v["after"] for k, v in e["changes"].items()}
            ch["is_active"] = 1
            conn.execute(f"UPDATE site_master SET {','.join(k + '=?' for k in ch)}, updated_by=?, updated_at=?"
                         " WHERE id=?", (*ch.values(), actor, t, e["id"]))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    log(conn, actor, "site_import", "site", None, json.dumps(
        {"new": [e["folder_name"] for e in plan["new"]],
         "update": [{"folder_name": e["folder_name"], "changes": e["changes"]} for e in plan["update"]]},
        ensure_ascii=False))
    return {"added": len(plan["new"]), "updated": len(plan["update"])}


# ---------------------------------------------------------------- 0927(사용자 17:54): 조사지점 삭제
def site_usage(conn, sid, name) -> dict:
    """그 지점으로 남은 것 — 조사기록(취소 안 된 행) · 검수(확정) 안 한 영상"""
    obs = conn.execute("SELECT COUNT(*) c FROM observations WHERE retracted_at IS NULL AND (camera_id=?"
                       " OR (camera_id IS NULL AND site_folder=?))", (sid, name)).fetchone()["c"]
    vids = conn.execute("SELECT COUNT(*) c FROM videos WHERE (camera_id=? OR (camera_id IS NULL AND site_folder=?))"
                        " AND COALESCE(status,'pending')!='confirmed'", (sid, name)).fetchone()["c"]
    return {"observations": obs, "videos": vids}


def delete_site(conn, sid, actor) -> dict:
    r = conn.execute("SELECT * FROM site_master WHERE id=?", (sid,)).fetchone()
    if not r:
        raise MasterError("없는 지점", 404)
    u = site_usage(conn, sid, r["folder_name"])
    if u["observations"] or u["videos"]:
        parts = ([f"조사기록 {u['observations']:,}건"] if u["observations"] else []) + \
                ([f"검수하지 않은 영상 {u['videos']:,}편"] if u["videos"] else [])
        msg = f"「{r['folder_name']}」 조사지점에 등록된 {' · '.join(parts)}이 남아 있어 삭제할 수 없습니다"
        raise MasterError(msg, 409, {"message": msg, **u, "camera_id": sid, "name": r["folder_name"]})
    conn.execute("DELETE FROM camera_alias WHERE camera_id=?", (sid,))
    conn.execute("DELETE FROM camera_deployments WHERE camera_id=?", (sid,))
    conn.execute("DELETE FROM site_master WHERE id=?", (sid,))
    conn.commit()
    log(conn, actor, "site_delete", "site", sid, r["folder_name"])
    return {"ok": True, "mode": "deleted", "name": r["folder_name"]}
