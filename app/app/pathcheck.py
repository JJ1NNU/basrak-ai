"""S4: 한글 · 띄어쓰기 경로 자가점검 — 「한글 경로에서 영상이 안 열리는 일은 절대 없어야 한다」(기술참고 §7).

quick(dir): run.py 시작 점검 7번째 — 작업 폴더 안 「한글 경로 점검 임시」 폴더에서 영상 · 사진을 쓰고 열어 본다.
            (촬영일시 읽기 · 프레임 읽기 · 사진 열기 · 썸네일 쓰기 · 깨끗한 프레임 쓰기 · 해시 복사)
tools/check_korean_path.py 가 이것에 더해 업로드 전 과정(폴더 → 03-1 → 04 → 전송 · 정리 · 판독 · 썸네일)을 돈다.
시험 영상은 여기 안에 담아 둔다(2.5KB MP4, 촬영 시각 2026-09-14 06:32:10) — 외부 실행 파일(ffmpeg) 없이.
"""
import base64
import shutil
from pathlib import Path

SAMPLE_SHOT = "2026-09-14T06:32:10"
SAMPLE_MP4 = base64.b64decode(
    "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")
DIR_NAME = "한글 경로 점검 임시"
CAM_NAME = "평두메 1"


def make_samples(folder: Path):
    """folder(한글 · 띄어쓰기 포함)에 시험 영상 1 · 사진 1 을 만든다 → (영상, 사진)"""
    folder.mkdir(parents=True, exist_ok=True)
    v = folder / "IMG_0001 시험.MP4"
    v.write_bytes(SAMPLE_MP4)
    p = folder / "IMG_0002 시험.JPG"
    from PIL import Image
    im = Image.new("RGB", (320, 180), (80, 120, 60))
    ex = Image.Exif()
    ex[306] = "2026:09:14 07:10:00"
    ex[36867] = "2026:09:14 07:10:00"
    im.save(str(p), "JPEG", exif=ex.tobytes())
    return v, p


def _run(results, name, fn):
    try:
        ok, detail = fn()
    except Exception as e:                       # 점검은 끝까지 돈다
        ok, detail = False, f"{type(e).__name__}: {e}"
    results.append((name, bool(ok), detail))
    return ok


def checks(folder: Path, out_dir: Path = None) -> list:
    """folder 에 시험 영상 · 사진을 만들고 새 코드가 파일을 여는 곳을 하나씩 — [(항목, 성공, 설명)].
    쓰는 결과(프레임 · 썸네일 · 복사본)는 out_dir(기본: 옆의 「점검 결과 파일」)에 — 원본 폴더는 영상 · 사진만"""
    from . import mediameta, pipeline
    res = []
    v, p = make_samples(folder)
    out_dir = Path(out_dir) if out_dir else folder.parent / "점검 결과 파일"
    _run(res, "영상 촬영일시", lambda: (mediameta.read_shot(v)["shot_at"] == SAMPLE_SHOT,
                                   mediameta.read_shot(v)["shot_at"]))
    _run(res, "사진 촬영일시", lambda: (mediameta.read_shot(p)["shot_src"] == "exif", mediameta.read_shot(p)["shot_at"]))

    def frames():
        fr, wh = pipeline.read_frames(v, 1, max_frames=2)
        return len(fr) > 0, f"{len(fr)}장 {wh}"
    _run(res, "영상 프레임 읽기", frames)
    _run(res, "사진 열기", lambda: (pipeline.read_image(p) is not None, "imdecode"))

    def grab():
        from .thumbs import _grab, _write_jpg
        bgr = _grab(v, 0, 1)
        if bgr is None:
            return False, "프레임 없음"
        out = out_dir / "깨끗한 프레임" / "f000_C.jpg"
        ok = _write_jpg(out, bgr)
        return ok and out.exists() and pipeline.read_image(out) is not None, "imencode → tofile"
    _run(res, "깨끗한 프레임 쓰기", grab)

    def thumb():
        from PIL import Image
        out = out_dir / "썸네일" / "t 1.webp"
        out.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (320, 180)).save(str(out), "WEBP", quality=70)
        with Image.open(str(out)) as im:
            return im.size == (320, 180), "WebP"
    _run(res, "썸네일 쓰기", thumb)

    def copy_hash():
        from .uploads import _copy_hash
        dst = out_dir / "저장소 복사" / v.name
        h = _copy_hash(v, dst)
        return dst.exists() and dst.stat().st_size == v.stat().st_size and len(h) == 40, "blake2b 복사"
    _run(res, "복사 · 해시", copy_hash)
    return res


def quick(base: Path) -> list:
    """run.py 시작 점검 — base(작업 폴더) 안에 임시 폴더를 만들고 점검한 뒤 지운다"""
    folder = Path(base) / DIR_NAME / CAM_NAME
    try:
        return checks(folder)
    finally:
        shutil.rmtree(Path(base) / DIR_NAME, ignore_errors=True)


FIXES = [
    "작업 폴더(config.yaml 의 base_dir)를 영문 · 띄어쓰기 없는 경로(예: C:/camtrap)로 옮기면 확실합니다",
    "영상은 윈도우 짧은 경로(8.3) · 영문 임시 폴더(C:/camtrap_tmp) 복사로 자동으로 다시 시도합니다",
    "자세한 점검: python tools/check_korean_path.py",
]
