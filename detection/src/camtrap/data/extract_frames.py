"""영상 → 프레임 추출. 두 가지 모드가 있고 용도가 완전히 다르다.

┌─ mode=gt_grid  (학습·평가용) ─────────────────────────────────────────────┐
│ 1 fps × 영상 전 구간. 골드셋 GT가 이 격자로 만들어져 있으므로 동일하게 뽑는다. │
│ 출력 파일명: {clip}_{k:04d}.jpg   (k=1 → t=0초, k=2 → t=1초, ...)          │
│ 대상: video_index.csv 의 클립(=GT가 있는 영상)만.                          │
└──────────────────────────────────────────────────────────────────────────┘
┌─ mode=policy  (운영 추론용) ──────────────────────────────────────────────┐
│ 확정 규칙: 0~3초 5 fps + 3초 이후 끝까지 1 fps. 전 구간 커버.               │
│ 출력 파일명: {clip}_t{ms:07d}.jpg  (ms = 밀리초 타임스탬프)                 │
│ 대상: labels_all_모름제외.csv 의 전체 1,931편.                             │
│ ⚠️ 5fps 구간 프레임에는 GT가 없다. **학습에 절대 넣지 않는다.**             │
│    라벨 없는 프레임을 학습에 넣으면 그 안의 동물이 배경으로 학습된다.        │
└──────────────────────────────────────────────────────────────────────────┘

사용:
    python -m camtrap.data.extract_frames --config <cfg> --mode gt_grid
    python -m camtrap.data.extract_frames --config <cfg> --mode gt_grid --limit 5   # 먼저 5편만
    python -m camtrap.data.extract_frames --config <cfg> --mode policy --sites 평두메2

⚠️ CPU 작업이다. Colab GPU 세션을 여기에 쓰면 GPU 시간을 낭비한다.
   가능하면 로컬 PC나 UBAI cpu1/cpu2 파티션에서 돌리고 결과 tar만 Drive에 올린다.
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
from pathlib import Path

from camtrap.utils.common import load_config, resolve


# --------------------------------------------------------------------------- #
def have_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def probe_duration(path: Path) -> float:
    """영상 길이(초). ffprobe 우선, 실패하면 OpenCV."""
    if shutil.which("ffprobe"):
        try:
            out = subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                text=True, stderr=subprocess.DEVNULL).strip()
            return float(out)
        except Exception:
            pass
    import cv2
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    return n / fps if fps > 0 else 0.0


def extract_grid(video: Path, out_dir: Path, clip: str, fps: float, quality: int) -> int:
    """1 fps 전 구간 추출 → {clip}_0001.jpg, 0002, ...

    ffmpeg `-vf fps=N` 은 t=0 부터 균등 샘플링하고 출력 번호는 1부터 시작한다.
    따라서 파일 k번 = t=(k-1)/N 초. 이것이 격자 규칙의 정의다.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    if have_ffmpeg():
        pattern = str(out_dir / f"{clip}_%04d.jpg")
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(video),
             "-vf", f"fps={fps}", "-q:v", str(max(2, 31 - quality // 4)), pattern],
            check=True)
    else:  # OpenCV 폴백 (느리지만 결과는 동일한 격자)
        import cv2
        cap = cv2.VideoCapture(str(video))
        src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        want = {int(round(t * src_fps)) for t in
                [i / fps for i in range(int(total / src_fps * fps) + 1)]}
        k = 0
        for fi in range(total):
            ok, frame = cap.read()
            if not ok:
                break
            if fi in want:
                k += 1
                cv2.imwrite(str(out_dir / f"{clip}_{k:04d}.jpg"), frame,
                            [cv2.IMWRITE_JPEG_QUALITY, quality])
        cap.release()
    return len(list(out_dir.glob(f"{clip}_*.jpg")))


def extract_policy(video: Path, out_dir: Path, clip: str, head_s: float,
                   head_fps: float, tail_fps: float, quality: int) -> int:
    """0~head_s 는 head_fps, 이후 끝까지 tail_fps. 파일명은 밀리초 타임스탬프."""
    import cv2
    out_dir.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(video))
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    dur = total / src_fps

    times, t = [], 0.0
    while t < dur:
        times.append(t)
        t += 1.0 / (head_fps if t < head_s else tail_fps)
    want = {int(round(x * src_fps)): x for x in times}

    n = 0
    for fi in range(total):
        ok, frame = cap.read()
        if not ok:
            break
        if fi in want:
            ms = int(round(want[fi] * 1000))
            cv2.imwrite(str(out_dir / f"{clip}_t{ms:07d}.jpg"), frame,
                        [cv2.IMWRITE_JPEG_QUALITY, quality])
            n += 1
    cap.release()
    return n


# --------------------------------------------------------------------------- #
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--mode", choices=["gt_grid", "policy", "eval_negatives", "manifest"],
                    default="gt_grid")
    ap.add_argument("--categories", nargs="*", default=[],
                    help="mode=manifest 전용. 예: --categories 고라니_노루 중형포유류 멧돼지")
    ap.add_argument("--is-animal", default=None, choices=["0", "1"],
                    help="mode=manifest 전용. 0=빈영상만, 1=동물영상만")
    ap.add_argument("--limit", type=int, default=0, help="테스트용 영상 수 제한")
    ap.add_argument("--sites", nargs="*", default=[], help="특정 사이트만")
    ap.add_argument("--jpeg-quality", type=int, default=95)
    ap.add_argument("--overwrite", action="store_true")
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    P, S, D = cfg["paths"], cfg["data"]["sampling"], cfg["data"]
    droot = P["data_root"]

    # 영상 경로 매니페스트: clip == File_Name(확장자 제외). 169/169 매칭 확인됨.
    manifest, _dups = {}, []
    with resolve(droot, P["manifest_csv"]).open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            k = r["File_Name"].rsplit(".", 1)[0]
            if k in manifest:
                # ⚠️ 매니페스트 전체에서 파일명이 유일하지 않다.
                #    실측: 05290026_0 이 평두메3·4 양쪽에 존재(둘 다 빈영상).
                #    격자 인덱스가 clip 이름만으로 만들어지므로 뒤엣것은 건너뛴다.
                _dups.append((k, manifest[k]["Folder"], r["Folder"]))
                continue
            manifest[k] = r
    if _dups:
        print(f"⚠️ 파일명 중복 {len(_dups)}건 → 뒤엣것 제외: "
              + ", ".join(f"{k}({a}/{b})" for k, a, b in _dups[:3]))

    if args.mode == "gt_grid":
        # GT가 있는 클립만. boxes_csv 등 제외된 소스는 건너뛴다.
        keep_src = {k for k, v in D["sources"].items() if v}
        with resolve(droot, P["video_index"]).open(encoding="utf-8-sig") as f:
            targets = [(r["clip"], r) for r in csv.DictReader(f)
                       if r["source"] in keep_src]
        out_root = resolve(droot, P["frames_dir"])
    elif args.mode == "eval_negatives":
        # ★ 매니페스트 is_animal=0 (동물 없음) 영상.
        #   박스 GT는 없지만 **영상 단위 정답은 있다** → 빈영상 필터링 성능 측정용.
        #   출력 경로·파일명 규칙은 gt_grid 와 동일해서 evaluate가 같은 인덱스로 찾는다.
        #   ⚠️ 반드시 --sites 로 **테스트 사이트만** 지정할 것. 학습 사이트 배경을
        #      평가에 섞으면 사이트 홀드아웃이 깨진다.
        if not args.sites:
            print("⚠️ --sites 를 지정하지 않았습니다. 전 사이트의 빈영상을 뽑습니다.\n"
                  "   평가에 쓸 것이라면 테스트 사이트만 지정하세요 (예: --sites 평두메2)")
        targets = [(c, {"site": r["Folder"]}) for c, r in manifest.items()
                   if r.get("is_animal") == "0"]
        out_root = resolve(droot, P["frames_dir"])
    elif args.mode == "manifest":
        # ★ 매니페스트에서 조건에 맞는 영상을 골라 1fps 전구간 추출한다.
        #   용도 ① 어노테이션 작업용 프레임 (예: 포유류 64편)
        #        ② 학습용 hard negative (예: 빈영상 985편 전량)
        #   출력 경로·파일명은 gt_grid 와 동일하므로 prepare/evaluate 가 그대로 찾는다.
        targets = []
        for c, r in manifest.items():
            if args.categories and r["Category"] not in args.categories:
                continue
            if args.is_animal is not None and r["is_animal"] != args.is_animal:
                continue
            targets.append((c, {"site": r["Folder"]}))
        out_root = resolve(droot, P["frames_dir"])
    else:
        targets = [(c, {"site": r["Folder"]}) for c, r in manifest.items()]
        out_root = resolve(droot, P["frames_policy_dir"])

    if args.sites:
        targets = [(c, r) for c, r in targets
                   if (r.get("site") or manifest.get(c, {}).get("Folder")) in args.sites]
    if args.limit:
        targets = targets[: args.limit]

    vroot = resolve(droot, P["videos_dir"])
    print(f"모드={args.mode} / 대상 {len(targets)}편 / 출력 {out_root}")
    print(f"ffmpeg: {'사용' if have_ffmpeg() else '없음 → OpenCV 폴백(느림)'}")

    report, n_ok, n_skip, n_frame = [], 0, 0, 0
    for i, (clip, meta) in enumerate(targets, 1):
        m = manifest.get(clip)
        if m is None:
            print(f"  ⚠️ 매니페스트에 없음: {clip}")
            n_skip += 1
            continue
        video = vroot / m["rel_path"]
        if not video.exists():
            n_skip += 1
            report.append({"clip": clip, "status": "video_missing",
                           "path": str(video), "n_frames": 0})
            continue

        out_dir = out_root / m["Folder"] / clip
        if out_dir.exists() and not args.overwrite:
            n = len(list(out_dir.glob("*.jpg")))
            n_ok += 1
            n_frame += n
            report.append({"clip": clip, "status": "cached", "n_frames": n,
                           "site": m["Folder"], "duration_s": None})
            continue

        dur = probe_duration(video)
        try:
            if args.mode in ("gt_grid", "eval_negatives", "manifest"):
                n = extract_grid(video, out_dir, clip, S["grid_fps"], args.jpeg_quality)
            else:
                n = extract_policy(video, out_dir, clip, S["head_seconds"],
                                   S["head_fps"], S["tail_fps"], args.jpeg_quality)
        except Exception as e:
            n_skip += 1
            report.append({"clip": clip, "status": f"error: {e}", "n_frames": 0})
            continue

        n_ok += 1
        n_frame += n
        report.append({"clip": clip, "status": "ok", "n_frames": n,
                       "site": m["Folder"], "duration_s": round(dur, 2)})
        if i % 25 == 0:
            print(f"  {i}/{len(targets)}  프레임 누적 {n_frame}")

    out_root.mkdir(parents=True, exist_ok=True)
    rep_path = out_root / f"extract_report_{args.mode}.json"
    rep_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\n완료: 성공 {n_ok} / 실패·누락 {n_skip} / 프레임 {n_frame} "
          f"(편당 평균 {n_frame / max(1, n_ok):.1f})")
    print(f"리포트: {rep_path}")
    if args.mode == "gt_grid":
        print("\n★ 다음 단계: scripts/offset_check.py 로 GT 박스가 프레임에 "
              "제대로 얹히는지 **눈으로** 확인하세요.\n"
              "  정렬이 1초 밀리면 학습이 조용히 망가집니다.")


if __name__ == "__main__":
    main()
