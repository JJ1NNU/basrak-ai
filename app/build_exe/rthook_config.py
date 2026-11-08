"""PyInstaller 런타임 훅 — exe 옆의 config.yaml 을 쓰도록 한다.

app/config.py 는 ROOT = Path(__file__).parent.parent 로 config.yaml 을 찾는데,
exe 로 묶으면 그 경로가 번들 내부(_internal)가 되어 사용자가 수정할 수 없다.
그래서 exe 와 같은 폴더에 config.yaml 이 있으면 그쪽을 쓰도록 환경변수를 미리 넣는다.
(app.config 가 import 되기 전에 실행된다)
"""
import os
import sys

if getattr(sys, "frozen", False):
    exe_dir = os.path.dirname(sys.executable)
    side = os.path.join(exe_dir, "config.yaml")
    if os.path.exists(side):
        os.environ.setdefault("CAMTRAP_CONFIG", side)
