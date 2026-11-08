# camtrap-detect — CNNimals STEP2 (객체 탐지)

무인센서카메라 영상 동물 검출. 단일 클래스 `animal`.
현 단계 산출물의 정식 명칭은 **"평두메2·5 조류 베이스라인"** 이다. "동물 탐지 베이스라인"이 아니다.

---

> **처음 세팅하시는 분은 [`SETUP.md`](SETUP.md) 부터 보세요.**
> 저장소 생성 → Drive 배치 → Colab 실행까지 단계별 가이드입니다.
> 이 README는 각 파일이 무엇을 하는지에 대한 레퍼런스입니다.

## 목차
1. [환경 구성을 이렇게 잡은 이유](#1-환경-구성을-이렇게-잡은-이유)
2. [폴더 구조](#2-폴더-구조)
3. [파일별 역할과 사용법](#3-파일별-역할과-사용법)
4. [전체 실행 흐름](#4-전체-실행-흐름)
5. [★ 프레임 정렬 문제 — 가장 중요한 부분](#5--프레임-정렬-문제--가장-중요한-부분)
6. [이 베이스라인이 주장할 수 없는 것](#6-이-베이스라인이-주장할-수-없는-것)
7. [문제 해결](#7-문제-해결)

---

## 1. 환경 구성을 이렇게 잡은 이유

| | Drive에만 폴더 만들기 | **GitHub + Drive (채택)** |
|---|---|---|
| 재현성 3종 ③ (git hash) | ✗ 불가능 | ✓ `run_meta.json`에 커밋 해시 기록 |
| 세션 끊김 후 복구 | 노트북 상태에 의존 | ✓ clone + Drive의 `last.pt`로 재개 |
| 코드 이력 | 없음(덮어쓰기) | ✓ 커밋·브랜치·diff |
| UBAI(RTX3090) 이전 | 수동 복사 | ✓ 같은 저장소를 clone |
| 초기 비용 | 낮음 | 저장소 1개 만드는 30분 |

혼자 작업해도 GitHub를 쓰는 이유는 협업이 아니라 **재현성과 이식성**이다.
프로젝트 규칙 3이 git hash를 요구하고, KB5 §4가 이미 "코드는 GitHub 한 곳, 데이터는 `DATA_ROOT`"를
규정하고 있다. Colab 노트북에 붙어 있는 코드는 나중에 UBAI로 그대로 못 옮긴다.

**Colab 노트북은 얇은 껍데기다. 학습 로직을 노트북에 쓰지 않는다.**

### 저장소 만들기 (한 번)
```bash
git init camtrap-detect && cd camtrap-detect
# 이 폴더의 내용을 복사한 뒤
git add . && git commit -m "init: MDV6-rtdetr-c 파인튜닝 환경"
git remote add origin https://github.com/<계정>/camtrap-detect.git
git push -u origin main
```
저장소는 **private** 으로 만든다(데이터는 안 올리지만 사이트명·라벨 통계가 코드에 남는다).

### Colab에서 private 저장소를 clone하려면 (한 번)

1. GitHub → Settings → Developer settings → Personal access tokens → **Tokens (classic)**
2. **Generate new token (classic)** → scope는 **`repo`** 하나만 체크 → 생성
3. 나온 `ghp_...` 문자열 복사
4. Colab 왼쪽 사이드바 **🔑 열쇠 아이콘(보안 비밀)** → **새 보안 비밀 추가**
   - 이름 `GITHUB_TOKEN` / 값 `ghp_...` / **노트북 액세스 토글 ON**

노트북 1번 셀의 `REPO_PRIVATE = True` 가 기본값이며, 이 토큰을 자동으로 사용한다.
토큰은 화면에 출력되지 않고 커밋에도 남지 않는다.

---

## 2. 폴더 구조

### 코드 (GitHub → Colab의 `/content/camtrap-detect`)
```
camtrap-detect/
├── README.md
├── SETUP.md                                 ★ 처음 세팅 단계별 가이드
├── requirements.txt
├── pyproject.toml                           `pip install -e .` 용(선택)
├── .gitignore
├── configs/exp/mdv6_rtdetr_c_gold_v1.yaml   ★ 모든 하이퍼파라미터 + 근거 주석
├── notebooks/colab_runner.ipynb             ★ Colab 진입점
├── scripts/
│   ├── check_data_root.py                   Drive 데이터 배치 사전 점검
│   ├── offset_check.py                  ★ GT↔프레임 정렬 검증 (건너뛰지 말 것)
│   └── probe_batch.py                       T4 VRAM 실측
└── src/camtrap/
    ├── utils/common.py         config·seed·run_meta·프레임명 파싱
    ├── data/extract_frames.py  영상 → 프레임 (gt_grid / policy 두 모드)
    ├── data/prepare.py         COCO → YOLO, 클립 단위 분할
    ├── data/aug_custom.py      야간 시뮬·모션블러·경계crop
    ├── models/weights.py       MDV6 가중치 해결
    ├── train/train.py          RT-DETR 파인튜닝 + Drive 동기화 + 자동 재개
    └── eval/evaluate.py        클립 recall · 분해평가 · union 비교
```

### 데이터·결과 (Google Drive)

원본 영상은 이미 별도 폴더에 있으므로 `VIDEOS_ROOT` 환경변수로 분리했다.
골드셋·산출물만 `camtrap/` 아래에 모은다.

```
내 드라이브/
├── 평두메습지_0529수거/          ← VIDEOS_ROOT (읽기 전용, 94GB)
│   ├── 평두메1/동물 없음/day/RCNX0001_0.MP4
│   ├── 평두메2/조류/day/01180117_4.MP4
│   └── ... 평두메3 ~ 평두메6
│      ※ manifest_csv 의 rel_path 가 이 루트에 이어 붙는다
└── camtrap/
    ├── data/
    │   ├── gold/              merged_coco.json · video_index.csv · labels_all_모름제외.csv
    │   ├── frames_gtgrid/     1fps 전구간 — 학습·평가용   ← extract_frames가 생성
    │   ├── frames_policy/     5fps head + 1fps tail — 운영 추론용
    │   ├── packs/             frames_gtgrid.tar (세션마다 재사용)
    │   └── weights/           MDV6 사전학습 .pt 캐시
    └── outputs/
        ├── checks/            alignment_contact_sheet.jpg 등
        ├── runs/<exp>/<fold>/ weights/ · results.csv · run_meta.json · split_manifest.json
        └── eval/<exp>/<fold>/ eval_clip.csv · eval_breakdown.csv · missed_clips.json
```

**환경변수 4개**

| 변수 | 값(예) | 용도 |
|---|---|---|
| `DATA_ROOT` | `.../MyDrive/camtrap/data` | 골드셋·프레임·가중치 |
| `OUTPUT_ROOT` | `.../MyDrive/camtrap/outputs` | 학습·평가 산출물 |
| `VIDEOS_ROOT` | `.../MyDrive/평두메습지_0529수거` | 원본 영상 루트 |
| `SCRATCH` | `/content/work` | 세션 로컬 작업 공간 |

### 세션 로컬 (`/content/work`, 휘발)
```
work/frames_gtgrid/                       tar 해제본
work/dataset/<exp>_<fold>/                images·labels·data.yaml·split_manifest.json
work/runs/<exp>/<fold>/                   학습 중 산출물 (2분마다 Drive로 복사)
```

> **왜 Drive에서 직접 학습하지 않는가**: Drive는 FUSE 마운트라 소파일 랜덤 읽기가 매우 느리다.
> 수천 장 기준 epoch당 수십 분이 I/O로만 날아간다. tar 하나를 로컬로 복사해 푸는 편이 압도적으로 빠르다.

---

---

## 무엇이 Drive에 남고 무엇이 사라지는가

| | 위치 | 세션 끊긴 뒤 |
|---|---|---|
| 골드셋·원본 영상 | Drive `data/gold`, `VIDEOS_ROOT` | **남는다** |
| 추출 프레임 | Drive `data/frames_gtgrid/` | **남는다** |
| 프레임 tar | Drive `data/packs/frames_gtgrid.tar` | **남는다** |
| 가중치·평가 산출물 | Drive `outputs/` | **남는다** |
| YOLO 데이터셋 | `/content/work/dataset/` | 사라짐 → 섹션 8로 재생성(1분) |
| 학습 중 파일 | `/content/work/runs/` | 사라짐 → Drive의 `last.pt` 에서 재개 |

### 목적별 실행 섹션

| 목적 | 노트북 섹션 |
|---|---|
| 처음 세팅 | 0 → 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 10 |
| 학습 이어가기 | 0 → 1 → 2 → 7 → 8 → 10 |
| **평가·검증만** | 0 → 1 → 2 → 7 → 8 → **11 → 12 → 13 → 14** |

프레임 추출(3~6)은 한 번만 하면 된다.

## 3. 파일별 역할과 사용법

### `configs/exp/mdv6_rtdetr_c_gold_v1.yaml` — 단일 진실 공급원

파이프라인 전체가 이 파일 하나를 읽는다. 코드에는 어떤 하이퍼파라미터도 하드코딩되어 있지 않다.

**섹션 구성**

| 섹션 | 내용 |
|---|---|
| `run` | 실험명·폴드·seed·deterministic |
| `paths` | 모든 경로. `${env:DATA_ROOT}` 형태로 환경변수를 읽는다 |
| `data.sources` | 어떤 골드셋 소스를 쓸지. **`boxes_csv: false` 확정** |
| `data.frame_index` | ★ GT↔프레임 정렬 규칙 (5절 참조) |
| `data.sampling` | 프레임 샘플링 (gt_grid 1fps / policy 5fps+1fps) |
| `data.empty_video_negatives` | 빈영상 hard negative (기본 off, 위험 설명 포함) |
| `data.split` | 폴드 정의. 사이트 홀드아웃 |
| `data.day_night` | 주야 처리 (이번엔 unified + 야간 증강) |
| `model` | MDV6-rtdetr-c · freeze · 가중치 경로 |
| `train` | 학습 하이퍼파라미터 |
| `augment` | 증강 (기본 + 커스텀 3종) |
| `val` / `infer` | 검증·추론 임계값, SAHI |
| `eval` | 지표·분해축·union 비교·known_gaps |
| `repro` | run_meta에 남길 항목 |
| `colab` | 동기화 주기·대상 |

**모든 값을 CLI로 덮어쓸 수 있다.**
```bash
--set train.imgsz=640 train.batch=8 model.freeze=0 run.name=exp_640
```
덮어쓴 값도 `run_meta.json` 의 `_overrides` 에 기록되므로 재현성이 깨지지 않는다.

**절대 바꾸지 말아야 할 것**
- `data.sources.boxes_csv: false` — 검증되지 않은 출처
- `augment.flipud: 0.0` — 중력 방향 불변
- `data.split.unit: clip` — 프레임 단위 분할은 누수
- `val.conf: 0.001` — 지표 계산용. 올리면 recall이 잘린다

---

### `src/camtrap/utils/common.py` — 공통 유틸

직접 실행하지 않는다. 다른 모든 모듈이 import 한다.

| 함수 | 역할 |
|---|---|
| `load_config(path, overrides)` | YAML 로드 + `${env:VAR}` 치환 + `--set` 적용 |
| `resolve(root, rel)` | 상대경로면 root 기준, 절대경로면 그대로 |
| `parse_gt_frame(file_name, source, offset)` | ★ GT 파일명 → 1fps 격자 인덱스 k |
| `grid_frame_name(clip, k)` | `{clip}_{k:04d}.jpg` 정규 파일명 |
| `set_seed(seed, deterministic)` | 재현성 3종 ② |
| `dataset_hash(cfg, files)` | 데이터 정의 지문. 바뀌면 즉시 드러난다 |
| `write_run_meta(cfg, dir, extra)` | 재현성 3종 ③ — config·git hash·환경정보 |

---

### `src/camtrap/data/extract_frames.py` — 프레임 추출

**두 가지 모드가 있고 용도가 완전히 다르다.**

| 모드 | 샘플링 | 파일명 | 용도 | 대상 |
|---|---|---|---|---|
| `gt_grid` | 1 fps × 전 구간 | `{clip}_{k:04d}.jpg` | **학습·평가** | GT가 있는 169클립 |
| `policy` | 0~3s 5fps + 이후 1fps | `{clip}_t{ms:07d}.jpg` | **운영 추론** | 전체 1,931편 |

```bash
# 학습용 (먼저 5편으로 확인 → 정렬 검증 → 전체)
python -m camtrap.data.extract_frames --config <cfg> --mode gt_grid --limit 5
python -m camtrap.data.extract_frames --config <cfg> --mode gt_grid

# 운영 추론용 (나중에)
python -m camtrap.data.extract_frames --config <cfg> --mode policy --sites 평두메2
```

**옵션**: `--limit N`(테스트), `--sites`(사이트 필터), `--overwrite`, `--jpeg-quality`

**왜 gt_grid가 1fps인가**: 골드셋 GT가 1fps 전구간 격자로 만들어져 있다(클립당 중앙값 30장 ≒ 30초).
확정 샘플링 규칙(0~3초 5fps)의 추가 프레임에는 **GT가 없다**.
라벨 없는 프레임을 학습에 넣으면 그 안의 동물이 배경(negative)으로 학습되므로 절대 넣지 않는다.
5fps 구간은 운영 추론에서만 쓴다.

> ⚠️ 기존에 갖고 계신 "앞 5초 1fps" 추출본은 이 용도로 쓸 수 없다.
> GT가 전 구간(최대 30초)을 덮고 있어 프레임의 약 83%가 비게 된다.

> ⚠️ CPU 작업이다. Colab GPU 세션에서 돌리면 GPU 시간을 낭비한다.
> 가능하면 로컬 PC나 UBAI `cpu1`/`cpu2` 에서 돌리고 결과 tar만 Drive에 올린다.

**출력**: `frames_gtgrid/<사이트>/<clip>/{clip}_0001.jpg ...` + `extract_report_gt_grid.json`

---

### `scripts/check_data_root.py` — 데이터 배치 사전 점검

```bash
python scripts/check_data_root.py --config <cfg>
```
골드셋 3파일 존재 · **원본 영상이 `rel_path` 로 찾아지는지**(가장 흔한 실패 지점) ·
GT 169클립의 영상 확보 여부 · ffmpeg 가용성 · 예상 산출 용량을 한 번에 확인한다.
누락이 있으면 어느 사이트의 어떤 파일인지, 어떻게 고칠지까지 알려준다.

---

### `scripts/offset_check.py` — ★ 정렬 검증 (건너뛰지 말 것)

```bash
python scripts/offset_check.py --config <cfg> --samples 16
python scripts/offset_check.py --config <cfg> --no-detector    # 컨택트시트만
python scripts/offset_check.py --config <cfg> --source bird    # 특정 소스만
```

두 가지를 한다.

- **(A) 컨택트시트** — GT 박스를 그린 프레임 4×4 격자 이미지를 `outputs/checks/` 에 저장한다.
  **초록 박스가 동물 위에 정확히 얹혀 있는지 눈으로 확인한다.** 이것이 유일한 확실한 검증이다.
- **(B) offset 자동 판정** — 사전학습 MDv6로 offset 후보(-1/0/+1)마다 검출을 돌리고
  GT와의 IoU를 비교한다. 정렬이 맞는 offset의 IoU가 뚜렷이 높게 나온다.
  `최적 Δ = +0` 이면 현재 config가 맞다.

**출력**: `alignment_contact_sheet.jpg`, `alignment_samples.json`, `alignment_offset_scores.json`

---

### `src/camtrap/data/prepare.py` — COCO → YOLO 데이터셋

```bash
python -m camtrap.data.prepare --config <cfg> --set run.fold=fold_A
python -m camtrap.data.prepare --config <cfg> --set run.fold=fold_A --link copy
python -m camtrap.data.prepare --config <cfg> --force    # 커버리지 경고 무시
```

**하는 일 6단계**
1. 소스 필터 (`boxes_csv` 제외)
2. GT ↔ 추출 프레임 매칭 — `(clip, 격자 k)` 기준
3. 클립별 정합성 검사 — GT가 가리키는 k가 추출 범위를 넘으면 그 클립 통째로 제외(`strict`)
4. 클립 단위 train/val/test 분할
5. YOLO 라벨 작성 — 빈 이미지(hard negative)는 0바이트 라벨로 **보존**, 경계 클리핑
6. `data.yaml` + `split_manifest.json` 저장

**출력에서 반드시 확인할 3가지**
1. `매칭 xx/xx = %` — 95% 미만이면 진행하지 않는다(프레임 부족 또는 offset 오류)
2. `train/val/test 클립·사이트 구성` — test 사이트가 train에 섞이지 않았는지
3. `빈 이미지(hard negative)` — 0이면 빈영상 오탐 학습이 통째로 빠진 것이다

**분할 방식**: 폴드는 사이트 홀드아웃, val은 train 사이트에서 클립 단위 층화 추출.
사이트가 3개뿐이라 val이 train과 같은 사이트에서 나온다 → **조기종료 기준이 낙관 편향된다.**
알고 쓰는 것과 모르고 쓰는 것은 다르다. 구성은 `split_manifest.json` 에 전부 기록된다.

---

### `src/camtrap/data/aug_custom.py` — 커스텀 증강 (선택)

```bash
python -m camtrap.data.aug_custom --config <cfg> --set run.fold=fold_A
```

ultralytics 기본 증강으로 커버되지 않는 3종을 **오프라인으로** train에만 추가한다.
(ultralytics 내부 파이프라인은 버전마다 훅 지점이 달라져 콜백 방식은 불안정하다 — 규칙 8)

| 증강 | 내용 | 라벨 |
|---|---|---|
| `night_sim` | grayscale 3ch + 감마 저하 + 가우시안 노이즈 + IR 비네팅 | 불변 |
| `motion_blur` | 방향성 모션 블러 | 불변 |
| `border_crop` | 한쪽 가장자리를 잘라 "테두리 잘림 객체" 생성 | **갱신** |

`night_sim` 이 특히 중요하다. 야간 실데이터가 476장(10.9%)뿐이라
`day_night.mode: unified` 로 간 것에 대한 보상책이다.

> ⚠️ val/test 는 절대 건드리지 않는다(스크립트가 막아 뒀다).
> ⚠️ 학습 데이터가 물리적으로 늘어나므로 epoch당 시간이 늘어난다.

---

### `src/camtrap/models/weights.py` — 가중치 해결

직접 실행하지 않는다. 해결 순서:
`config.model.weights` 명시 경로 → `weights/` 캐시 → PytorchWildlife 자동 다운로드 → 실패

PytorchWildlife API는 자주 바뀐다(규칙 8). 자동 다운로드가 실패하면
[MegaDetector Model Zoo](https://github.com/microsoft/MegaDetector)에서 `.pt` 를 받아
`data/weights/` 에 두거나 `config.model.weights` 에 절대경로를 적으면 나머지는 그대로 돈다.

---

### `scripts/probe_batch.py` — T4 VRAM 실측 (선택)

```bash
python scripts/probe_batch.py --config <cfg> --imgsz 640 960 --batches 1 2 4 8
```
imgsz × batch 조합별 peak 메모리를 표로 출력한다.
**총 VRAM의 75%를 넘지 않는 조합**을 고른다(데이터로더·EMA·검증이 추가로 쓴다).
batch를 줄여야 하면 `train.accumulate` 를 올려 effective batch 16을 맞춘다.

---

### `src/camtrap/train/train.py` — 학습

```bash
python -m camtrap.train.train --config <cfg> --set run.fold=fold_A
python -m camtrap.train.train --config <cfg> --set train.amp=false train.batch=2
```

**Colab 세션이 끊기는 것을 전제로** 설계했다.
- 학습은 로컬 스크래치에서 수행
- 백그라운드 스레드가 2분마다 `last.pt`/`best.pt`/`results.csv` 를 Drive로 복사
- 재시작 시 Drive의 `last.pt` 를 로컬로 되가져와 자동 이어받기(`resume: auto`)
- ultralytics 버전 차이로 없는 인자는 자동 제거 후 재시도

**출력**: `runs/<exp>/<fold>/weights/{best,last}.pt`, `results.csv`, `run_meta.json`, `split_manifest.json`

---

### `src/camtrap/eval/evaluate.py` — 평가 (v3)

```bash
python -m camtrap.eval.evaluate --config <cfg> --weights <best.pt> --set run.fold=fold_A
python -m camtrap.eval.evaluate --config <cfg> --weights <best.pt> --skip-frame-map --no-cases
```

**세 층위를 모두 재고, 각각 용도가 다르다.**

| 층위 | 지표 | 왜 |
|---|---|---|
| ① 영상 | recall · **빈영상 제거율** · 검토부담 · **신뢰도 마진** | 산출물이자 검토예산. recall은 포화되므로 마진(p1/p5)이 판별력 |
| ② 박스 | **macro recall**(클립 평균) · micro · AP50 · mIoU · recall 0 클립 | 하류 종분류·개체수에 직결. micro는 밀집 클립이 지배하므로 macro가 주 지표 |
| ③ 프레임 | 존재판정 recall · 특이도 | 진단용. 영상도 개체도 아닌 중간 지점 |

**종(카테고리)별 불균형**은 `eval_category.csv` 에서 정면으로 드러낸다.
양성 클립 5편 미만 카테고리는 `statistically_valid=False` 로 표시되고 사례 점검으로 넘어간다.

| 산출물 | 내용 |
|---|---|
| `eval_summary.md` | ★ 먼저 볼 것 |
| `eval_cases.html` | ★ GT(초록)/예측(빨강) 사례 리포트 4그룹 |
| `eval_video.csv` / `eval_video_margin.csv` | 영상 지표 · 신뢰도 마진 분위수 |
| `eval_box.csv` / `eval_box_macro.csv` | 박스 micro 스윕 · macro 통계 |
| `eval_frame.csv` | 프레임 존재판정 |
| `eval_category.csv` | 종별 영상/박스 recall + 통계 유효성 |
| `eval_breakdown.csv` | 크기·주야·사이트·소스·밀도별 micro/macro |
| `eval_operating.csv` | 목표 recall별 최소 conf·빈영상 제거율·검토부담 |
| `eval_empty.csv` / `eval_clip_detail.csv` | 빈영상별 · 클립별 상세 |
| `missed_boxes.json` | 놓친 개체 (작은 것부터) |

중단해도 이어진다(`_pred_cache/`, 500장마다 저장). `--no-cache` 로 초기화.

---

## 4. 전체 실행 흐름

**처음 한 번 (무거움)**
```
0 GPU 확인 → 1 Drive·경로 → 2 저장소·의존성
→ 3 프레임 추출(--limit 5)  → 4 ★정렬 검증  → 3 전체 추출  → 5 패킹
```

**매 세션 (가벼움)**
```
0 → 1 → 2 → 5 언패킹 → 6 데이터셋 빌드 → 7 증강 → 8 학습 → 9 평가 → 10 사례 점검
```

CLI만으로:
```bash
export DATA_ROOT=/content/drive/MyDrive/camtrap/data
export OUTPUT_ROOT=/content/drive/MyDrive/camtrap/outputs
export VIDEOS_ROOT=/content/drive/MyDrive/평두메습지_0529수거
export SCRATCH=/content/work
export PYTHONPATH=$PWD/src        # 또는 저장소 루트에서 `pip install -e .`
CFG=configs/exp/mdv6_rtdetr_c_gold_v1.yaml

python -m camtrap.data.extract_frames --config $CFG --mode gt_grid
python  scripts/offset_check.py   --config $CFG
python -m camtrap.data.prepare        --config $CFG --set run.fold=fold_A
python -m camtrap.data.aug_custom     --config $CFG --set run.fold=fold_A
python -m camtrap.train.train         --config $CFG --set run.fold=fold_A
python -m camtrap.eval.evaluate       --config $CFG --set run.fold=fold_A \
       --weights $OUTPUT_ROOT/runs/mdv6_rtdetr_c_gold_v1/fold_A/weights/best.pt
```

---

## 5. ★ 프레임 정렬 문제 — 가장 중요한 부분

골드셋 COCO의 파일명 규칙은 **소스마다 다르다.**

| 소스 | 파일명 | 인덱스 시작 |
|---|---|---|
| `coco_detection` | `{clip}_{i:04d}.jpg` | 1 |
| `result` | `{clip}_{i:04d}.jpg` | 1 |
| `bird` (Roboflow) | `{clip}_MP4-{i:04d}_jpg.rf.{HASH}.jpg` | **0** |

`bird` 소스의 해시는 **재현 불가능**하다. 프레임을 새로 뽑아도 같은 파일명이 나오지 않는다.
→ 파일명으로 매칭할 수 없다. **`(clip, 1fps 격자 인덱스 k)`** 로 매칭한다.

```
k = GT파일명의 인덱스 i + config.data.frame_index.offset[source]

coco_detection: offset 0   (i=1 → k=1 → t=0초)
result:         offset 0   (i=1 → k=1 → t=0초)
bird:           offset 1   (i=0 → k=1 → t=0초)
```

**이 offset은 파일명 규칙에서 유추한 값이다.** 1초만 밀려도 박스가 엉뚱한 프레임에 붙고,
학습은 **아무 에러 없이 조용히 망가진다.** 그래서 `offset_check.py` 가 필수다.

정렬이 어긋났다면 `config.data.frame_index.offset` 을 해당 소스만 조정한 뒤
`offset_check.py` 를 다시 돌려 확인한다.

---

## 6. 이 베이스라인이 주장할 수 없는 것

`eval` 이 `known_gaps` 로 리포트에 자동으로 박지만 여기에도 적어 둔다.

1. **포유류 성능** — 골드셋 포유류 박스 0편. 측정 자체가 불가능하다.
2. **"동물 탐지 베이스라인"** — 조류 100% 데이터다. 반드시 "조류 베이스라인"으로 부른다.
3. **평두메1·3·4 성능** — `boxes_csv` 제외 확정으로 학습·평가 사이트는 평두메2·5·6 뿐이다.
   LOSO 6-fold는 성립하지 않는다.
4. **fold_A와 fold_B의 대등 비교** — 학습량이 14배 차이난다(29,830 vs 2,085 box).
   fold_A는 주 실험, fold_B는 스트레스 테스트다.
5. **단일 모델 교체 배포** — STATUS §10 조건 ①(포유류 평가 전용 골드셋)이 충족되기 전에는
   근거가 없다. 배포 검토는 `union` 기준으로만 한다.

**다음 어노테이션 배치 1순위**: 포유류 64편 + 평두메1·3·4·6 박스.
그래야 LOSO와 우선순위 2(미학습 종 일반화)가 성립한다.

---

## 7. 문제 해결

| 증상 | 원인 / 조치 |
|---|---|
| 매칭률이 낮고 `정렬 오류로 제외한 클립` 이 많음 | 결손이 **꼬리 소수**면 `data.frame_index.tail_tolerance` 를 올린다(추출 경계 반올림). **중간/전체**면 offset 오류이므로 `offset_check.py` 로 확인 |
| 평가/비교가 중간에 끊김 | 이어서 진행된다. 같은 셀을 다시 실행하면 캐시된 부분은 건너뛴다. 처음부터 하려면 `--no-cache` |
| 재학습했는데 평가 결과가 그대로 | 캐시 키에 가중치 지문이 들어가므로 정상이면 자동 무효화된다. `_pred_cache/` 를 지우고 재실행해 확인 |
| 첫 epoch mAP50 이 0.1 미만 | 초기 가중치가 오염됐다. 로그에 `Overriding model.yaml nc=1 with nc=3` 이 있으면 이전 실험 산출물에서 출발한 것. `run.name` 을 바꿔 재시작 |
| `[resume] ⚠️ 이어받기를 중단합니다` | 정상 동작이다. 체크포인트의 클래스 수가 config 와 다르거나 optimizer state 가 없다. `run.name` 을 새 이름으로 바꿀 것 |
| `GT 중복 박스가 있는 클립` 경고 | 어노테이션 품질 문제. 중복은 자동 제거되지만 해당 클립을 확인할 것 |
| `--config: expected one argument` | 노트북 `!` 줄에서 `$변수` 를 쓰면 정의되지 않은 이름이 하나라도 있을 때 **줄 전체의 치환이 무산**된다. `{변수}` 중괄호를 쓸 것 |
| 노트북이 `Failed to fetch` 로 안 열림 | HTML 리포트를 display 해 .ipynb 가 비대해진 것. Drive 버전 기록으로 복원하거나 `python scripts/strip_outputs.py <ipynb>` 로 출력 제거. HTML 리포트는 노트북에 display 하지 말고 Drive 에서 직접 열 것 |
| `No module named 'camtrap'` | `!python` 은 별도 프로세스라 `sys.path` 를 못 물려받는다. `os.environ["PYTHONPATH"]="/content/camtrap-detect/src"` 를 먼저 실행 (2번 셀이 처리함). 또는 저장소 루트에서 `pip install -e .` |
| `환경변수 DATA_ROOT / VIDEOS_ROOT 가 없습니다` | 노트북 1번 셀을 먼저 실행 |
| 추출에서 `실패·누락`이 전부 | `VIDEOS_ROOT` 아래에 평두메1~6 이 바로 있는지 확인 |
| Colab clone이 `Authentication failed` | `GITHUB_TOKEN` 보안 비밀 등록·노트북 액세스 ON 확인 |
| `frames_dir 없음` | `extract_frames --mode gt_grid` 를 먼저 실행 |
| 매칭 커버리지 < 95% | ① 프레임 미추출 ② offset 오류 → `offset_check.py` |
| 컨택트시트에서 박스가 밀려 있음 | `data.frame_index.offset` 을 해당 소스만 ±1 조정 |
| loss가 `nan` | `--set train.amp=false train.batch=2` (RT-DETR+AMP 알려진 이슈) |
| CUDA OOM | `scripts/probe_batch.py` 실행 후 batch↓ / `train.accumulate`↑ |
| 세션이 끊김 | 1·2·5·6번 셀 재실행 후 학습 셀만 다시 실행 → 자동 재개 |
| epoch가 너무 느림 | Drive에서 직접 읽고 있지 않은지 확인. tar를 로컬로 풀 것 |
| PytorchWildlife 다운로드 실패 | `.pt` 를 `data/weights/` 에 두고 `model.weights` 에 경로 명시 |
| `--set 키가 config에 없습니다` | 오타. config의 실제 키 경로를 확인 |
