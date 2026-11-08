"""0928(사용자 03:00): 프로그램 창의 [X]로 닫으면 프로그램은 꺼지지 않고 창만 사라진다(올리기 · 원본 정리는 뒤에서 계속).
그것을 알려 준다 — 화면은 켜져 있는 동안 2초마다 alive, 창이 닫힐 때(pagehide) closing 을 보낸다.
closing 뒤 CLOSE_WAIT 초 안에 어느 창에서도 alive 가 오지 않으면(새로 고침 · 다른 창이 아님) 윈도우 알림 창을 띄운다.
[프로그램 종료](shutdown) · [업데이트] 중에는 화면이 closing 을 보내지 않는다."""
import logging
import os
import threading
import time

CLOSE_WAIT = 6.0
MSG = ("프로그램이 종료되지 않고 창만 사라집니다.\n"
       "종료를 원하시면 좌측 하단 [프로그램 종료] 버튼을 눌러주세요.\n\n"
       "창을 다시 열려면 바탕화면의 CamTrap 을 실행하세요.")
MSG_RECV = ("\n\n끌어다 놓은 파일을 받는 중에 창을 닫아 받기가 멈췄습니다.\n"
            "창을 다시 연 뒤 그 폴더를 다시 끌어다 놓아 주세요.")
_state = {"alive": 0.0, "closing": 0.0, "showing": False, "recv": False}
_lock = threading.Lock()
SHOWN = []                      # 시험용 — 띄운 때(리눅스에서는 알림 창 대신 기록만)
log = logging.getLogger("closewatch")


def alive():
    _state["alive"] = time.time()


def closing(recv=False):
    t = time.time()
    _state["closing"] = t
    _state["recv"] = bool(recv)
    threading.Timer(CLOSE_WAIT, _check, args=(t,)).start()


def _check(t):
    if _state["closing"] != t or _state["alive"] > t + 0.3:   # 새로 고침 · 다른 창이 살아 있음(닫기 직전에 보낸 alive 는 빼고)
        return
    with _lock:
        if _state["showing"]:
            return
        _state["showing"] = True
    try:
        msg = MSG + (MSG_RECV if _state["recv"] else "")
        SHOWN.append(msg)
        log.info("프로그램 창이 닫힘 — 프로그램은 켜져 있음(알림 창)")
        if os.name == "nt":
            import ctypes
            # MB_OK | MB_ICONINFORMATION | MB_SETFOREGROUND | MB_TOPMOST
            ctypes.windll.user32.MessageBoxW(None, msg, "CamTrap", 0x0 | 0x40 | 0x10000 | 0x40000)
    except Exception:
        log.exception("알림 창을 띄우지 못함")
    finally:
        _state["showing"] = False
