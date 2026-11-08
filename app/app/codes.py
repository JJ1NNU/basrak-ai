"""S2: 값 목록(코드) 한 곳 모음.

DB 칸에는 CHECK 제약을 걸지 않는다 — SQLite 는 나중에 CHECK 를 고칠 수 없어서
값이 하나 늘 때마다 표를 다시 만들어야 한다. 대신 여기 상수로 검사한다.
가안 값(보류 사유 · 등급 순위 · 주야 기준 · 촬영 시각 해석)은 나중에 바뀔 수 있으므로
화면 문구와 저장 값을 분리해 두었다. 문구만 바꿀 때는 여기 한 줄만 고치면 된다.
"""

# 촬영일시 출처 — meta(영상 컨테이너) · exif(사진) · mtime(파일 수정 시각) ·
# manual(사람이 입력) · legacy(S2 이전에 이미 들어 있던 값, 출처 모름)
SHOT_SRC = ("meta", "exif", "mtime", "manual", "legacy")

MEDIA_KINDS = ("video", "photo")

# 조사기록(observations) 한 행이 어떻게 확정됐는지
#   legacy = S2 이전에 확정된 영상을 옮겨 온 것(개별/일괄 구분 불가)
OBS_SOURCES = ("manual", "batch", "scan", "import", "legacy")

# 변경 이력(change_log) 대상 — 이력 · 되돌리기 · 감사를 한 표로
CHANGE_ENTITIES = ("observation", "video", "detection", "best_photo", "shot", "hold", "row")   # row = 기준정보 · 설정(0928)

# 업로드(수거 회차) 단계. 화면 순서: 확인 → 전송 → 정리 → 판독 대기 → AI 판독 → 완료
#   stopped = [판독 중지] 뒤 「이어서 판독」을 기다리는 상태(목업 N-3)
UPLOAD_STATUS = ("pending_check", "waiting", "transferring", "organizing", "queued",
                 "inferring", "done", "error", "stopped")      # 0927b: waiting = 업로드 대기(다른 업로드를 올리는 중)

# 학습 후보 수집 사유 5종과 상태 (UI 기획안 · 기술참고 §3-2)
TRAIN_REASONS = ("wrong", "unsure", "newsp", "fp", "miss")
TRAIN_STATUS = ("pending", "selected", "excluded", "trained")

# 보류 사유 4종 — 저장은 코드, 화면에는 문구.
# 확정(2026-09-22): 「메모 없음」 = 위 세 가지에 들지 않는, 사유를 따로 적지 않은 보류.
#   목업 보류함에서도 이 사유의 행은 요청 메모가 비어 있다. 메모는 어느 사유든 선택 입력.
HOLD_REASONS = {
    "quality": "화질 불량",
    "partial": "일부만 촬영됨",
    "count":   "개체수 판정 어려움",
    "other":   "메모 없음",
}
HOLD_RESOLUTIONS = ("confirmed", "released", "canceled")
HOLD_STALE_DAYS = 4            # 보류함에서 경과 N일 이상은 주의 색

# 0831 화면(review2.js HOLD_REASONS 6종) → 새 4종
HOLD_REASONS_LEGACY = {
    "야간 화질 불량": "quality",
    "수상/부분 가림": "partial",
    "개체수 판단 어려움": "count",
    "종 판정 불가": "other",
    "보호종 의심 — 전문가 확인": "other",
    "기타": "other",
}

# 등급 순위(작을수록 높음) — 가안 I > II > 천연기념물 > 관찰종. 「해당없음」은 순위 없음
GRADE_RANK = {"I": 1, "II": 2, "천연기념물": 3, "관찰종": 4}

# 낮/밤 — 대표 프레임 채도(HSV S) 평균의 중앙값이 이 값 미만이면 야간(IR 흑백)
# org_settings 에 'night_sat_threshold' 가 있으면 그 값이 우선한다(미리 넣지 않는다 —
# 넣어 두면 기관 정보 화면에 날것의 키로 보인다)
NIGHT_SAT_THRESHOLD = 15.0

# MP4 · MOV 의 creation_time 해석.
# 규격은 UTC 이지만 센서카메라는 현지 시각을 그대로 적는다(2026-09-22 확인:
# Bushnell CORE .MOV · Browning .MP4 모두 화면에 찍힌 시각과 같음). True = 변환하지 않음.
# org_settings 'shot_mp4_local' = '0' 이면 UTC 로 보고 현지 시각으로 바꾼다.
MP4_TIME_IS_LOCAL = True

# ---- S3: 업로드 · 자동 정리 ----
# 업로드 파일 한 줄의 상태: 대기 → 복사됨 → 판독됨 / 중복(건너뜀) / 실패 / 확인 안 한 폴더라 취소
UPLOAD_FILE_STATUS = ("pending", "copied", "done", "dup", "failed", "canceled")
UPLOAD_STORAGE = ("copy", "ref")   # 2026-09-22 결정: 복사(앱 저장소 work/media)
UPLOAD_STORAGE_DEFAULT = "copy"
# 업로드 입력 경로를 [설정 → 시스템]의 입력 폴더로 제한할지 (0831 POST /api/runs 와 같은 가드).
# 2026-09-22 결정: 현재 배포 대상은 보안 문제가 없는 고객이라 기본 꺼짐.
# config.yaml policy.upload_restrict_roots: true 로 켠다.
UPLOAD_RESTRICT_ROOTS = False

# 업로드 전 날짜 점검 (2026-09-22 3차 — 센서카메라는 영상 간격이 길어야 2주, 보통 하루에도 여러 편)
# 기준은 두 가지뿐이다: ① 03-1 에서 확인한 설치 기간 ② 영상 사이 간격 14일.
DEPLOY_EDGE_DAYS = 1                      # 0927 03-1: 첫 · 마지막 영상이 설치일 · 수거일과 이보다 멀면 경고(가안 — 설치 · 수거하는 날 보통 찍힘)
CHECK_MAX_GAP_DAYS = 14                   # 이보다 벌어지면 묶음이 끊긴다(= 날짜가 동떨어짐) · 설치 기간 안에서는 「영상 없는 기간」
CHECK_ORDER_BACK_H = 1                    # 파일 번호가 이어지는데 촬영 시각이 1시간 넘게 거꾸로 = 도중에 시계가 바뀜
CHECK_ORDER_MAX_STEP = 3                  #   「이어진 번호」 = 번호 차이 3 이하(IMG_0012 → IMG_0013)
CHECK_SAT_SAMPLES = 40                    # 밤낮 대조용으로 폴더마다 첫 프레임을 읽는 파일 수(시각순 고르게)
CHECK_DAY_ALT = 10.0                      # 태양 고도 10° 이상 = 확실한 낮, -12° 이하 = 확실한 밤(그 사이는 보지 않음)
CHECK_NIGHT_ALT = -12.0
CHECK_DAY_COLOR_SAT = 25.0                # 채도 25 이상 = 컬러(주간) 화면. 15 미만(NIGHT_SAT_THRESHOLD) = 적외선 흑백
CHECK_DAYNIGHT_MIN = 4                    # 확실한 낮/밤 표본이 4편 이상이고
CHECK_DAYNIGHT_SHARE = 0.4                #   그중 40% 이상이 시각과 반대 화면이면 「시계가 몇 시간 어긋남」
# 점검 결과 등급: block = 고쳐야 올릴 수 있음 · fix = 보정 권장(보고 그대로 확인 가능) · warn = 알림만
CHECK_LEVELS = ("block", "fix", "warn")

# 「자동 처리 가능」 기본 조건 (일괄 처리 06 기본값 · STATUS 결정 16)
AUTO_MIN_CONF = 0.70
AUTO_INCLUDE_EMPTY = True
AUTO_INCLUDE_MAMMAL = False

# 썸네일 (UI 기획안 「썸네일 로딩 전략」)
THUMB_W, THUMB_H, THUMB_Q = 320, 180, 70

# ---- S4 ----
# 학습 후보 자동 수집(UI 기획안 「학습 후보 자동 수집」)
TRAIN_UNSURE_CONF = 0.70          # 같은 종으로 확정됐지만 AI 확신이 이보다 낮으면 「헷갈린 장면」
TRAIN_MIN_PX = 32                 # 박스 짧은 변이 이보다 작으면 제외
TRAIN_FRAMES_PER_TRACK = 3        # 한 개체(트랙)에서 서로 가장 다른 프레임 최대 N장
TRAIN_DUP_BITS = 3                # 이미지 지문(dHash 64비트) 차이가 이 이하면 같은 장면(가안 — S7 에서 DINOv3 97%)
TRAIN_REASON_RANK = {"wrong": 5, "newsp": 4, "unsure": 3, "fp": 2, "miss": 1}
# 마이페이지 작업 세션: 내 동작 사이가 이보다 벌어지면 새 세션(가안)
SESSION_GAP_MIN = 30
# 계절 = 24절기(결정 13). 절입일은 해마다 하루쯤 달라지나 통계 칸 나눔에는 근사로 충분하다(가안)
#   입춘 2/4 · 입하 5/5 · 입추 8/7 · 입동 11/7 — 입춘 전(1월 ~ 2/3)은 앞 해 겨울
SEASON_BOUNDS = [("02-04", "봄"), ("05-05", "여름"), ("08-07", "가을"), ("11-07", "겨울")]
