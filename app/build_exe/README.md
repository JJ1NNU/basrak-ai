# CamTrap Review — exe 만들기

실행 파일은 두 가지입니다. 조사원에게 보내는 것은 **CamTrap 설치 파일** 하나입니다.

| exe | 쓰는 곳 | spec · 빌드 |
|---|---|---|
| **CamTrap** — 설치 파일 `CamTrap_설치.exe` | 조사원 PC — 업로드 · 검수 · 조사기록 · 모니터링 · 설정을 이 프로그램 하나로 | `CamTrapAgent.spec` · `CamTrapAgentSetup.spec` · `빌드_설치파일.bat` |
| 뷰어 `CamTrapViewer.exe` | 결과 검토만(서버 없이) | `CamTrapViewer.spec` · `빌드.bat` |

## CamTrap 프로그램 (S8 · 0927) — 설치 파일 하나로 배포

조사원은 **8010 웹을 따로 열지 않습니다.** 프로그램을 켜면 같은 화면이 프로그램 창(주소창 없는 Edge · Chrome 앱 창)으로 열리고,
그 안에서 업로드부터 검수 · 조사기록 · 모니터링 · 설정까지 합니다.

| 일 | 어디서 |
|---|---|
| 로그인 · 폴더 올리기 · 날짜 점검 · 원본 보관 · 프레임 뽑기 · 원본 자동 정리 | 이 PC(원본은 이 PC 밖으로 나가지 않음) |
| AI 판독 · 검수 결과 · 조사기록 · 모니터링 · 계정 · 카메라 | 서버(8010) — 프로그램이 대신 주고받음 |

8010 웹은 관리 · 비상용으로 그대로 둡니다(서버 PC에서 바로 보거나, 프로그램을 설치하지 않은 PC에서 결과만 볼 때).

**PC는 두 종류입니다. 조사원이 할 일은 설치 파일을 더블클릭하는 것뿐입니다.**

| | 만드는 PC (한 번만) | 조사원 PC (쓰는 사람) |
|---|---|---|
| 누구 | 개발 · 관리 담당 한 사람 | 조사원 모두 |
| 필요한 것 | 파이썬 3.10 이상 · 이 저장소 폴더 | **없음**(파이썬 · 다른 프로그램 설치 안 함) |
| 하는 일 | `빌드_설치파일.bat` 실행 → 설치 파일 **`CamTrap_설치.exe`** 하나가 생김 | 받은 설치 파일 더블클릭 → [예] → 끝 |
| 다시 할 때 | 코드 · 서버 주소가 바뀌었을 때만 | 새 설치 파일을 받으면 다시 더블클릭(= 업데이트) |

### 조사원 PC — 설치 · 사용

1. `CamTrap_설치.exe` 더블클릭
   - 처음 한 번 「Windows의 PC 보호」 창이 뜨면 **[추가 정보] → [실행]** (서명하지 않은 사내 프로그램이라 뜨는 창)
2. 「설치할까요?」 → **[예]** — 1분쯤 걸립니다(관리자 권한 필요 없음)
3. 바탕화면에 **「CamTrap」** 아이콘이 생기고, 프로그램 창이 열립니다
4. **서버 계정**(8010 에서 쓰는 아이디 · 비밀번호)으로 로그인 → 작업 화면에서 폴더를 올리고, 판독이 끝나면 [검수 시작]
5. 끌 때는 화면 왼쪽 아래 **[프로그램 종료]**(창만 닫으면 뒤에서 계속 켜져 있어 보내던 영상을 마저 보냄). 다시 켤 때는 바탕화면 아이콘

- 설치 위치: `%LOCALAPPDATA%\CamTrapAgent` (원본 복사본 · 이 PC 기록은 그 안 `work\`)
- **업데이트**: 새 설치 파일을 받아 똑같이 더블클릭. `work\`(원본 복사본 · 보내던 기록)와 `config.yaml`(서버 주소)은 그대로 둡니다. 켜져 있으면 끌지 묻습니다. 옛 「CamTrap 올리기 도구」 아이콘은 지우고 「CamTrap」 아이콘으로 바꿉니다
- **제거**: 시작 메뉴 「CamTrap 제거」 — 프로그램만 지우고 `work\`는 남깁니다(원본 복사본 보호)

### 만드는 PC — 설치 파일 만들기

1. 파이썬 3.10 이상 설치(3.14 로 빌드 확인)
2. 서버 주소 확인: `build_exe\agent_config.yaml` 의 `agent.server_url` (지금 8010 서버)
3. `build_exe\빌드_설치파일.bat` 더블클릭 — 필요한 패키지 설치 → 프로그램 빌드 → 설치 파일 만들기까지 자동(10분 안팎)
   - 이 PC의 기본 파이썬에 torch 같은 판독 패키지가 깔려 있으면 설치 파일이 커질 수 있습니다. 그럴 때는 저장소 **밖**에 깨끗한 가상환경을 만들어 그 명령 프롬프트에서 bat 실행:

     ```
     python -m venv %USERPROFILE%\.venv-camtrap-agent
     %USERPROFILE%\.venv-camtrap-agent\Scripts\activate
     cd /d <저장소 폴더>
     build_exe\빌드_설치파일.bat
     ```

4. 결과: **`dist\CamTrap_설치.exe`** (약 100MB) → USB · 메일 · 공유 폴더로 조사원에게

**만드는 PC에 생기는 것**(프로그램이 설치되지는 않음)
- 파이썬에 패키지만 추가: pyinstaller · fastapi · uvicorn · PyYAML · pydantic · python-multipart · opencv-python-headless · numpy · pillow · openpyxl
- 저장소 폴더 안 `build\`(중간 파일 — 지워도 됨) · `dist\CamTrapAgent\`(설치 파일에 들어간 프로그램 폴더 — 확인용, 지워도 됨) · **`dist\CamTrap_설치.exe`**(배포할 것). 둘 다 git 에는 안 올라감
- 이 PC에서도 프로그램을 쓰려면 설치 파일을 똑같이 실행
- 로그의 `WARNING: Hidden import "tzdata" not found` 는 무시해도 됨(앱이 쓰지 않음)

만드는 순서(bat 안): `CamTrapAgent.spec`(프로그램 폴더 `dist\CamTrapAgent\`) → `agent_payload.py`(그 폴더를 `build\agent_payload.zip` 으로) → `CamTrapAgentSetup.spec`(설치 프로그램 `agent_setup.py` + 묶음 = 한 파일).
프로그램에는 opencv · numpy · Pillow 가 들어가고(프레임 뽑기 · JPEG · 썸네일) torch · ultralytics · transformers 는 넣지 않습니다(판독은 서버).

### 문제가 생기면

| 증상 | 할 일 |
|---|---|
| 로그인이 안 됨 | 서버(8010)가 켜져 있는지 · 그 계정이 서버에 있는지 · 잠기지 않았는지(서버 관리자 화면) |
| 「서버에 연결할 수 없습니다」 | 인터넷 연결 · 서버 PC가 켜져 있는지. 이 PC 일(폴더 올리기 준비)은 그대로 되고, 보내기는 서버가 돌아오면 [이어서 판독] |
| 프로그램 창 대신 브라우저 탭으로 열림 | Edge · Chrome 이 없는 PC — 그대로 써도 됨 |
| 올리다 멈춤 | 프로그램을 다시 켜면 보내던 업로드를 이어서 보냅니다 |
| 「설치하지 못했습니다」 | 프로그램을 [프로그램 종료]로 끄고 설치 파일을 다시 실행 |
| 서버 주소가 바뀜 | 조사원 PC: `%LOCALAPPDATA%\CamTrapAgent\config.yaml` 의 `server_url` 을 고치거나, 만드는 PC에서 `agent_config.yaml` 을 고쳐 설치 파일을 다시 만들어 보냄(새로 설치하는 PC부터 적용) |
| 빌드 중 `No module named cv2` | 만드는 PC 파이썬에 `opencv-python-headless` 가 없던 것 — bat 을 다시 실행 |

---

## 뷰어 exe

결과 **검토 전용** 실행파일을 만드는 키트입니다.
추론 스택(torch / ultralytics / transformers / opencv)을 통째로 빼서
**50~90MB** 수준으로 나옵니다. (전체 앱을 그대로 묶으면 4~5GB)

### 되는 것 / 안 되는 것

| 기능 | 뷰어 exe |
|---|---|
| 결과 검토 (종별 탭, 프레임, 박스, 이상종 필터) | O |
| 기존 결과 폴더 가져오기 (summary.json + frames/) | O |
| 보고서(엑셀/CSV) 출력 | O |
| 내보내기 (종별 이름 정리) | O |
| 로그인/권한, 작업 기록 | O |
| **[① 실행] — 새 영상 추론** | **X** |
| 벡터 승인 시 실제 임베딩 계산 | X (절차만) |

앱이 torch 등을 함수 안에서만 import 하므로 가능한 구성입니다.
리눅스 서버에서 추론 라이브러리가 하나도 없는 환경으로 실제 검증했습니다
(`run.py --check` 통과, 검토 API 정상 응답).

### 빌드 (윈도우에서만 가능)

PyInstaller는 크로스 컴파일을 지원하지 않습니다.
**윈도우 exe는 반드시 윈도우 PC에서** 만들어야 합니다.

1. 윈도우 PC에 Python 3.10~3.12 설치
2. `camtrap_app` 폴더 전체를 복사
3. 필수 5개만 설치 — 추론 패키지는 설치하지 마세요 (exe가 커집니다)

   ```
   pip install fastapi "uvicorn[standard]" PyYAML pydantic python-multipart
   ```

4. `build_exe\빌드.bat` 더블클릭

결과: `dist\CamTrapViewer\CamTrapViewer.exe`

### 배포 방법

`dist\CamTrapViewer\` 폴더를 통째로 압축해서 전달합니다.
받는 쪽은 압축을 풀고 `CamTrapViewer.exe` 를 실행하면 브라우저가 열립니다.

**같이 보내야 하는 것**

- 결과 폴더 (`summary.json` + `frames/`) — 앱의 [기존 결과 가져오기] 로 엽니다
- 또는 `work/camtrap.db` 와 `work/frames/` — `config.yaml` 의 `base_dir` 를 그쪽으로 맞춥니다

**config.yaml**

exe 옆의 `config.yaml` 이 우선 적용됩니다 (`rthook_config.py` 가 처리).
받는 사람은 이 파일의 `base_dir` 한 줄만 자기 PC 경로로 바꾸면 됩니다.

## 파일

| 파일 | 역할 |
|---|---|
| `CamTrapViewer.spec` | PyInstaller 빌드 설정 (제외 목록·hidden import) |
| `rthook_config.py` | exe 옆 config.yaml 을 쓰게 하는 런타임 훅 |
| `빌드.bat` | 뷰어 빌드 자동 실행 |
| `CamTrapAgent.spec` | CamTrap 프로그램 빌드 설정(app 전체 + opencv · numpy · Pillow, torch 제외) |
| `agent_config.yaml` | 프로그램 기본 설정(mode: agent · 서버 주소) — 빌드 때 exe 옆 `config.yaml` 로 복사 |
| `agent_payload.py` | 프로그램 폴더를 설치 파일용 묶음(zip)으로 |
| `agent_setup.py` · `CamTrapAgentSetup.spec` | 설치 프로그램(설치 · 업데이트 · 바로가기 · 제거.bat) — 한 파일로 |
| `빌드_설치파일.bat` | 위 전부를 차례로 — 결과 `dist\CamTrap_설치.exe` |

## 문제가 생기면(뷰어 · 공통)

- `ModuleNotFoundError` → `.spec` 의 `hidden` 목록에 해당 모듈 추가
- exe 가 수 GB → 추론 패키지가 설치된 환경에서 빌드된 것.
  깨끗한 가상환경(venv)을 만들고 위 5개만 설치한 뒤 다시 빌드
- 실행 직후 창이 닫힘 → 명령 프롬프트에서 직접 실행해 메시지 확인
