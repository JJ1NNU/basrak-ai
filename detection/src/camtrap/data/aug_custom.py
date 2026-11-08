"""도메인 특화 커스텀 증강.

ultralytics 기본 증강으로는 커버되지 않는 세 가지를 추가한다.

  night_sim    야간 IR 시뮬레이션. 야간 실데이터가 476장(10.9%)뿐이라
               day_night.mode=unified 로 간 것에 대한 보상책이다.
               grayscale 3채널 + 감마 저하 + 가우시안 노이즈 + IR 비네팅.
  motion_blur  빠르게 스쳐가는 조류 대응.
  zoom_in      ★ 객체를 확대 — 크기 사전확률이 소형으로 밀린 것을 되돌린다 (2026-08-05)
  border_crop  테두리 잘림 객체를 명시적으로 생성 (난제 5).

적용 방식
  ultralytics 학습 루프에 콜백으로 끼우기보다, **데이터셋 빌드 시점에
  오프라인 증강본을 추가로 굽는** 방식이 Colab에서 훨씬 안정적이다.
  (ultralytics 내부 파이프라인은 버전마다 훅 지점이 달라진다 — 규칙 8)

    python -m camtrap.data.aug_custom --config <cfg> --set run.fold=fold_A

  → dataset/<exp>_<fold>/images/train 에 `__aug{n}` 접미사 사본을 추가하고
    라벨은 기하 변환에 맞춰 갱신한다. val/test 는 절대 건드리지 않는다.

⚠️ 좌표를 바꾸는 증강(border_crop)은 라벨도 함께 바꾼다. 색/노이즈 증강은 라벨 불변.
⚠️ 오프라인 증강은 학습 데이터를 물리적으로 늘린다. epoch당 시간이 늘어난다.
"""
from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from camtrap.utils.common import load_config


# --------------------------------------------------------------------------- #
def night_sim(img: np.ndarray, rng: random.Random, gamma_rng, sigma_rng, vig: float):
    """주간 프레임을 야간 IR처럼 보이게 만든다. 라벨 불변."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    out = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR).astype(np.float32) / 255.0
    gamma = rng.uniform(*gamma_rng)
    out = np.power(out, gamma)                                   # 어둡게
    sigma = rng.uniform(*sigma_rng) / 255.0
    out = out + np.random.normal(0, sigma, out.shape)            # 센서 노이즈
    h, w = out.shape[:2]                                         # IR 조명 비네팅
    yy, xx = np.mgrid[0:h, 0:w]
    r = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2)
    out *= (1 - vig * np.clip(r, 0, 1))[..., None]
    return np.clip(out * 255, 0, 255).astype(np.uint8)


def motion_blur(img: np.ndarray, rng: random.Random, ksize_rng):
    """방향성 모션 블러. 라벨 불변."""
    k = rng.randrange(ksize_rng[0] | 1, ksize_rng[1] | 1 + 1, 2)
    kern = np.zeros((k, k), np.float32)
    kern[k // 2, :] = 1.0 / k
    ang = rng.uniform(0, 180)
    M = cv2.getRotationMatrix2D((k / 2 - 0.5, k / 2 - 0.5), ang, 1.0)
    kern = cv2.warpAffine(kern, M, (k, k))
    kern /= kern.sum() + 1e-9
    return cv2.filter2D(img, -1, kern)


def zoom_in(img: np.ndarray, labels: list[list[float]], rng: random.Random, frac_rng):
    """객체를 포함한 영역을 잘라 원래 크기로 **확대**한다. 라벨 갱신 필요.

    왜 필요한가: 학습 데이터가 오리(작은 객체) 일색이라 모델이 "동물은 작다"를 사전확률로
    내면화했다(2026-08-05 실측: 192+px recall 0.977 → 0.619, 포유류 머리/몸통 분할).
    대형 객체 GT가 0편이라 실데이터로는 못 배우므로, 확대 증강으로 크기 분포를 넓힌다.
    mosaic·scale 이 축소 방향만 공급했던 것에 대한 대칭 보정이다.
    """
    if not labels:
        return None, None
    h, w = img.shape[:2]
    f = rng.uniform(*frac_rng)
    cw, ch = int(w * f), int(h * f)
    # 무작위 박스 하나를 반드시 포함하도록 크롭 중심을 잡는다
    c = labels[rng.randrange(len(labels))]
    cx, cy = c[1] * w, c[2] * h
    x0 = int(min(max(0, cx - cw / 2), w - cw))
    y0 = int(min(max(0, cy - ch / 2), h - ch))
    x1, y1 = x0 + cw, y0 + ch
    crop = cv2.resize(img[y0:y1, x0:x1], (w, h))     # 원래 크기로 확대 → 객체가 1/f 배
    out = []
    for cls, bx, by, bw, bh in labels:
        ax0, ay0 = (bx - bw / 2) * w, (by - bh / 2) * h
        ax1, ay1 = (bx + bw / 2) * w, (by + bh / 2) * h
        nx0, ny0 = max(ax0, x0) - x0, max(ay0, y0) - y0
        nx1, ny1 = min(ax1, x1) - x0, min(ay1, y1) - y0
        if nx1 - nx0 <= 2 or ny1 - ny0 <= 2:
            continue
        if (nx1 - nx0) * (ny1 - ny0) < 0.35 * (ax1 - ax0) * (ay1 - ay0):
            continue                                  # 많이 잘린 조각은 버린다
        out.append([cls, ((nx0 + nx1) / 2) / cw, ((ny0 + ny1) / 2) / ch,
                    (nx1 - nx0) / cw, (ny1 - ny0) / ch])
    return (crop, out) if out else (None, None)


def border_crop(img: np.ndarray, labels: list[list[float]], rng: random.Random,
                max_frac: float):
    """한쪽 가장자리를 잘라내 '테두리에서 잘린 객체'를 만든다. 라벨 갱신 필요."""
    h, w = img.shape[:2]
    side = rng.choice(["l", "r", "t", "b"])
    f = rng.uniform(0.05, max_frac)
    x0, y0, x1, y1 = 0, 0, w, h
    if side == "l": x0 = int(w * f)
    elif side == "r": x1 = w - int(w * f)
    elif side == "t": y0 = int(h * f)
    else: y1 = h - int(h * f)
    crop = img[y0:y1, x0:x1]
    ch, cw = crop.shape[:2]

    out = []
    for c, cx, cy, bw, bh in labels:
        ax0, ay0 = (cx - bw / 2) * w, (cy - bh / 2) * h          # 절대좌표
        ax1, ay1 = (cx + bw / 2) * w, (cy + bh / 2) * h
        nx0, ny0 = max(ax0, x0) - x0, max(ay0, y0) - y0          # 크롭 기준으로
        nx1, ny1 = min(ax1, x1) - x0, min(ay1, y1) - y0
        if nx1 - nx0 <= 2 or ny1 - ny0 <= 2:
            continue                                             # 완전히 잘려나간 객체는 제거
        # 원본 면적의 20% 미만만 남으면 학습에 해로운 조각 → 제거
        if (nx1 - nx0) * (ny1 - ny0) < 0.2 * (ax1 - ax0) * (ay1 - ay0):
            continue
        out.append([c, ((nx0 + nx1) / 2) / cw, ((ny0 + ny1) / 2) / ch,
                    (nx1 - nx0) / cw, (ny1 - ny0) / ch])
    return crop, out


# --------------------------------------------------------------------------- #
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--split", default="train", choices=["train"],
                    help="val/test 증강은 금지되어 있다")
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    A, R = cfg["augment"], cfg["run"]
    ds = Path(cfg["paths"]["scratch"]) / "dataset" / f"{R['name']}_{R['fold']}"
    idir, ldir = ds / "images" / args.split, ds / "labels" / args.split
    if not idir.exists():
        raise SystemExit(f"{idir} 없음 → camtrap.data.prepare 먼저 실행")

    rng = random.Random(R["seed"])
    np.random.seed(R["seed"])
    srcs = sorted(p for p in idir.iterdir() if p.suffix == ".jpg" and "__aug" not in p.name)
    print(f"원본 {len(srcs)}장 대상 커스텀 증강")

    made = {"night_sim": 0, "motion_blur": 0, "zoom_in": 0, "border_crop": 0}
    for p in srcs:
        lab = ldir / (p.stem + ".txt")
        txt = lab.read_text(encoding="utf-8").strip()
        labels = [[float(x) for x in ln.split()] for ln in txt.split("\n") if ln]
        img = None

        for kind, fn in (
            ("night_sim", lambda im: night_sim(im, rng, A["night_sim"]["gamma"],
                                               A["night_sim"]["noise_sigma"],
                                               A["night_sim"]["vignette"])),
            ("motion_blur", lambda im: motion_blur(im, rng, A["motion_blur"]["ksize"])),
        ):
            c = A.get(kind, {})
            if not c.get("enabled") or rng.random() >= c.get("p", 0):
                continue
            if img is None:
                img = cv2.imread(str(p))
                if img is None:
                    break
            out = fn(img)
            cv2.imwrite(str(idir / f"{p.stem}__aug_{kind}.jpg"), out,
                        [cv2.IMWRITE_JPEG_QUALITY, 92])
            (ldir / f"{p.stem}__aug_{kind}.txt").write_text(txt, encoding="utf-8")
            made[kind] += 1

        c = A.get("zoom_in", {})
        if c.get("enabled") and labels and rng.random() < c.get("p", 0):
            if img is None:
                img = cv2.imread(str(p))
            if img is not None:
                crop, nl = zoom_in(img, labels, rng, c.get("crop_frac", [0.4, 0.7]))
                if nl:
                    cv2.imwrite(str(idir / f"{p.stem}__aug_zoom.jpg"), crop,
                                [cv2.IMWRITE_JPEG_QUALITY, 92])
                    (ldir / f"{p.stem}__aug_zoom.txt").write_text(
                        "\n".join(" ".join(f"{v:.6f}" if i else str(int(v))
                                           for i, v in enumerate(r)) for r in nl),
                        encoding="utf-8")
                    made["zoom_in"] += 1

        c = A.get("border_crop", {})
        if c.get("enabled") and labels and rng.random() < c.get("p", 0):
            if img is None:
                img = cv2.imread(str(p))
            if img is not None:
                crop, nl = border_crop(img, labels, rng, c.get("max_frac", 0.25))
                if nl:  # 박스가 전부 사라지면 만들지 않는다(빈 이미지 과다 방지)
                    cv2.imwrite(str(idir / f"{p.stem}__aug_border.jpg"), crop,
                                [cv2.IMWRITE_JPEG_QUALITY, 92])
                    (ldir / f"{p.stem}__aug_border.txt").write_text(
                        "\n".join(" ".join(f"{v:.6f}" if i else str(int(v))
                                           for i, v in enumerate(r)) for r in nl),
                        encoding="utf-8")
                    made["border_crop"] += 1

    total = len(list(idir.glob("*.jpg")))
    print(f"생성: {made}  →  train 총 {total}장")


if __name__ == "__main__":
    main()
