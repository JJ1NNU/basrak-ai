"""S7: CamTrap GPU 추론 서버 — 고객 PC(exe)가 프레임을 보내면 GPU 로 검출 · 특징값 · kNN 표를 돌려준다.

앱(app/)과 같은 저장소에 있지만 따로 실행한다: `python -m gpu_server.launcher`
판독 규칙(스무딩 · 우세종 · 비침 · 신뢰도)은 PC 쪽(app/pipeline.py)에 그대로 있고,
여기서는 GPU 가 필요한 1단계(RealPipeline._detect · _grow_nms · _embed_votes)와
학습(참조 DB 새 버전 만들기 · 검증 · 적용)만 한다(C3: 동기화 사본 /v1/sync 는 없앰 — 서버가 원본).

C1(서버 중심): 설정 mode: server(기본)면 같은 프로세스 · 같은 포트에 웹 앱(app/ — 화면 · DB · 로그인 ·
보관소 · 수신 API · 판독 작업자)까지 띄운다. 판독 작업자는 이 엔진을 잠금 안에서 함께 쓴다. mode: gpu = 예전(판독 API 만).
"""
SERVER_VERSION = "c3.29"


def _vendor():
    """업데이트 zip 의 vendor/(python-multipart · openpyxl 등 순수 파이썬). GPU 파이썬에 설치된 것이 먼저.
    starlette 가 처음 import 될 때 multipart 를 찾으므로 fastapi 보다 먼저 경로에 넣어야 한다."""
    import sys
    from pathlib import Path
    v = Path(__file__).resolve().parent.parent / "vendor"
    if v.is_dir() and str(v) not in sys.path:
        sys.path.append(str(v))


_vendor()
