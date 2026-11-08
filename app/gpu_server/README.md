# gpu_server — S7 GPU 추론 서버

GPU 컴퓨터에서 도는 별도 프로그램. 고객 PC 앱(`inference.backend: remote`)이 프레임 JPEG 를 보내면
`app.pipeline.RealPipeline` 의 1단계(SAM3 검출 · DINOv3 특징값 · kNN 표)만 돌려 돌려준다. 판독 규칙은 PC 쪽 그대로.

| 메서드 | 경로 | 키 | 쓰는 곳 |
|---|---|---|---|
| GET | /v1/health | 없음 | 상태 · GPU · 사용 중 버전 · 대기 수 · 운영 시간 |
| GET | /v1/model | client | 종 목록(classes) · 버전 · 종별 장면 수 |
| POST | /v1/jobs | client | 판독(프레임 ≤64장) → job_id |
| GET · DELETE | /v1/jobs/{id} | client | 결과 조회(폴링) · 취소 |
| POST | /v1/neighbors | client | 크롭 → 가장 비슷한 학습 장면 k개 · 최대 유사도(17 학습 후보 카드 · 97% 중복) |
| GET | /v1/refs/{버전}/{번호}.jpg | client | 학습으로 넣은 장면 그림 |
| GET | /v1/versions | client | 버전 목록(16 AI 성장 기록 · 18 모델 버전) |
| POST | /v1/versions | admin | 학습 = 새 후보 버전(신규 2장당 가장 오래된 1장 제거) → job |
| POST | /v1/evaluate | admin | 검증 = 버전별 종별 정답률 → job |
| POST | /v1/versions/{v}/activate | admin | 적용 · 되돌리기 |
| DELETE | /v1/versions/{v} | admin | 적용 안 함(후보 삭제) |
| POST | /v1/admin/update | admin | 코드 zip → 다시 켜기(60초 안에 죽으면 자동 복구) |
| POST | /v1/admin/rollback · restart | admin | 이전 코드로 · 다시 켜기 |
| GET | /v1/admin/logs · info | admin | 로그 · 상태 |

설치: `camtrap_gpu_install\install.bat`(C:\camtrap-gpu, 작업 스케줄러 부팅 시작, Cloudflare 터널).
시험(클라우드): 모의 엔진 `engine: mock`.
