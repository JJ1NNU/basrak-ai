"""0928(사용자 #18 · 100GB 업로드): 올리는 동안(원본 복사 · 서버로 프레임 보내기) 윈도우가 절전 모드로 들어가지 않게 한다.
화면은 꺼져도 된다(시스템만 깨어 있음). 다 보내면 원래대로(서버 판독을 기다리는 동안은 절전해도 됨 — 켜지면 이어서 따라감).
윈도우가 아니면 아무것도 하지 않는다."""
import os
import threading
import time

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
_started = False


def start() -> bool:
    global _started
    if os.name != "nt" or _started:
        return False
    _started = True
    threading.Thread(target=_loop, daemon=True, name="keep-awake").start()
    return True


def _busy() -> bool:
    from .db import connect
    from .uploads import uploading
    from . import drop
    if drop.active():                  # 0928(03:03): 끌어다 놓은 파일을 받는 동안도
        return True
    conn = connect()
    try:
        return uploading(conn)
    finally:
        conn.close()


def _loop():
    import ctypes
    set_state = ctypes.windll.kernel32.SetThreadExecutionState
    on = False
    while True:
        try:
            busy = _busy()
        except Exception:
            busy = False
        if busy:
            set_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)       # 30초마다 다시 알려도 된다
        elif on:
            set_state(ES_CONTINUOUS)
        on = busy
        time.sleep(30)
