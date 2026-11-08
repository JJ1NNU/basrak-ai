# SETUP — 저장소 만들기부터 첫 학습까지

혼자 작업하는 경우를 기준으로 썼습니다. 처음 한 번은 40~60분, 이후 세션은 5분이면 시작합니다.

---

## 0. 전체 그림

```
[내 PC]                    [GitHub]              [Google Drive]        [Colab]
zip 압축 해제  ──push──▶  camtrap-detect  ──clone──▶                 ──▶ 학습
                          (코드만)                   data/  ──읽기──▶
                                                     outputs/ ◀─쓰기──
```

**코드는 GitHub, 데이터·결과는 Drive.** 저장소에는 데이터를 올리지 않습니다
(`.gitignore` 가 `data/`, `outputs/`, `*.pt` 를 막아 뒀습니다).

체크리스트:

- [ ] 1단계 — 압축 해제 및 내용 확인
- [ ] 2단계 — GitHub 저장소 생성 + 업로드
- [ ] 3단계 — Personal Access Token 발급 (private 저장소인 경우)
- [ ] 4단계 — Drive 폴더 만들고 골드셋 3파일 + 원본 영상 배치
- [ ] 5단계 — Colab 노트북 열고 경로 설정
- [ ] 6단계 — 데이터 배치 점검
- [ ] 7단계 — 프레임 5편 추출 → **정렬 검증**
- [ ] 8단계 — 전체 추출 + 패킹
- [ ] 9단계 — 데이터셋 빌드 → 증강 → 학습
- [ ] 10단계 — 평가

---

## 1단계. 압축 해제 및 확인

`camtrap-detect.zip` 을 풀면 `camtrap-detect/` 폴더가 나옵니다. 안에 이것들이 있어야 합니다.

```
camtrap-detect/
├── README.md
├── SETUP.md                 ← 이 문서
├── requirements.txt
├── .gitignore               ★ 숨김 파일입니다. 안 보이면 탐색기 설정에서 "숨긴 항목 표시"
├── configs/exp/mdv6_rtdetr_c_gold_v1.yaml
├── notebooks/colab_runner.ipynb
├── scripts/{check_data_root,offset_check,probe_batch}.py
└── src/camtrap/...
```

> ⚠️ **`.gitignore` 가 빠지면 안 됩니다.** macOS 파인더나 Windows 탐색기에서 숨김 파일이 안 보여
> 업로드 때 누락되는 일이 흔합니다. 이게 빠지면 나중에 `.pt` 가중치나 데이터가 저장소에 딸려 올라갑니다.

---

## 2단계. GitHub 저장소 생성 + 업로드

**공개 여부**: 데이터는 안 올라가지만 코드 주석에 사이트명(평두메1~6)과 라벨 통계가 들어 있습니다.
발주처 과제이므로 **private 권장**입니다. 대신 Colab에서 clone할 때 토큰이 필요합니다(3단계).

### 방법 A — 웹 UI 드래그 앤 드롭 (git 설치 불필요, 처음이면 이쪽)

1. https://github.com/new 접속
2. **Repository name**: `camtrap-detect`
3. **Private** 선택
4. "Add a README file" 등 **아무것도 체크하지 않음** (빈 저장소로 만듭니다)
5. **Create repository**
6. 다음 화면에서 **uploading an existing file** 링크 클릭
7. `camtrap-detect` 폴더 **안의 내용물**을 드래그 (폴더 자체가 아니라 그 안의 `README.md`, `configs/`, `src/` … 를 통째로 선택해서 끌어다 놓습니다)
8. `.gitignore` 가 목록에 있는지 확인
9. Commit message: `init: MDV6-rtdetr-c 파인튜닝 환경` → **Commit changes**

> ⚠️ 웹 UI는 빈 폴더를 못 올립니다. `src/camtrap/__init__.py` 같은 파일들이 있으니 문제없지만,
> 업로드 후 저장소에서 `src/camtrap/utils/common.py` 가 보이는지 한 번 확인하세요.

### 방법 B — git CLI (권장, 이후 수정이 편합니다)

```bash
cd <압축 푼 위치>/camtrap-detect

git init
git branch -M main
git add .
git status                       # ← data/ outputs/ *.pt 가 목록에 없어야 정상
git commit -m "init: MDV6-rtdetr-c 파인튜닝 환경"

git remote add origin https://github.com/<본인계정>/camtrap-detect.git
git push -u origin main
```

`git push` 에서 아이디/비밀번호를 물으면, 비밀번호 자리에 **3단계에서 만들 토큰**을 넣습니다
(GitHub는 2021년부터 계정 비밀번호를 받지 않습니다).

### 이후 코드를 수정했을 때

```bash
git add -A && git commit -m "설명" && git push
```
Colab에서는 노트북 2번 셀이 `git pull` 을 하므로 재실행만 하면 최신 코드가 반영됩니다.

---

## 3단계. Personal Access Token (private 저장소인 경우만)

1. https://github.com/settings/tokens → **Tokens (classic)** → **Generate new token (classic)**
2. Note: `colab-camtrap` / Expiration: 90 days
3. **Scopes: `repo` 하나만 체크**
4. Generate → **화면을 벗어나면 다시 못 봅니다. 바로 복사하세요.**

### Colab에 등록 (권장 — 노트북에 토큰이 남지 않습니다)

1. Colab 왼쪽 사이드바 **🔑 (보안 비밀)** 클릭
2. **새 보안 비밀 추가** → 이름 `GH_TOKEN`, 값에 토큰 붙여넣기
3. **노트북 액세스** 토글 ON

노트북 2번 셀이 `userdata.get("GH_TOKEN")` 으로 알아서 읽어 씁니다.
토큰을 코드 셀에 직접 적지 마세요. 노트북을 공유하는 순간 유출됩니다.

> 저장소를 public으로 만들었다면 이 단계는 건너뛰어도 됩니다. 토큰이 없으면 그냥 공개 clone을 시도합니다.

---

## 4단계. Google Drive 준비

### 4-a. 폴더 만들기

Drive에 `camtrap` 폴더를 만들고 아래 구조를 잡습니다.
(Colab 노트북 1-b 셀이 빈 폴더는 자동 생성해주므로, 실제로 직접 넣어야 하는 건 ★ 두 곳뿐입니다)

```
내 드라이브/
├── 평두메습지_0529수거/   ★ 원본 영상 (이미 올라가 있음) = VIDEOS_ROOT
│   ├── 평두메1/동물 없음/day/RCNX0001_0.MP4
│   └── ... 평두메2 ~ 평두메6
└── camtrap/
    ├── data/
    │   ├── gold/          ★ merged_coco.json
    │   │                  ★ video_index.csv
    │   │                  ★ labels_all_모름제외.csv
    │   ├── frames_gtgrid/   (자동 생성)
    │   ├── frames_policy/   (자동 생성)
    │   ├── packs/           (자동 생성)
    │   └── weights/         (자동 생성)
    └── outputs/             (자동 생성)
```

원본 영상은 `camtrap/` 밖에 두어도 된다. 노트북 1번 셀의 `VIDEOS_ROOT` 로 위치를 알려주면 된다.

### 4-b. 원본 영상 배치 — 여기가 가장 흔한 실패 지점

`labels_all_모름제외.csv` 의 `rel_path` 열이 이런 형태입니다.

```
평두메1/동물 없음/day/RCNX0001_0.MP4
평두메5/조류/night/IMG_0228_23.MP4
```

`VIDEOS_ROOT` 아래가 **정확히 이 구조**여야 합니다:
`<VIDEOS_ROOT>/평두메1/동물 없음/day/RCNX0001_0.MP4`

**영상을 옮길 필요는 없습니다.** 노트북 1번 셀에서 실제 위치를 지정하면 됩니다.

```python
VIDEOS_ROOT = f"{DRIVE_ROOT}/평두메습지_0529수거"
```

1번 셀 다음 점검 셀이 `평두메1~6` 이 바로 아래에 있는지 확인해주고,
없으면 내 드라이브 최상위 폴더 목록을 출력해 실제 이름을 알려줍니다.
한 단계 더 들어가 있다면(`평두메습지_0529수거/영상/평두메1/...`) 그 단계까지 적으면 됩니다.

**지금 당장 필요한 건 전체 1,931편이 아니라 GT가 있는 169클립뿐입니다.**
전체를 다 올리지 않았어도 그 169편만 있으면 학습을 시작할 수 있습니다
(6단계 점검 스크립트가 어느 편이 없는지 정확히 알려줍니다).

### 4-c. 용량

| 항목 | 크기 |
|---|---|
| 골드셋 3파일 | 약 9 MB |
| 원본 영상 169편 | 약 8 GB (전체 1,931편이면 94 GB) |
| `frames_gtgrid` (자동 생성) | 약 1.3 GB |
| 학습 결과 (폴드당) | 약 1 GB |

무료 Drive 15GB로는 전체 영상이 안 들어갑니다. **169편만 올리는 것으로 시작**하시길 권합니다.

---

## 5단계. Colab 노트북 열기

1. https://colab.research.google.com 접속
2. **파일 → 노트북 업로드** → `notebooks/colab_runner.ipynb` 선택
   (또는 GitHub 탭에서 저장소를 지정해 여는 방법도 있지만, private면 업로드가 간단합니다)
3. **런타임 → 런타임 유형 변경 → 하드웨어 가속기: T4 GPU** → 저장
4. **0번 셀** 실행 → `Tesla T4` 가 나오면 정상

### 1번 셀에서 고칠 것 (여기만 고치면 됩니다)

```python
DRIVE_BASE  = "/content/drive/MyDrive/camtrap"          # Drive 폴더명이 다르면 수정
REPO_URL    = "https://github.com/<본인계정>/camtrap-detect.git"   # ★ 본인 것으로
REPO_BRANCH = "main"
CONFIG      = "configs/exp/mdv6_rtdetr_c_gold_v1.yaml"
FOLD        = "fold_A"
EXP         = "mdv6_rtdetr_c_gold_v1"
```

셀을 실행하면 Drive 마운트 권한을 묻습니다. 승인하세요.

> Drive 폴더명에 한글이나 공백이 있으면 그대로 써도 되지만, 오타 가능성이 커집니다.
> 1-b 셀이 골드셋 3파일에 `O` 를 찍는지 확인하세요. `X` 면 경로가 틀린 것입니다.

---

## 6단계. 데이터 배치 점검

**2-b 셀** 실행:

```
[3] ★ GT가 있는 169클립의 영상 (학습에 실제로 필요한 것)
    확인 169 / 누락 0
    O 전부 확인됨. 프레임 추출을 시작해도 됩니다.
```

`누락` 이 있으면 어느 사이트의 어떤 파일이 없는지, `rel_path` 가 어떻게 생겼는지 찍어줍니다.
그걸 보고 4-b의 (a)/(b) 중 하나를 적용한 뒤 다시 실행하세요.

---

## 7단계. ★ 프레임 5편 추출 → 정렬 검증 (가장 중요)

### 왜 5편만 먼저 뽑는가

골드셋 GT의 파일명 규칙이 소스마다 다르고, `bird`(Roboflow) 소스는 **재현 불가능한 해시**가
파일명에 박혀 있습니다. 그래서 `(클립, 1fps 격자 인덱스)` 로 매칭하는데, 인덱스 시작점은
파일명 규칙에서 **유추한 값**입니다.

**1초만 밀리면 GT 박스가 엉뚱한 프레임에 붙고, 학습은 아무 에러 없이 조용히 망가집니다.**
전체를 다 뽑고 나서 알게 되면 시간과 Drive 용량을 모두 버립니다.

### 실행

**3번 셀 (1)** — 5편만 추출:
```
모드=gt_grid / 대상 5편 / 출력 .../frames_gtgrid
완료: 성공 5 / 실패·누락 0 / 프레임 152 (편당 평균 30.4)
```
편당 평균이 **30 근처**면 정상입니다(30초 클립 × 1fps).

**4번 셀** — 정렬 검증:
```
[A] 컨택트시트: .../outputs/checks/alignment_contact_sheet.jpg
[B] offset 자동 판정
    offset Δ | 평균 최대IoU | 표본
       -1    |    0.081     | 94
       +0    |    0.612     | 96      ← 뚜렷하게 높음
       +1    |    0.077     | 95
    → 최적 Δ = +0
    ✅ 현재 config의 offset이 맞습니다.
```

**그리고 셀 아래에 뜨는 컨택트시트 이미지를 눈으로 봅니다.**
초록 박스가 새(오리) 위에 정확히 얹혀 있어야 합니다. 박스가 빈 물 위에 있거나
새 옆으로 밀려 있으면 정렬이 틀린 것입니다.

### 정렬이 틀렸다면

`configs/exp/mdv6_rtdetr_c_gold_v1.yaml` 의 해당 부분을 고칩니다.

```yaml
data:
  frame_index:
    offset:
      coco_detection: 0
      result:         0
      bird:           1      # ← 최적 Δ가 +1 이었다면 2로
```

수정 → `git push` → Colab 2번 셀 재실행(pull) → 4번 셀 재실행.
`--source bird` 처럼 소스를 하나씩 지정해서 따로 확인할 수도 있습니다.

> 5편만 뽑았을 때 표본이 부족하면 `--limit 20` 으로 조금 더 뽑아 다시 검증하세요.

---

## 8단계. 전체 추출 + 패킹

정렬이 확인된 뒤에만 진행합니다.

**3번 셀 (2)** — 주석(`#`)을 지우고 실행:
```
모드=gt_grid / 대상 169편
완료: 성공 169 / 실패·누락 0 / 프레임 5,041 (편당 평균 29.8)
```
Drive에서 영상을 읽으므로 **20~40분** 걸릴 수 있습니다. 셀을 띄워 둔 채 기다리세요.

**5번 셀** — tar로 묶어 Drive에 보관 + 로컬로 해제:
```
패킹 중... (처음 한 번)
로컬 프레임: 5041 장
```

> **왜 tar로 묶는가**: Drive는 FUSE 마운트라 소파일 랜덤 읽기가 매우 느립니다.
> 5,000장을 매 epoch 읽으면 수십 분이 I/O로만 날아갑니다.
> tar 하나(1.3GB)를 로컬 SSD로 복사해 푸는 데는 2~3분이면 끝납니다.
> **다음 세션부터는 5번 셀이 언패킹만 하므로 3~4단계를 건너뜁니다.**

---

## 9단계. 데이터셋 빌드 → 증강 → 학습

### 6번 셀 — 데이터셋 빌드

출력에서 **세 가지**를 확인합니다.

```
매칭 4355/4355 = 100.0%              ← ① 95% 이상이어야 함
분할 fold_A (단위=클립)
  train 클립  94 / 이미지 2308 / 사이트 {'평두메5': 92, '평두메6': 2}
  val   클립  17 / 이미지  461 / 사이트 {'평두메5': 16, '평두메6': 1}
  test  클립  58 / 이미지 1586 / 사이트 {'평두메2': 58}      ← ② test에 평두메2만
YOLO 라벨: 박스 31885 / 빈 이미지 730(hard negative 보존)   ← ③ 730이 나와야 정상
```

- ①이 95% 미만이면 → 프레임 미추출이거나 offset 오류. 7단계로 돌아갑니다.
- ②에 test 사이트가 train에 섞여 있으면 → 분할 오류. 그대로 학습하면 지표가 허수가 됩니다.
- ③이 0이면 → 빈영상 학습이 통째로 빠진 것입니다.

### 7번 셀 — 커스텀 증강

```
원본 2308장 대상 커스텀 증강
생성: {'night_sim': 621, 'motion_blur': 337, 'border_crop': 430} → train 총 3696장
```
야간 실데이터가 476장뿐이라 `night_sim` 이 특히 중요합니다.
건너뛰어도 학습은 되지만, 야간 성능을 포기하는 셈입니다.

### 8번 셀 — 학습

```
[weights] PytorchWildlife 로 'MDV6-rtdetr-c' 다운로드 시도...
[repro] .../runs/mdv6_rtdetr_c_gold_v1/fold_A/run_meta.json
Epoch  GPU_mem  ...
  1/40   9.2G   ...
```

**예상 소요: epoch당 4~5분 × 40 = 약 3시간.**
Colab Free 세션은 그전에 끊길 수 있습니다. 그래서 이렇게 설계돼 있습니다.

- 2분마다 `last.pt` 가 Drive로 복사됩니다
- 세션이 끊기면 → **1 → 2 → 5 → 8번 셀** 순서로 재실행하면 자동으로 이어서 학습합니다
  (`[resume] Drive 체크포인트 복원` 이 찍히면 정상)

**첫 3 epoch에서 loss가 `nan` 이면** 8번 셀을 이렇게 바꿔 재시작:
```python
!python -m camtrap.train.train --config $CONFIG --set run.fold=$FOLD train.amp=false train.batch=2
```

**CUDA OOM이 나면** 먼저 7번 셀의 `probe_batch` 주석을 풀어 실측한 뒤
`train.batch` 를 낮추고 `train.accumulate` 를 올려 effective batch 16을 유지합니다.

---

## 10단계. 평가

**9번 셀** 실행:

```
=== 클립 단위 (운영 임계값 0.1) ===
  finetuned   recall 0.9xx  precision 0.xxx  검토부담 0.xxx  (FN n)
  pretrained  recall 0.8xx  ...
  union       recall 0.9xx  ...
  ★ union이 파인튜닝 단독보다 recall +0.0xx 높습니다 → 배포는 교체가 아니라 union.
```

**프레임 mAP를 보고 끝내지 마세요.** 1차 지표는 클립 recall이고,
`eval_breakdown.csv` 의 사이트·주야·박스밀도별 분해를 반드시 함께 봅니다.
특히 **야간 행과 박스 30+ 행**(밀집 오리떼)이 평균에 묻히기 쉽습니다.

**10번 셀** — 놓친 클립을 하나씩 확인합니다. 희귀종은 통계가 아니라 사례로 다룹니다.

---

## 매 세션 요약 (두 번째부터)

```
0(GPU) → 1(Drive·경로) → 2(clone) → 5(언패킹) → 6(빌드) → 7(증강) → 8(학습) → 9(평가)
```
3·4단계(추출·정렬검증)는 처음 한 번만 하면 됩니다. 5분이면 학습 시작.

---

## 자주 막히는 곳

| 증상 | 원인 / 조치 |
|---|---|
| `git push` 에서 인증 실패 | 비밀번호 대신 3단계의 토큰을 입력 |
| Colab clone에서 `Repository not found` | private인데 `GH_TOKEN` 미등록. 3단계 참조 |
| `.gitignore` 가 저장소에 없음 | 숨김 파일 미표시로 누락. 웹 UI에서 개별 업로드 |
| 1-b 셀에서 골드셋에 `X` | `DRIVE_BASE` 오타 또는 파일이 `gold/` 밖에 있음 |
| 2-b 셀에서 영상 누락 다수 | `VIDEOS_ROOT` 아래 구조가 `rel_path` 와 다름. 4-b 참조 |
| 매칭률이 낮고 `정렬 오류로 제외한 클립` 이 많음 | 결손이 **꼬리 소수**면 `data.frame_index.tail_tolerance` 를 올린다(추출 경계 반올림). **중간/전체**면 offset 오류이므로 `offset_check.py` 로 확인 |
| `--config: expected one argument` | 노트북 `!` 줄에서 `$변수` 를 쓰면 정의되지 않은 이름이 하나라도 있을 때 **줄 전체의 치환이 무산**된다. `{변수}` 중괄호를 쓸 것 |
| `No module named 'camtrap.data'` | `.gitignore` 의 `data/` 가 `src/camtrap/data/` 까지 무시한 경우. `/data/` 로 고칠 것 |
| 편당 평균 프레임이 5 근처 | 영상 길이 인식 실패 또는 5초짜리 영상. `extract_report_gt_grid.json` 확인 |
| 컨택트시트에서 박스가 밀림 | `data.frame_index.offset` 조정 후 재검증 (7단계) |
| 매칭 커버리지 < 95% | 프레임 미추출 또는 offset 오류 |
| epoch가 20분 이상 | Drive에서 직접 읽는 중. 5번 셀로 로컬에 풀었는지 확인 |
| 세션이 계속 끊김 | 정상. 8번 셀 재실행이면 이어집니다. 브라우저 탭을 닫지 마세요 |
| `PytorchWildlife` 다운로드 실패 | `.pt` 를 `data/weights/` 에 두고 `--set model.weights=<경로>` |

---

## 마지막으로

이 파이프라인이 만들어내는 것은 **"평두메2·5 조류 베이스라인"** 입니다.
골드셋에 포유류 박스가 0편이라 포유류 성능은 **측정 자체가 불가능**하고,
`boxes_csv` 제외로 평두메1·3·4는 학습·평가 모두에서 빠져 있습니다.

이 가중치로 사전학습 MDv6를 **교체**하는 배포는 아직 근거가 없습니다.
평가에서 `union` 행을 항상 함께 내는 이유가 이것입니다. 자세한 내용은 README 6절을 보세요.
