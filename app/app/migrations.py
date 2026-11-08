"""S2: 데이터 이행(값 치환 등 되돌리기 어려운 것).

규칙
- 이행마다 이름이 있고 schema_migrations 에 한 번만 기록된다.
- 실제로 바꿀 행이 있을 때만, 바꾸기 직전에 DB 전체를 백업한다(db.backup).
- 바꾸는 방법은 「정확히 같은 값」 비교뿐이다. 문자열 치환(replace)을 쓰지 않는다 —
  「오리」→「오리류」를 치환으로 하면 두 번째 실행에서 「오리류류」가 된다.
- 사람이 설정 화면에서 고친 값(기본값과 다른 이름 · 학명)은 건드리지 않고 로그만 남긴다.
"""
import json, logging, re

from .db import backup, migration_done, mark_migration, now
from .species import LEGACY_NAMES, canon, canon_counts

log = logging.getLogger("camtrap.migrate")

# species_master: code → (옛 이름, 새 이름, 옛 학명, 새 학명). 학명 None = 그대로
SPECIES_RENAMES = {
    "duck":           ("오리",     "오리류",        "Anas spp.",          "Anatidae (오리과)"),
    "night_duck":     ("오리",     "오리류",        "Anas spp.",          "Anatidae (오리과)"),
    "heron_egret":    ("왜가리",   "왜가리/백로류", None, None),
    "dove":           ("비둘기",   "멧비둘기",      None, None),
    "small_songbird": ("명금류",   "소형 산새류",   "Passeriformes spp.", "Passeriformes (참새목)"),
    "woodpecker":     ("딱따구리", "딱다구리류",    None, None),
}

M_SPECIES = "s2_species_names"


def _legacy_json_like():
    """count_json 에 옛 이름 키가 들어 있을 만한 행을 좁히는 LIKE 조건"""
    keys = [k for k in LEGACY_NAMES]
    return " OR ".join(["count_json LIKE ?"] * len(keys)), [f'%"{k}"%' for k in keys]


def _plan_species(conn):
    """바꿀 대상만 모은다 (아무것도 안 바꿈)"""
    plan = {"master": [], "master_kept": [], "videos": [], "counts": [], "best": []}
    for code, (old, new, old_sci, new_sci) in SPECIES_RENAMES.items():
        for r in conn.execute("SELECT id, name_ko, sci_name FROM species_master WHERE code=?", (code,)):
            if r["name_ko"] == old:
                sci = new_sci if (new_sci and r["sci_name"] == old_sci) else r["sci_name"]
                plan["master"].append((r["id"], new, sci))
            elif r["name_ko"] not in (new, canon(new)):   # 0926: 이미 표준 이름(오리과 등)이면 경고 안 함
                plan["master_kept"].append((code, r["name_ko"]))
    # 박스 단위 background 행(「배경」)은 영상 단위 빈영상과 다른 뜻이라 그대로 둔다
    olds = list(LEGACY_NAMES)
    q = ",".join("?" * len(olds))
    plan["videos"] = [(r["id"], canon(r["final_species"])) for r in conn.execute(
        f"SELECT id, final_species FROM videos WHERE final_species IN ({q})", olds)]
    cond, args = _legacy_json_like()
    for r in conn.execute(f"SELECT id, count_json FROM videos WHERE {cond}", args):
        try:
            d = json.loads(r["count_json"] or "{}")
        except Exception:
            continue
        nd = canon_counts(d)
        if nd != d:
            plan["counts"].append((r["id"], json.dumps(nd, ensure_ascii=False)))
    has_best = conn.execute("SELECT 1 FROM sqlite_master WHERE name='best_photos'").fetchone()
    if has_best:
        plan["best"] = [(r["id"], canon(r["species"])) for r in conn.execute(
            f"SELECT id, species FROM best_photos WHERE species IN ({q})", olds)]
    return plan


def migrate_species_names(conn):
    """종 이름 이행 — 오리→오리류 · 왜가리→왜가리/백로류 · 비둘기→멧비둘기 ·
    딱따구리→딱다구리류 · 명금류→소형 산새류 · 배경→빈영상.

    대상: species_master.name_ko(+학명 2종) · videos.final_species ·
          videos.count_json 의 키 · best_photos.species.
    anomaly_json(영상당 약 20KB)은 다시 쓰지 않는다 — 읽을 때 species.display()/canon() 으로 맞춘다.
    """
    if migration_done(conn, M_SPECIES):
        return None
    plan = _plan_species(conn)
    n = {k: len(v) for k, v in plan.items()}
    todo = n["master"] + n["videos"] + n["counts"] + n["best"]
    bpath = backup(conn, M_SPECIES) if todo else None
    try:
        for sid, name, sci in plan["master"]:
            conn.execute("UPDATE species_master SET name_ko=?, sci_name=?, updated_at=? WHERE id=?",
                         (name, sci, now(), sid))
        conn.executemany("UPDATE videos SET final_species=? WHERE id=?",
                         [(v, i) for i, v in plan["videos"]])
        conn.executemany("UPDATE videos SET count_json=? WHERE id=?",
                         [(v, i) for i, v in plan["counts"]])
        conn.executemany("UPDATE best_photos SET species=? WHERE id=?",
                         [(v, i) for i, v in plan["best"]])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    for code, name in plan["master_kept"]:
        log.warning("종 이름 이행: %s 는 사람이 고친 이름 「%s」이라 그대로 둠", code, name)
    detail = json.dumps(n, ensure_ascii=False)
    mark_migration(conn, M_SPECIES, bpath, detail)
    log.info("종 이름 이행 완료 %s (백업 %s)", detail, bpath or "없음 — 바꿀 행 없음")
    return {"counts": n, "backup": bpath}


M_BACKFILL = "s2_backfill_records"
_NOTE_ITEM = re.compile(r"^\s*(.+?)\s+(\d+)\s*$")


def _items_from_note(v):
    """0831 일괄 처리가 비고에 남긴 종 구성 「오리 22, 왜가리 1」 → [(종, 수)] (형식이 정확할 때만)"""
    note = (v["review_note"] or "").strip()
    if "," not in note:
        return None
    out = []
    for part in note.split(","):
        m = _NOTE_ITEM.match(part)
        if not m:
            return None
        out.append((canon(m.group(1)), int(m.group(2))))
    names = [n for n, _ in out]
    if canon(v["final_species"]) not in names or len(set(names)) != len(names):
        return None
    return out


def backfill_records(conn):
    """S2 이전 기록을 새 표로 옮긴다(값을 지우거나 바꾸지 않고 빈 칸 · 새 행만 채움).

    - videos.camera_id: 원본 폴더 이름이 조사지점 폴더명(또는 별칭)과 같으면
    - videos.shot_src: 이미 있던 촬영일시는 출처를 알 수 없으므로 'legacy'
    - observations: 확정된 영상마다(source='legacy', 확정자 · 시각은 원래 값). 0831 일괄 처리가
      비고에 남긴 2종 구성은 종마다 한 행으로. 변경 이력은 남기지 않는다(사람의 동작이 아님)
    - hold_requests: 보류 중인 영상마다. 비고 「사유 · 메모」를 새 4종 사유로
      (요청 시각은 0831 이 남기지 않았으므로 이행 시각, schema_migrations.detail 에 적음)
    """
    if migration_done(conn, M_BACKFILL):
        return None
    from . import records, master
    from pathlib import Path
    conf = conn.execute("SELECT * FROM videos WHERE status='confirmed'").fetchall()
    holds = conn.execute("SELECT * FROM videos WHERE status='hold'").fetchall()
    no_cam = conn.execute("SELECT id, src_path, site_folder FROM videos WHERE camera_id IS NULL").fetchall()
    no_src = conn.execute("SELECT COUNT(*) c FROM videos WHERE shot_at IS NOT NULL AND shot_src IS NULL"
                          ).fetchone()["c"]
    have_obs = {r["video_id"] for r in conn.execute("SELECT DISTINCT video_id FROM observations")}
    have_hold = {r["video_id"] for r in conn.execute("SELECT DISTINCT video_id FROM hold_requests")}
    todo = len(conf) + len(holds) + len(no_cam) + no_src
    bpath = backup(conn, M_BACKFILL) if todo else None
    n = {"camera_id": 0, "shot_src_legacy": no_src, "observations": 0, "multi_species": 0,
         "hold_requests": 0}
    try:
        cam_cache = {}
        for r in no_cam:
            folder = r["site_folder"] or Path((r["src_path"] or "").replace("\\", "/")).parent.name
            if folder not in cam_cache:
                cam_cache[folder] = master.camera_for(conn, folder)
            if cam_cache[folder]:
                conn.execute("UPDATE videos SET camera_id=? WHERE id=?", (cam_cache[folder], r["id"]))
                n["camera_id"] += 1
        conn.execute("UPDATE videos SET shot_src='legacy' WHERE shot_at IS NOT NULL AND shot_src IS NULL")
        for v in conf:
            if v["id"] in have_obs:
                continue
            v = conn.execute("SELECT * FROM videos WHERE id=?", (v["id"],)).fetchone()   # camera_id 반영본
            items = _items_from_note(v)
            if items:
                n["multi_species"] += 1
            items = items or records.default_items(v)
            records.record_confirm(conn, v, items, v["reviewed_by"], "legacy", None,
                                   v["review_note"], at=v["reviewed_at"] or v["created_at"],
                                   log_change=False)
            n["observations"] += 1
        t = now()
        for v in holds:
            if v["id"] in have_hold:
                continue
            reason, memo = records.parse_hold_note(v["review_note"])
            conn.execute("INSERT INTO hold_requests(video_id,reason,memo,requested_by,requested_at)"
                         " VALUES(?,?,?,?,?)", (v["id"], reason, memo, v["reviewed_by"], t))
            n["hold_requests"] += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    detail = json.dumps({**n, "hold_requested_at": "이행 시각(0831 은 보류 시각을 남기지 않음)"},
                        ensure_ascii=False)
    mark_migration(conn, M_BACKFILL, bpath, detail)
    log.info("기존 기록 이행 완료 %s (백업 %s)", detail, bpath or "없음")
    return {"counts": n, "backup": bpath}


M_SCI = "s2_group_sci_names"
# 묶음 이름 조류의 학명을 과(科) 표기로 (2026-09-22 확정). code → (옛 기본 학명들, 새 학명)
GROUP_SCI = {
    "duck":           (("Anas spp.",), "Anatidae (오리과)"),
    "night_duck":     (("Anas spp.",), "Anatidae (오리과)"),
    "small_songbird": (("Passeriformes spp.",), "Passeriformes (참새목)"),
    "heron_egret":    (("Ardea cinerea",), "Ardeidae (백로과)"),
    "woodpecker":     (("Picidae spp.",), "Picidae (딱다구리과)"),
}


def migrate_group_sci(conn):
    """species_master 학명만. 옛 기본값 그대로인 행만 바꾸고 사람이 고친 학명은 둔다.
    이미 확정된 조사기록(observations)의 학명 스냅샷은 바꾸지 않는다(목업 N-13)."""
    if migration_done(conn, M_SCI):
        return None
    todo = []
    for code, (olds, new) in GROUP_SCI.items():
        q = ",".join("?" * len(olds))
        todo += [(new, r["id"]) for r in conn.execute(
            f"SELECT id FROM species_master WHERE code=? AND sci_name IN ({q})", (code, *olds))]
    bpath = backup(conn, M_SCI) if todo else None
    conn.executemany("UPDATE species_master SET sci_name=?, updated_at='" + now() + "' WHERE id=?", todo)
    conn.commit()
    mark_migration(conn, M_SCI, bpath, json.dumps({"master": len(todo)}))
    return {"counts": len(todo), "backup": bpath}


# ---- 0926: 국가 표준 종목록 표현 ------------------------------------------------------
M_KSL = "ksl_0926_names"
# code → (옛 기본 이름들, 새 이름, 옛 기본 학명들, 새 학명)
KSL_RENAMES = {
    "duck":           (("오리류", "오리"), "오리과", ("Anatidae (오리과)", "Anas spp."), "Anatidae"),
    "night_duck":     (("오리류", "오리"), "오리과", ("Anatidae (오리과)", "Anas spp."), "Anatidae"),
    "heron_egret":    (("왜가리/백로류", "왜가리"), "백로과", ("Ardeidae (백로과)",), "Ardeidae"),
    "woodpecker":     (("딱다구리류", "딱따구리"), "딱다구리과", ("Picidae (딱다구리과)",), "Picidae"),
    "small_songbird": (("소형 산새류", "명금류"), "참새목", ("Passeriformes (참새목)", "Passeriformes spp."), "Passeriformes"),
    "raptor":         ((), None, ("Accipitriformes spp.", "Accipitriformes (수리목)",
                                   "Falconiformes · Strigiformes (매목 · 올빼미목)"),
                       "Accipitridae · Falconidae · Strigidae · Tytonidae (수리과 · 매과 · 올빼미과 · 가면올빼미과)"),
    "squirrel":       ((), None, ("Tamias sibiricus",), "Eutamias sibiricus"),
    "bear":           ((), None, ("Ursus thibetanus",), "Ursus thibetanus ussuricus"),
}
# 확정 종 이름이 들어 있는 칸(정확히 같은 값만 바꾼다)
KSL_NAME_COLS = [("videos", "final_species"), ("best_photos", "species"), ("observations", "species"),
                 ("video_thumbs", "species"), ("train_candidates", "label"), ("train_candidates", "ai_species"),
                 ("staged", "proposed_species")]
KSL_OLD = {"오리류": "오리과", "왜가리/백로류": "백로과", "딱다구리류": "딱다구리과", "소형 산새류": "참새목"}


def _has(conn, table, col):
    return any(r["name"] == col for r in conn.execute(f"PRAGMA table_info({table})"))


def migrate_ksl_names(conn):
    """상위 분류군 이름 · 학명을 국가 표준 종목록 표현으로, 천연기념물을 등급에서 따로 칸으로.

    species_master: 기본값 그대로인 이름 · 학명만 바꾼다(사람이 고친 값은 로그만). ksl_code = 표준 목록 KTSN.
    천연기념물: 등급 「천연기념물」 → 등급 해당없음 + natmon=1, 수달 · 반달가슴곰 natmon=1.
    기록: 확정 종 이름 칸 · count_json 키 · 자주 보는 통계 조건의 종 이름. 이미 확정된 조사기록의
    학명 · 등급 스냅샷은 그대로(N-13). change_log 는 옛 이름 그대로 — 읽는 쪽이 canon() 으로 맞춘다."""
    if migration_done(conn, M_KSL):
        return None
    from . import ksl
    plan = {"master": [], "kept": [], "cells": [], "counts": [], "presets": []}
    for code, (olds, new, old_sci, new_sci) in KSL_RENAMES.items():
        for r in conn.execute("SELECT id, name_ko, sci_name FROM species_master WHERE code=?", (code,)):
            name = new if (new and r["name_ko"] in olds) else r["name_ko"]
            sci = new_sci if (new_sci and (r["sci_name"] in old_sci or not r["sci_name"])) else r["sci_name"]
            if new and r["name_ko"] not in olds and r["name_ko"] != new:
                plan["kept"].append((code, r["name_ko"]))
            if (name, sci) != (r["name_ko"], r["sci_name"]):
                plan["master"].append((name, sci, r["id"]))
    for t, c in KSL_NAME_COLS:
        if not _has(conn, t, c):
            continue
        q = ",".join("?" * len(KSL_OLD))
        n = conn.execute(f"SELECT COUNT(*) c FROM {t} WHERE {c} IN ({q})", list(KSL_OLD)).fetchone()["c"]
        if n:
            plan["cells"].append((t, c, n))
    for r in conn.execute("SELECT id, count_json FROM videos WHERE " +
                          " OR ".join(["count_json LIKE ?"] * len(KSL_OLD)), [f'%"{k}"%' for k in KSL_OLD]):
        try:
            d = json.loads(r["count_json"] or "{}")
        except Exception:
            continue
        nd = canon_counts(d)
        if nd != d:
            plan["counts"].append((json.dumps(nd, ensure_ascii=False), r["id"]))
    for r in conn.execute("SELECT id, params FROM stat_presets"):
        try:
            d = json.loads(r["params"] or "{}")
        except Exception:
            continue
        sp = d.get("species")
        if isinstance(sp, str):
            nsp = ",".join(canon(x) for x in sp.split(",") if x)
        elif isinstance(sp, list):
            nsp = [canon(x) for x in sp]
        else:
            continue
        if nsp != sp:
            d["species"] = nsp
            plan["presets"].append((json.dumps(d, ensure_ascii=False), r["id"]))
    todo = len(plan["master"]) + sum(x[2] for x in plan["cells"]) + len(plan["counts"]) + len(plan["presets"])
    bpath = backup(conn, M_KSL) if todo else None
    try:
        t = now()
        for name, sci, sid in plan["master"]:
            conn.execute("UPDATE species_master SET name_ko=?, sci_name=?, updated_at=? WHERE id=?", (name, sci, t, sid))
        for tbl, col, _n in plan["cells"]:
            for old, new in KSL_OLD.items():
                if tbl == "observations":        # UNIQUE(video_id, species) — 새 이름 행이 이미 있으면 옛 행은 둔다
                    conn.execute(f"UPDATE observations SET species=? WHERE species=? AND NOT EXISTS (SELECT 1 FROM"
                                 f" observations o2 WHERE o2.video_id=observations.video_id AND o2.species=?)", (new, old, new))
                elif tbl == "video_thumbs":
                    conn.execute(f"UPDATE OR IGNORE video_thumbs SET species=? WHERE species=?", (new, old))
                else:
                    conn.execute(f"UPDATE {tbl} SET {col}=? WHERE {col}=?", (new, old))
        conn.executemany("UPDATE videos SET count_json=? WHERE id=?", plan["counts"])
        conn.executemany("UPDATE stat_presets SET params=? WHERE id=?", plan["presets"])
        # 천연기념물 → 따로 칸
        conn.execute("UPDATE species_master SET natmon=1, grade='해당없음' WHERE grade='천연기념물'")
        conn.execute("UPDATE species_master SET natmon=1 WHERE code IN ('otter','bear') AND COALESCE(natmon,0)=0")
        conn.execute("UPDATE option_items SET is_active=0 WHERE kind='grade' AND value='천연기념물'")
        # 표준 목록 KTSN
        for r in conn.execute("SELECT id, name_ko, code FROM species_master").fetchall():
            if r["code"] in ksl.SUB_SCOPE:
                continue
            k = ksl.by_name(conn, r["name_ko"])
            if k:
                conn.execute("UPDATE species_master SET ksl_code=? WHERE id=? AND (ksl_code IS NULL OR ksl_code='')",
                             (k["ktsn"], r["id"]))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    for code, name in plan["kept"]:
        log.warning("표준 목록 이름 이행: %s 는 사람이 고친 이름 「%s」이라 그대로 둠", code, name)
    detail = json.dumps({"master": len(plan["master"]), "cells": plan["cells"], "counts": len(plan["counts"]),
                         "presets": len(plan["presets"])}, ensure_ascii=False)
    mark_migration(conn, M_KSL, bpath, detail)
    log.info("표준 목록 이름 이행 완료 %s (백업 %s)", detail, bpath or "없음")
    return {"detail": detail, "backup": bpath}


M_OBS_SUB = "obs_sub_0927"


def migrate_obs_sub(conn):
    """0927(사용자 결정 12:49): 세부 종은 박스(개체)마다 — 조사기록 한 줄 = 영상 × 종 × 세부 종.
    ① observations 의 UNIQUE(video_id, species)를 빼고(표를 다시 만든다 — SQLite 는 제약만 지울 수 없음)
       uq_obs_vss(video_id, species, 세부 종) 유일 색인으로 바꾼다.
    ② 옛 기록(영상 × 종마다 세부 종 하나)의 세부 종을 그 종 박스의 final_sub 로 옮겨, 박스 라벨이 그대로 보이게 한다.
    바꿀 것이 있을 때만 백업 먼저. 여러 번 불려도 같은 결과."""
    import re
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='observations'").fetchone()
    sql = row["sql"] if row else ""
    pat = re.compile(r",\s*UNIQUE\s*\(\s*video_id\s*,\s*species\s*\)", re.I)
    need_rebuild = bool(pat.search(sql))
    fill = conn.execute("SELECT COUNT(*) c FROM observations o WHERE o.retracted_at IS NULL AND o.sub_ktsn IS NOT NULL"
                        " AND o.sub_ktsn!='' AND o.video_id IS NOT NULL AND EXISTS (SELECT 1 FROM detections d"
                        " WHERE d.video_id=o.video_id AND d.final_sub IS NULL)").fetchone()["c"] \
        if not migration_done(conn, M_OBS_SUB) else 0
    has_idx = conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='uq_obs_vss'").fetchone()
    if not need_rebuild and not fill:
        if not has_idx:
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_obs_vss ON observations(video_id, species, COALESCE(sub_ktsn,''))")
            conn.commit()
        if not migration_done(conn, M_OBS_SUB):
            mark_migration(conn, M_OBS_SUB, None, json.dumps({"rebuild": False, "boxes": 0}))
        return {"rebuild": False, "boxes": 0, "backup": None}
    bpath = backup(conn, M_OBS_SUB)
    n_box = 0
    try:
        if need_rebuild:
            conn.commit()
            conn.execute("PRAGMA foreign_keys=OFF")
            new_sql = pat.sub("", sql).replace("CREATE TABLE observations", "CREATE TABLE observations_0927", 1)
            new_sql = re.sub(r"CREATE TABLE\s+(IF NOT EXISTS\s+)?observations\b", "CREATE TABLE observations_0927", new_sql, count=1)
            conn.execute("DROP TABLE IF EXISTS observations_0927")
            conn.execute(new_sql)
            cols = [r["name"] for r in conn.execute("PRAGMA table_info(observations)")]
            cl = ",".join(cols)
            conn.execute(f"INSERT INTO observations_0927({cl}) SELECT {cl} FROM observations")
            conn.execute("DROP TABLE observations")
            conn.execute("ALTER TABLE observations_0927 RENAME TO observations")
            for ddl in ("CREATE INDEX IF NOT EXISTS idx_obs_shot ON observations(shot_date)",
                        "CREATE INDEX IF NOT EXISTS idx_obs_cam ON observations(camera_id, shot_date)",
                        "CREATE INDEX IF NOT EXISTS idx_obs_species ON observations(species)",
                        "CREATE INDEX IF NOT EXISTS idx_obs_batch ON observations(batch_id)",
                        "CREATE INDEX IF NOT EXISTS idx_obs_unsync ON observations(id) WHERE synced_at IS NULL"):
                conn.execute(ddl)
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_obs_vss ON observations(video_id, species, COALESCE(sub_ktsn,''))")
        if not migration_done(conn, M_OBS_SUB):
            from .boxes import label
            rows = conn.execute("SELECT video_id, species, sub_ktsn FROM observations WHERE retracted_at IS NULL"
                                " AND sub_ktsn IS NOT NULL AND sub_ktsn!='' AND video_id IS NOT NULL").fetchall()
            for o in rows:
                for d in conn.execute("SELECT * FROM detections WHERE video_id=? AND final_sub IS NULL AND deleted_at IS NULL",
                                      (o["video_id"],)).fetchall():
                    if label(d) == o["species"]:
                        conn.execute("UPDATE detections SET final_sub=? WHERE id=?", (o["sub_ktsn"], d["id"]))
                        n_box += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")
    detail = json.dumps({"rebuild": need_rebuild, "boxes": n_box})
    mark_migration(conn, M_OBS_SUB, bpath, detail)
    log.info("세부 종 박스마다 이행 %s (백업 %s)", detail, bpath)
    return {"rebuild": need_rebuild, "boxes": n_box, "backup": bpath}


def run_all(conn):
    """init_db() 가 부른다. 순서가 곧 적용 순서 — 이름을 먼저 바꾼 뒤 기록을 옮긴다."""
    return {M_SPECIES: migrate_species_names(conn),
            M_SCI: migrate_group_sci(conn),
            M_BACKFILL: backfill_records(conn),
            M_KSL: migrate_ksl_names(conn),
            M_OBS_SUB: migrate_obs_sub(conn)}
