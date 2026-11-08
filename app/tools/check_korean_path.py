"""한글 · 띄어쓰기 경로 점검 (S4) — 윈도우 PC 에서 직접 돌려 확인한다.

    python tools/check_korean_path.py                       임시 폴더 아래 「캠트랩 점검 한글 경로」에서
    python tools/check_korean_path.py --base "C:\\임시\\캠트랩 작업"   지정한 폴더(없으면 만들고, 끝나면 지움)
    python tools/check_korean_path.py --keep                 끝난 뒤 폴더를 남긴다(결과 파일 확인용)

한글 · 띄어쓰기가 들어간 작업 폴더(DB · 프레임 · 썸네일 · 앱 저장소)와 원본 폴더에서
① 영상 · 사진 열기 · 촬영일시 · 썸네일 · 깨끗한 프레임 · 복사/해시(run.py 시작 점검과 같은 항목)
② 업로드 전 과정 — 폴더 파싱 · 카메라 매칭 · 설치 기간 · 날짜 점검 · 전송 · 정리 · 판독(모의) · 썸네일
을 차례로 해 본다. 외부 실행 파일 없이(시험 영상은 app/pathcheck.py 안에 담겨 있음). 운영 DB 는 건드리지 않는다.
"""
import argparse
import os
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARK = ".camtrap_pathcheck"


def main():
    ap = argparse.ArgumentParser(description="한글 경로 점검")
    ap.add_argument("--base", help="점검할 폴더(한글 · 띄어쓰기 포함 권장)")
    ap.add_argument("--keep", action="store_true", help="끝난 뒤 폴더를 지우지 않는다")
    args = ap.parse_args()
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    base = Path(args.base) if args.base else Path(tempfile.gettempdir()) / "캠트랩 점검 한글 경로"
    made = not base.exists()
    if base.exists() and any(base.iterdir()) and not (base / MARK).exists():
        base = base / "캠트랩 점검 한글 경로"           # 사용자 폴더 안을 어지르지 않게 한 칸 아래
        made = True
    base.mkdir(parents=True, exist_ok=True)
    (base / MARK).write_text("이 폴더는 한글 경로 점검용입니다. 지워도 됩니다.", encoding="utf-8")
    work = base / "작업 폴더"
    cfgp = base / "설정 config.yaml"
    cfgp.write_text(
        'env_name: "한글 경로 점검"\nbase_dir: "."\npaths:\n  work_dir: "작업 폴더"\n  video_root: "원본 영상"\n'
        '  models_dir: "모델"\n  initial_model_path: "."\n  initial_model_name: "점검"\n  initial_model_version: "v0"\n'
        'server:\n  host: "127.0.0.1"\n  port: 18765\n  mock_pipeline: true\n  default_frame_mode: all\n'
        'pipeline:\n  fps_sample: 1\n  mock_max_frames: 3\npolicy:\n  upload_restrict_roots: false\n',
        encoding="utf-8")
    os.environ["CAMTRAP_CONFIG"] = str(cfgp)
    sys.path.insert(0, str(ROOT))

    print(f"\n한글 경로 점검 — {platform.platform()} · Python {platform.python_version()}")
    try:
        import cv2
        print(f"OpenCV {cv2.__version__}")
    except ImportError:
        print("OpenCV 없음 — 영상 항목은 실패로 나옵니다")
    print(f"점검 폴더: {base}\n")

    from app import pathcheck
    results = []
    src = base / "원본 영상" / "0914 수거" / pathcheck.CAM_NAME
    results += [("[파일] " + n, ok, d) for n, ok, d in pathcheck.checks(src, base / "점검 결과 파일")]
    results += [("[업로드] " + n, ok, d) for n, ok, d in upload_flow(base / "원본 영상", work)]

    w = max(len(n) for n, _, _ in results) + 2
    for n, ok, d in results:
        print(f"  {'통과' if ok else '실패'}  {n:<{w}} {d}")
    bad = [n for n, ok, _ in results if not ok]
    print()
    if bad:
        print(f"실패 {len(bad)}건 — 아래로 대응하세요")
        for f in pathcheck.FIXES:
            print("  - " + f)
    else:
        print(f"모두 통과 ({len(results)}항목)")
    if not args.keep and made:
        time.sleep(0.5)
        shutil.rmtree(base, ignore_errors=True)
    elif args.keep:
        print(f"폴더를 남겨 두었습니다: {base}")
    return 1 if bad else 0


def upload_flow(src_root: Path, work: Path) -> list:
    """폴더 업로드 전 과정(모의 판독) — [(항목, 성공, 설명)]"""
    res = []

    def add(name, ok, detail=""):
        res.append((name, bool(ok), detail))
        return ok
    try:
        from app.db import init_db, now
        from app import uploads as U
        conn = init_db(seed=True)
        conn.execute("INSERT OR IGNORE INTO site_master(folder_name, site_code, updated_at) VALUES('평두메1','MD-0',?)",
                     (now(),))
        conn.commit()
        add("DB 만들기", (work / "camtrap.db").exists(), "작업 폴더/camtrap.db")
        uid = U.create_upload(conn, src_root, 1)
        f = conn.execute("SELECT * FROM upload_folders WHERE upload_id=?", (uid,)).fetchone()
        n = conn.execute("SELECT COUNT(*) c, SUM(shot_at0 IS NOT NULL) s FROM upload_files WHERE upload_id=?",
                         (uid,)).fetchone()
        add("폴더 파싱 · 카메라 매칭", f is not None and f["camera_id"] is not None,
            f"「{f['folder_name'] if f else '?'}」 → 평두메1")
        add("업로드 전 촬영 시각 읽기", n["c"] == 2 and n["s"] == 2, f"{n['s']}/{n['c']}편")
        U.set_deploy(conn, uid, f["id"], "2026-09-13", "2026-09-15")
        U.confirm_deploy(conn, uid, 1)
        U.set_folder(conn, f["id"], 1, confirm=True)
        U.start(conn, uid, 1)
        st = None
        for _ in range(240):
            st = conn.execute("SELECT status, message FROM uploads WHERE id=?", (uid,)).fetchone()
            if st["status"] in ("done", "error", "stopped"):
                break
            time.sleep(0.5)
        add("전송 · 정리 · 판독(모의)", st and st["status"] == "done", f"{st['status'] if st else '?'} {st['message'] or ''}")
        vids = conn.execute("SELECT * FROM videos WHERE upload_id=?", (uid,)).fetchall()
        ok_files = [v for v in vids if v["src_path"] and Path(v["src_path"]).exists()]
        add("앱 저장소 복사본", len(ok_files) == 2, f"{len(ok_files)}/2 — media/평두메1/20260914/")
        add("판독 결과 촬영일시", {v["shot_at"] for v in vids} == {"2026-09-14T06:32:10", "2026-09-14T07:10:00"},
            ", ".join(sorted(v["shot_at"] or "-" for v in vids)))
        th = conn.execute("SELECT t.path FROM video_thumbs t JOIN videos v ON v.id=t.video_id WHERE v.upload_id=?",
                          (uid,)).fetchall()
        from app.config import cfg
        ok_th = [t for t in th if (cfg.frames_dir / t["path"]).exists()]
        add("썸네일(WebP)", len(ok_th) >= 2, f"{len(ok_th)}장")
        vid = vids[0]["id"] if vids else None
        if vid:
            from app.thumbs import clean_frame
            v = conn.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
            cf = clean_frame(conn, v, 0)
            add("깨끗한 프레임", cf is not None and cf[2].exists(), "베스트 컷 · 학습 후보")
        conn.close()
    except Exception as e:
        import traceback
        traceback.print_exc()
        add("업로드 흐름", False, f"{type(e).__name__}: {e}")
    return res


if __name__ == "__main__":
    sys.exit(main())
