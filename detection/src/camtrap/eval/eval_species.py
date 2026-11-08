"""STEP3 종 분류 평가 — **영상 단위** 채점 + 육안 검토 HTML.

박스 단위 종 GT 가 0개다(HANDOFF §3-1). 그래서:
  · 자동 채점은 **영상 단위**로만. 예측 종을 label_map 으로 매니페스트 4범주에 접어
    GT Category 와 대조한다. Macro F1·혼동행렬·주야/사이트 분해.
  · 사용자가 가장 중시하는 **빈영상 제거율**과 그 반대인 **동물 놓침(우선순위 1)** 을
    별도 표로 전면에 낸다.
  · 프레임·박스 단위는 측정 불가 → **HTML 로 눈으로 본다**(틀린 클립부터).

HTML 은 노트북에 display 하지 않는다(.ipynb 비대화 방지, HANDOFF §3-3).
report.html + thumbs/ 를 Drive 에 저장하고 브라우저로 연다.

사용:
  python -m camtrap.eval.eval_species --config <cfg> --set run.fold=fold_A
"""
from __future__ import annotations

import argparse
import base64
import html
import json
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

from camtrap.classify.base import BACKGROUND, UNKNOWN
from camtrap.label_map import MANIFEST_CATEGORIES, LabelMapper
from camtrap.utils.common import load_config, resolve

EMPTY = "동물 없음"


# --------------------------------------------------------------------------- #
# 채점
# --------------------------------------------------------------------------- #
def pred_category(clip: dict, mapper: LabelMapper) -> str:
    if clip["is_empty"]:
        return EMPTY
    sp = clip["species"]
    if sp == UNKNOWN:
        return UNKNOWN
    cat, mapped = (clip.get("canonical"), clip.get("canonical_mapped"))
    if cat and mapped:
        return cat
    c2, m2 = mapper.to_canonical(sp)
    return c2 if m2 else f"[미매핑]{sp}"


def macro_f1(y_true: list[str], y_pred: list[str], labels: list[str]) -> tuple[float, dict]:
    per = {}
    f1s = []
    for c in labels:
        tp = sum(1 for t, p in zip(y_true, y_pred) if t == c and p == c)
        fp = sum(1 for t, p in zip(y_true, y_pred) if t != c and p == c)
        fn = sum(1 for t, p in zip(y_true, y_pred) if t == c and p != c)
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        support = sum(1 for t in y_true if t == c)
        per[c] = {"precision": prec, "recall": rec, "f1": f1, "support": support,
                  "tp": tp, "fp": fp, "fn": fn}
        if support > 0:                       # 지지 0 범주는 macro 평균에서 제외
            f1s.append(f1)
    return (sum(f1s) / len(f1s) if f1s else 0.0), per


def confusion(y_true, y_pred, labels):
    idx = {c: i for i, c in enumerate(labels)}
    extra = sorted({p for p in y_pred if p not in idx})
    cols = labels + extra
    cidx = {c: i for i, c in enumerate(cols)}
    M = np.zeros((len(labels), len(cols)), int)
    for t, p in zip(y_true, y_pred):
        if t in idx:
            M[idx[t], cidx.get(p, cidx.get(p))] += 1
    return M, labels, cols


# --------------------------------------------------------------------------- #
# HTML
# --------------------------------------------------------------------------- #
def _annot_jpeg(frame_path: str, boxes: list[dict], width: int = 900,
                quality: int = 90) -> bytes | None:
    """프레임에 번호 매긴 박스를 그려 JPEG 바이트로 반환. #번호는 옆 박스 테이블과 대응."""
    img = cv2.imread(frame_path)
    if img is None:
        return None
    H, W = img.shape[:2]
    s = width / W
    img = cv2.resize(img, (width, int(H * s)), interpolation=cv2.INTER_CUBIC)
    for i, b in enumerate(boxes):
        x0, y0, x1, y1 = [int(v * s) for v in b["box"]]
        if b["is_background"]:
            color = (120, 120, 120)
        elif b["is_unknown"]:
            color = (0, 165, 255)
        else:
            color = (0, 200, 0)
        cv2.rectangle(img, (x0, y0), (x1, y1), color, 3)
        cv2.putText(img, f"#{i+1}", (x0, max(20, y0 - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2, cv2.LINE_AA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    return buf.tobytes() if ok else None


def _pick_frames(frames: list[dict], n: int) -> list[dict]:
    """클립에서 볼 프레임을 고른다. n<=0 이면 전부.
    n>0 이면 '정보량 많은' 프레임 우선(박스 수 → 최대 prob) n장, 다시 시간순 정렬.
    """
    framed = [f for f in frames if f["boxes"]]
    if n and n > 0 and len(framed) > n:
        framed = sorted(framed, key=lambda f: (len(f["boxes"]),
                        max((b.get("prob", 0) for b in f["boxes"]), default=0)),
                        reverse=True)[:n]
        framed.sort(key=lambda f: f.get("k", 0))
    return framed


def _box_table(boxes: list[dict]) -> str:
    """한 프레임의 **모든 박스**를 값과 함께 나열(전수검수용).

    배경/미학습 박스도 포함하고, 왜 그렇게 판정됐는지(sim·margin·top3 득표·최근접 이웃)를 보인다.
    """
    rows = []
    for i, b in enumerate(boxes):
        ex = b.get("extra", {}) or {}
        sim, margin = ex.get("top1_sim"), ex.get("margin")
        neigh = ex.get("neighbors", []) or []
        topk = ", ".join(f"{html.escape(str(l))}:{sc:.2f}"
                         for l, sc in (b.get("topk", []) or [])[:3])
        if b["is_background"]:
            status = "<span class='sbg'>배경</span>"
        elif b["is_unknown"]:
            status = "<span class='sunk'>미학습</span>"
        else:
            status = "<span class='sani'>동물</span>"
        note = ex.get("night_remap", "")
        simd = f"{sim:.3f}" if isinstance(sim, (int, float)) else "-"
        mard = f"{margin:.3f}" if isinstance(margin, (int, float)) else "-"
        rows.append(
            f"<tr><td>#{i+1}</td><td>{status}</td>"
            f"<td>{html.escape(str(b['label']))} {b['prob']:.2f}</td>"
            f"<td>{simd}</td><td>{mard}</td><td>{b['det_conf']:.2f}</td>"
            f"<td>{topk}</td><td class='nb'>{html.escape(', '.join(map(str, neigh[:10])))}</td>"
            f"<td>{html.escape(str(note))}</td></tr>")
    if not rows:
        return "<i>박스 없음</i>"
    return ("<table class='bx'><tr><th>#</th><th>판정</th><th>라벨(prob)</th><th>sim</th>"
            "<th>margin</th><th>det</th><th>top3(kNN득표)</th><th>최근접 이웃</th><th>비고</th></tr>"
            + "".join(rows) + "</table>")


def render_html(clips: list[dict], gt: dict, mapper: LabelMapper, metrics: dict,
                out_path: Path, max_clips: int, max_frames: int = 0,
                img_width: int = 900, jpeg_quality: int = 90, wrong_only: bool = False,
                embed_images: bool = True):
    rows = []
    for c in clips:
        g = gt.get(c["clip"], "?")
        p = pred_category(c, mapper)
        c["_gt"], c["_pred"], c["_wrong"] = g, p, (g != p and g != "?")
        rows.append(c)
    # ★ wrong_only: 예측이 GT 와 다른 클립만(영상단위 GT 라 '틀린 클립' 기준). GT 미상은 제외.
    if wrong_only:
        rows = [c for c in rows if c["_wrong"]]
    # 틀린 것 먼저, 그다음 배경 미제거(동물없음인데 종판정), 그다음 나머지
    rows.sort(key=lambda c: (not c["_wrong"], c["_pred"] == c["_gt"], c["clip"]))
    rows = rows[:max_clips]

    # 외부 파일 모드: report.html 옆 report_assets/ 에 이미지를 쓰고 <img>는 경로만 참조.
    #   → HTML 파일이 작아지고, loading=lazy 로 화면에 보일 때만 로드해 2만 장도 안 튕긴다.
    assets_dir = out_path.parent / "report_assets"
    if not embed_images:
        assets_dir.mkdir(parents=True, exist_ok=True)

    cards = []
    n_imgs = 0
    for c in rows:
        framed = _pick_frames(c["frames"], max_frames)   # max_frames<=0 이면 전부
        blocks = []
        for f in framed:
            jpg = _annot_jpeg(f["path"], f["boxes"], img_width, jpeg_quality)
            if not jpg:
                continue
            n_imgs += 1
            if embed_images:
                import base64 as _b64
                src = "data:image/jpeg;base64," + _b64.b64encode(jpg).decode()
            else:
                rel = f"report_assets/{c['clip']}_k{f.get('k',0)}.jpg"
                (out_path.parent / rel).write_bytes(jpg)
                src = rel
            dn = f.get("day_night", "")
            sat = f.get("sat_mean", "")
            dn_tag = (f" · {dn} (sat_mean={sat})" if dn else "")
            blocks.append(
                f"<div class='frame'>"
                f"<div class='fimg'><div class='fk'>k={f['k']}{html.escape(str(dn_tag))}"
                f" · 박스 {len(f['boxes'])}</div>"
                f"<img loading='lazy' src='{src}'/></div>"
                f"<div class='fbx'>{_box_table(f['boxes'])}</div>"
                f"</div>")
        vote = ", ".join(f"{html.escape(k)}:{v:.2f}" for k, v in list(c["vote"].items())[:4])
        badge = "wrong" if c["_wrong"] else "ok"
        cards.append(f"""
        <div class="card {badge}">
          <div class="hd"><b>{html.escape(c['clip'])}</b>
            <span class="gt">GT: {html.escape(str(c['_gt']))}</span>
            <span class="pd">예측: {html.escape(str(c['_pred']))}</span>
            <span class="cf">conf {c['confidence']:.2f}</span>
          </div>
          <div class="meta">박스 {c['n_boxes']} (동물 {c['n_animal_boxes']} / 배경 {c['n_background_boxes']})
             · 프레임 {c['n_frames']}(박스있는 {len(framed)}) · 득표 [{vote}] · {html.escape(c['count_note'])}</div>
          {''.join(blocks) or '<i>표시할 프레임 없음</i>'}
        </div>""")

    mode = "임베드(base64)" if embed_images else "외부파일(report_assets/)"
    print(f"[eval_species] HTML 이미지 {n_imgs}장 · {mode} · 카드 {len(cards)}편")
    if embed_images and n_imgs > 300:
        print(f"  ⚠️ 임베드 이미지가 많습니다({n_imgs}장) → 브라우저가 튕길 수 있습니다.\n"
              "     --wrong-only / html_max_frames_per_clip 축소 / "
              "html_embed_images=false(외부파일+지연로딩) 중 하나를 쓰세요.")

    # 요약 표
    mf1 = metrics["macro_f1"]
    per = metrics["per_class"]
    cm_html = _cm_table(metrics["confusion"])
    per_html = "".join(
        f"<tr><td>{html.escape(c)}</td><td>{d['support']}</td>"
        f"<td>{d['precision']:.3f}</td><td>{d['recall']:.3f}</td><td>{d['f1']:.3f}</td></tr>"
        for c, d in per.items())
    ef = metrics["empty_filter"]
    miss = metrics["missed_animals"]

    doc = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<title>STEP3 종분류 검토 — {html.escape(metrics['title'])}</title>
<style>
 body{{font-family:system-ui,'Malgun Gothic',sans-serif;margin:18px;color:#1a1a1a}}
 h2{{margin:18px 0 6px}} table{{border-collapse:collapse;margin:6px 0}}
 td,th{{border:1px solid #ccc;padding:3px 8px;font-size:13px;text-align:center}}
 .kpi{{display:flex;gap:16px;flex-wrap:wrap;margin:8px 0}}
 .kpi div{{background:#f3f4f6;border-radius:8px;padding:10px 14px;min-width:150px}}
 .kpi b{{font-size:22px;display:block}}
 .warn{{color:#b00}} .good{{color:#070}}
 .card{{border:1px solid #ddd;border-radius:8px;padding:8px;margin:8px 0}}
 .card.wrong{{border-color:#e11;background:#fff5f5}}
 .card.ok{{border-color:#cfe}}
 .hd b{{font-size:16px}} .hd span{{margin-left:12px;font-size:14px}}
 .gt{{color:#333}} .pd{{color:#06c}}
 .meta{{color:#666;font-size:13px;margin:4px 0 8px}}
 .frame{{display:flex;gap:12px;flex-wrap:wrap;align-items:flex-start;
         margin:10px 0;padding:8px;background:#fafafa;border-radius:6px}}
 .fimg img{{width:100%;max-width:900px;border-radius:4px;display:block}}
 .fimg{{flex:1 1 620px}} .fbx{{flex:1 1 460px;overflow-x:auto}}
 .fk{{font-size:12px;color:#555;margin-bottom:3px}}
 table.bx{{width:100%;font-size:12px}}
 table.bx td,table.bx th{{padding:2px 6px;text-align:left}}
 table.bx td.nb{{color:#888;font-size:11px;max-width:220px}}
 .sbg{{color:#777;font-weight:700}} .sunk{{color:#c60;font-weight:700}}
 .sani{{color:#070;font-weight:700}}
 .note{{background:#fffbe6;border:1px solid #f0d000;padding:8px 12px;border-radius:8px}}
</style></head><body>
<h1>STEP3 종분류 검토 — {html.escape(metrics['title'])}</h1>
<div class="note"><b>이 리포트가 재는 것:</b> 박스단위 종 GT 가 0개라 <b>영상 단위</b>로만
 자동채점한다. 프레임·박스 정확도는 아래 카드에서 <b>눈으로</b> 판정한다.
 예측 종은 label_map 으로 매니페스트 4범주에 접어 GT 와 비교했다.<br>
 <b>지금까지 추론된 {metrics['n_processed']}클립</b>의 캐시(clips/*.json)에서 집계했다
 {'· <b>틀린 클립만</b> 표시 중(wrong_only)' if metrics['wrong_only'] else ''}.</div>

<div class="kpi">
 <div><b>{mf1:.3f}</b>Macro F1 (영상단위)</div>
 <div><b class="{'good' if ef['rate']>=0.9 else 'warn'}">{ef['rate']:.3f}</b>
      빈영상 제거율<br><small>{ef['removed']}/{ef['total']} (GT 동물없음)</small></div>
 <div><b class="{'warn' if miss['count']>0 else 'good'}">{miss['count']}</b>
      동물 놓침<br><small>GT 동물인데 배경판정 (우선순위1)</small></div>
 <div><b>{metrics['unknown_rate']:.3f}</b>unknown 비율</div>
 <div><b>{metrics['n_processed']}</b>처리된 클립<br><small>채점가능 {metrics['n_clips']}</small></div>
 <div><b class="{'warn' if metrics['n_wrong']>0 else 'good'}">{metrics['n_wrong']}</b>
      틀린 클립<br><small>영상단위 GT≠예측</small></div>
</div>

<h2>클래스별 (영상단위)</h2>
<table><tr><th>범주</th><th>지지</th><th>precision</th><th>recall</th><th>F1</th></tr>
{per_html}</table>

<h2>혼동행렬 (행=GT, 열=예측)</h2>
{cm_html}

<h2>{'사례 검토 — 틀린 클립만' if metrics['wrong_only'] else '사례 검토 — 틀린 것부터'} (표시 {len(cards)}편 / 최대 {max_clips})</h2>
{''.join(cards)}
</body></html>"""
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def _cm_table(cm):
    M, rows, cols = cm["M"], cm["rows"], cm["cols"]
    th = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
    body = ""
    for i, r in enumerate(rows):
        tds = "".join(
            f'<td style="background:rgba(200,0,0,{min(0.6, M[i][j]/max(M[i].sum(),1))})">'
            f'{M[i][j] or ""}</td>' for j in range(len(cols)))
        body += f"<tr><th>{html.escape(r)}</th>{tds}</tr>"
    return f"<table><tr><th></th>{th}</tr>{body}</table>"


# --------------------------------------------------------------------------- #
def _load_clip_cache(out_dir: Path) -> list[dict]:
    """clips/*.json(클립 하나 끝날 때마다 저장된 캐시)에서 '지금까지 된 결과'를 읽는다.

    → 추론이 중간에 끊겨도 이 캐시로 리포트를 만들 수 있다(부분 결과 요약).
    """
    cdir = out_dir / "clips"
    out = []
    if cdir.is_dir():
        for fp in sorted(cdir.glob("*.json")):
            try:
                d = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            res = dict(d.get("result", {}))
            res["frames"] = d.get("frames", [])
            out.append(res)
    return out


def _gt_from_manifest(cfg: dict) -> dict:
    """매니페스트에서 clip→Category(영상단위 GT). gt_categories.json 없이도 채점 가능."""
    import csv
    p = resolve(Path(cfg["paths"]["data_root"]), cfg["paths"]["manifest_csv"])
    gt = {}
    if p.exists():
        with open(p, encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                fn = (row.get("File_Name") or "").strip()
                if fn:
                    gt[Path(fn).stem] = (row.get("Category") or "").strip()
    return gt


def evaluate(cfg: dict, out_dir: Path, wrong_only: bool = False) -> dict:
    # ★ 지금까지 된 결과 = clips/*.json 캐시(항상 최신). 완료본 details.json 은 폴백.
    details = _load_clip_cache(out_dir)
    if not details and (out_dir / "details.json").exists():
        details = json.loads((out_dir / "details.json").read_text(encoding="utf-8"))["clips"]
    if not details:
        raise SystemExit(
            f"결과가 없습니다: {out_dir}/clips/ 가 비어 있습니다. 먼저 pipeline.run 을 실행하세요.")
    # GT: 매니페스트 우선(부분 실행에도 동작), gt_categories.json 있으면 덮어씀
    gt = _gt_from_manifest(cfg)
    gj = out_dir / "gt_categories.json"
    if gj.exists():
        gt.update(json.loads(gj.read_text(encoding="utf-8")))
    mapper = LabelMapper(cfg)

    y_true, y_pred = [], []
    for c in details:
        g = gt.get(c["clip"])
        if not g:
            continue
        y_true.append(g)
        y_pred.append(pred_category(c, mapper))

    labels = [x for x in MANIFEST_CATEGORIES if x != UNKNOWN]
    mf1, per = macro_f1(y_true, y_pred, labels)
    M, rlab, clab = confusion(y_true, y_pred, labels)

    # 빈영상 제거율: GT '동물 없음' 중 예측도 '동물 없음'
    empty_total = sum(1 for t in y_true if t == EMPTY)
    empty_removed = sum(1 for t, p in zip(y_true, y_pred) if t == EMPTY and p == EMPTY)
    # 동물 놓침: GT 동물인데 예측 배경
    missed = [c["clip"] for c, t, p in zip(details, y_true, y_pred)
              if t != EMPTY and p == EMPTY]
    unknown_rate = sum(1 for p in y_pred if p == UNKNOWN) / max(len(y_pred), 1)

    metrics = {
        "title": f"{cfg['run']['name']}/{cfg['run']['fold']}",
        "n_clips": len(y_true), "n_processed": len(details),
        "n_wrong": sum(1 for t, p in zip(y_true, y_pred) if t != p),
        "wrong_only": wrong_only, "macro_f1": mf1, "per_class": per,
        "confusion": {"M": M, "rows": rlab, "cols": clab},
        "empty_filter": {"total": empty_total, "removed": empty_removed,
                         "rate": empty_removed / empty_total if empty_total else float("nan")},
        "missed_animals": {"count": len(missed), "clips": missed},
        "unknown_rate": unknown_rate,
    }

    # 요약 md
    lines = [f"# STEP3 종분류 채점 — {metrics['title']}", "",
             f"- 클립 {metrics['n_clips']}편 · Macro F1(영상단위) **{mf1:.3f}**",
             f"- **빈영상 제거율 {metrics['empty_filter']['rate']:.3f}** "
             f"({empty_removed}/{empty_total})  ← 사용자 최우선",
             f"- **동물 놓침 {len(missed)}편** (GT 동물인데 배경판정 — 우선순위1 위반)",
             f"- unknown 비율 {unknown_rate:.3f}", "",
             "## 클래스별", "| 범주 | 지지 | P | R | F1 |", "|---|---|---|---|---|"]
    for c, d in per.items():
        lines.append(f"| {c} | {d['support']} | {d['precision']:.3f} "
                     f"| {d['recall']:.3f} | {d['f1']:.3f} |")
    if missed:
        lines += ["", "## 놓친 동물 클립(사례 점검 필수)", ""] + \
                 [f"- {m}" for m in missed[:50]]
    (out_dir / "eval_species_summary.md").write_text("\n".join(lines), encoding="utf-8")

    # HTML
    ev = cfg.get("eval_species", {})
    render_html(details, gt, mapper, metrics, out_dir / "report.html",
                max_clips=int(ev.get("html_max_clips", 200)),
                max_frames=int(ev.get("html_max_frames_per_clip", 0)),   # 0 = 박스있는 프레임 전부
                img_width=int(ev.get("html_img_width", 900)),
                jpeg_quality=int(ev.get("html_jpeg_quality", 90)),
                wrong_only=wrong_only,
                embed_images=bool(ev.get("html_embed_images", True)))
    return metrics


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[], dest="overrides")
    ap.add_argument("--out-dir", default=None, help="pipeline 출력 폴더(기본: config 로 계산)")
    ap.add_argument("--wrong-only", action="store_true",
                    help="틀린 클립(영상단위 GT≠예측)만 HTML 에 표시")
    args = ap.parse_args()
    cfg = load_config(args.config, args.overrides)
    if args.out_dir:
        out_dir = Path(args.out_dir)
    else:
        out_dir = (Path(cfg["paths"]["output_root"]) / "pipeline" /
                   cfg["run"]["name"] / cfg["run"]["fold"])
    wrong_only = args.wrong_only or bool(cfg.get("eval_species", {}).get("wrong_only", False))
    m = evaluate(cfg, out_dir, wrong_only=wrong_only)
    print(f"[eval_species] Macro F1 {m['macro_f1']:.3f} · "
          f"빈영상 제거율 {m['empty_filter']['rate']:.3f} · "
          f"동물놓침 {m['missed_animals']['count']}")
    print(f"  요약 : {out_dir/'eval_species_summary.md'}")
    print(f"  HTML : {out_dir/'report.html'}  ← Drive 에서 브라우저로 열 것")


if __name__ == "__main__":
    main()
