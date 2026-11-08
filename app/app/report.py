"""확인 완료된 영상을 기관 양식으로 내보내기.

양식: NO / 과제명 / 분야명 / 사무소명 / 촬영일자 / 촬영시각 /
      대상지코드 / 대상지구분 / 종명 / 학명 / 개체수 / 멸종위기등급 / 천연기념물 /
      위치_X / 위치_Y  (+ 확인자 / 확인일시)
"""
import csv, json, os
from datetime import datetime
from pathlib import Path

from .db import connect
from . import master
from .species import is_empty, EMPTY_SP

HEADERS = ["NO", "과제명", "분야명", "사무소명", "촬영일자", "촬영시각",
           "대상지코드", "대상지구분", "종명", "학명", "개체수", "멸종위기등급", "천연기념물",
           "위치_X", "위치_Y", "확인자", "확인일시"]
# 0926: 천연기념물은 등급과 따로 칸(O / 빈칸). 종명 · 학명 · 등급은 세부 종을 고른 기록이면 세부 종 값


def _shot_from_file(path: str):
    """촬영일시가 비어 있을 때 — S2: 파일 메타데이터(영상 컨테이너 · EXIF), 없으면
    수정 시각 − 영상 길이. 파일 이름의 날짜는 쓰지 않는다."""
    try:
        from .mediameta import read_shot
        s = read_shot(path)["shot_at"]
        return datetime.fromisoformat(s) if s else None
    except Exception:
        return None


def obs_rows(conn, where="1=1", args=()) -> dict:
    """S4: 조사기록(observations) → 기관 양식 16칸 + 천연기념물(0926). 여러 종이 찍힌 영상은 종마다 한 행.
    값은 확정 순간의 스냅샷(종 · 학명 · 등급 · 조사지점 · 좌표)이라 마스터를 고쳐도 과거 야장은 그대로.
    빈영상 · 취소된 행은 넣지 않는다. where 는 observations 별칭 o 기준."""
    org = master.org(conn)
    users = {u["id"]: u["display_name"] for u in conn.execute("SELECT id,display_name FROM users")}
    obs = conn.execute(
        "SELECT o.* FROM observations o WHERE o.retracted_at IS NULL AND o.species != ?"
        f" AND ({where}) ORDER BY o.shot_at IS NULL, o.shot_at, o.filename, o.id",
        (EMPTY_SP, *args)).fetchall()
    rows, warns = [], []
    for no, o in enumerate(obs, 1):
        date_s = (o["shot_date"] or "").replace("-", "")
        time_s = o["shot_time"] or ""
        if not date_s:
            warns.append(f"{o['filename']}: 촬영일시를 확인하세요")
        if not o["site_code"]:
            warns.append(f"{o['filename']}: 조사지점 '{o['site_folder'] or '?'}' 미등록")
        if not o["sci_name"]:
            warns.append(f"{o['sub_name'] or o['species']}: 학명 미등록")
        rows.append({
            "NO": no,
            "과제명": org.get("과제명", ""),
            "분야명": o["field"] or "",
            "사무소명": org.get("사무소명", ""),
            "촬영일자": date_s,
            "촬영시각": time_s,
            "대상지코드": o["site_code"] or "",
            "대상지구분": o["site_type"] or org.get("대상지구분", ""),
            "종명": o["sub_name"] or o["species"],
            "학명": o["sci_name"] or "",
            "개체수": o["count"] if o["count"] is not None else 1,
            "멸종위기등급": o["grade"] or "해당없음",
            "천연기념물": "O" if o["natmon"] else "",
            "위치_X": o["pos_x"] if o["pos_x"] is not None else "",
            "위치_Y": o["pos_y"] if o["pos_y"] is not None else "",
            "확인자": users.get(o["confirmed_by"], ""),
            "확인일시": (o["confirmed_at"] or "").replace("T", " "),
            "_원본파일": o["filename"],
            "_video_id": o["video_id"],
            "_observation_id": o["id"],
        })
    seen, uw = set(), []
    for w in warns:
        if w not in seen:
            seen.add(w); uw.append(w)
    return {"rows": rows, "warnings": uw[:30], "count": len(rows)}


def build_rows(run_id: int, only_confirmed=True) -> dict:
    """실행 하나의 야장(0831 응답 형식 그대로). S4: 영상(videos)이 아니라 조사기록(observations)
    기준 — 여러 종 영상은 종마다 한 행, 확정분만(only_confirmed 는 호환용으로 남김)."""
    conn = connect()
    return obs_rows(conn, "o.run_id=?", (run_id,))


def write_file(run_id: int, out_path: str, only_confirmed=True) -> dict:
    data = build_rows(run_id, only_confirmed)
    rows = data["rows"]
    return _write(out_path, data)


def _write(out_path, data) -> dict:
    rows = data["rows"]
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)

    made = None
    if p.suffix.lower() in (".xlsx", ".xls"):
        try:
            made = _write_xlsx(p, rows)
        except ImportError:
            p = p.with_suffix(".csv")
    if made is None:
        with open(p, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=HEADERS, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow(r)
        made = str(p)

    return {"path": made, "count": len(rows), "warnings": data["warnings"]}


def to_bytes(data, title="조사결과"):
    """내려받기용(S4: 서버 경로를 응답에 싣지 않는다). 반환 (bytes, 확장자). openpyxl 이 없으면 CSV"""
    import io
    try:
        buf = io.BytesIO()
        _write_xlsx(buf, data["rows"], title)
        return buf.getvalue(), ".xlsx"
    except ImportError:
        s = io.StringIO()
        w = csv.DictWriter(s, fieldnames=HEADERS, extrasaction="ignore")
        w.writeheader()
        for r in data["rows"]:
            w.writerow(r)
        return s.getvalue().encode("utf-8-sig"), ".csv"


def table_bytes(rows: list, headers: list, title="목록"):
    """표 하나를 내려받기용 엑셀로(보류 목록 등). openpyxl 이 없으면 CSV. 반환 (bytes, 확장자)"""
    import io
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        wb = Workbook(); ws = wb.active; ws.title = title
        ws.append(headers)
        for c in ws[1]:
            c.fill = PatternFill("solid", fgColor="1F3864"); c.font = Font(color="FFFFFF", bold=True, size=10)
        for r in rows:
            ws.append([r.get(h, "") for h in headers])
        ws.freeze_panes = "A2"
        buf = io.BytesIO(); wb.save(buf)
        return buf.getvalue(), ".xlsx"
    except ImportError:
        s = io.StringIO()
        w = csv.DictWriter(s, fieldnames=headers, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
        return s.getvalue().encode("utf-8-sig"), ".csv"


def _write_xlsx(path, rows: list, title="조사결과") -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    wb = Workbook(); ws = wb.active; ws.title = title
    head_fill = PatternFill("solid", fgColor="1F3864")
    head_font = Font(color="FFFFFF", bold=True, size=10)
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    ws.append(HEADERS)
    for c in ws[1]:
        c.fill = head_fill; c.font = head_font
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border

    warn_fill = PatternFill("solid", fgColor="FFF2CC")
    for r in rows:
        ws.append([r.get(h, "") for h in HEADERS])
        row = ws[ws.max_row]
        for c in row:
            c.alignment = Alignment(horizontal="center", vertical="center")
            c.border = border
            c.font = Font(size=10)
        # 학명은 이탤릭, 멸종위기종은 강조
        ws.cell(row=ws.max_row, column=HEADERS.index("학명") + 1).font = Font(italic=True, size=10)
        if r.get("멸종위기등급") not in ("해당없음", "", None) or r.get("천연기념물"):
            for col in (HEADERS.index("종명") + 1, HEADERS.index("멸종위기등급") + 1, HEADERS.index("천연기념물") + 1):
                ws.cell(row=ws.max_row, column=col).fill = warn_fill

    widths = [5, 14, 9, 10, 12, 10, 16, 11, 11, 22, 8, 13, 10, 12, 12, 10, 18]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    ws.freeze_panes = "A2"
    wb.save(path)
    return str(path)


VALUE_NAMES = {"videos": "영상 수", "individuals": "개체수", "species_n": "종 수", "daily_mean": "일평균",
               "ratio": "영상 비율(%)"}
DIM_NAMES = {"day": "일", "month": "월", "season": "계절", "half": "반기", "year": "연", "site": "카메라",
             "species": "종", "taxon": "분류군", "daynight": "주야", "confirmer": "확인자", "hour": "시간대", "none": "없음"}


def pivot_bytes(s: dict, cond: str):
    """S5d: 모니터링 집계표 내려받기(M-21) — stats.series 응답 → 한 시트(조건 줄 · 집계표 · 카메라 위치별 표).
    openpyxl 이 없으면 CSV. 반환 (bytes, 확장자)"""
    import io
    P = s.get("params") or {}
    cols = [] if P.get("col") == "none" else list(s["cols"])
    head = [DIM_NAMES.get(P.get("row"), "행")] + cols + ["합계"]
    body = [[rk] + ([s["cells"][i][j] for j in range(len(cols))] if cols else []) + [s["row_totals"][i]]
            for i, rk in enumerate(s["rows"])]
    foot = ["합계"] + (list(s["col_totals"]) if cols else []) + [s["total"]]
    h = s.get("cam_species") or {"cols": [], "rows": []}     # 0927 #18: 두 번째 표 = 카메라 위치별 영상 수
    hhead = ["카메라"] + list(h["cols"]) + ["합계"]
    hbody = [[r["name"]] + list(r["values"]) + [r["total"]] for r in h["rows"]]
    title = f"집계값: {VALUE_NAMES.get(P.get('value'), '')} · 행: {DIM_NAMES.get(P.get('row'), '')} · 열: {DIM_NAMES.get(P.get('col'), '')}"
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
        wb = Workbook(); ws = wb.active; ws.title = "집계표"
        hf = PatternFill("solid", fgColor="1E4632"); hfont = Font(color="FFFFFF", bold=True, size=10)
        sf = PatternFill("solid", fgColor="E4ECE6")
        ws.append([cond]); ws["A1"].font = Font(bold=True, size=11)
        ws.append([title]); ws["A2"].font = Font(size=10, color="58695F")
        ws.append([])

        def table(hd, rows, ft=None):
            ws.append(hd)
            for c in ws[ws.max_row]:
                c.fill = hf; c.font = hfont; c.alignment = Alignment(horizontal="center")
            for r in rows:
                ws.append(r)
            if ft:
                ws.append(ft)
                for c in ws[ws.max_row]:
                    c.fill = sf; c.font = Font(bold=True, size=10)
        table(head, body, foot)
        ws.append([]); ws.append(["카메라 위치별 영상 수 (빈영상 · 미동정 상위 분류군 제외)"]); ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
        table(hhead, hbody)
        ws.column_dimensions["A"].width = 16
        buf = io.BytesIO(); wb.save(buf)
        return buf.getvalue(), ".xlsx"
    except ImportError:
        out = io.StringIO(); w = csv.writer(out)
        w.writerow([cond]); w.writerow([title]); w.writerow([])
        w.writerow(head); w.writerows(body); w.writerow(foot); w.writerow([])
        w.writerow(["카메라 위치별 영상 수 (빈영상 · 미동정 상위 분류군 제외)"]); w.writerow(hhead); w.writerows(hbody)
        return out.getvalue().encode("utf-8-sig"), ".csv"
