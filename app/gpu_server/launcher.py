"""GPU 서버 실행기 — 설치 때 C:\\camtrap-gpu\\run_server.py 로 복사해 두고 바꾸지 않는다.

C:\\camtrap-gpu\\
  run_server.py        이 파일(작업 스케줄러가 부팅 때 실행)
  current.txt          지금 쓰는 코드 이름(releases 아래 폴더)
  pending.txt          다음에 켤 코드(원격 업데이트 · 되돌리기가 씀)
  releases.txt         켰던 코드 기록
  broken.txt           켜자마자 죽어서 되돌린 코드
  releases\\<이름>\\   gpu_server\\ · app\\
  data\\               server_config.yaml · versions\\ · app\\(DB) · logs\\

서버가 끝나면: 코드 3 = 다시 켜기(업데이트 · 재시작) / 새 코드가 60초 안에 죽음 = 이전 코드로 되돌림 /
그 밖 = 10초 뒤 다시 켜기.
"""
import os, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
LOGS = DATA / "logs"


def _read(name):
    p = ROOT / name
    return p.read_text(encoding="utf-8").strip() if p.exists() else ""


def _write(name, text):
    (ROOT / name).write_text(text, encoding="utf-8")


def _log(msg):
    LOGS.mkdir(parents=True, exist_ok=True)
    with open(LOGS / "launcher.log", "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")


def _open_log():
    LOGS.mkdir(parents=True, exist_ok=True)
    p = LOGS / "server.log"
    if p.exists() and p.stat().st_size > 20 * 2**20:
        old = LOGS / "server.1.log"
        if old.exists():
            old.unlink()
        p.rename(old)
    return open(p, "ab")


def main():
    prev = None
    while True:
        switched = False
        pend = _read("pending.txt")
        if pend and (ROOT / "releases" / pend).exists():
            prev = _read("current.txt") or None
            _write("current.txt", pend)
            (ROOT / "pending.txt").unlink()
            with open(ROOT / "releases.txt", "a", encoding="utf-8") as f:
                f.write(pend + "\n")
            switched = True
            _log(f"코드 전환 {prev} → {pend}")
        cur = _read("current.txt")
        rel = ROOT / "releases" / cur
        if not cur or not rel.exists():
            _log(f"코드 폴더가 없습니다: {rel}")
            time.sleep(30)
            continue
        env = dict(os.environ, CAMTRAP_GPU_ROOT=str(ROOT), PYTHONIOENCODING="utf-8",
                   CAMTRAP_GPU_CONFIG=str(DATA / "server_config.yaml"), PYTHONPATH=str(rel))
        # conda 환경의 파이썬을 활성화 없이 부르면 DLL(torch · numpy)을 못 찾는 일이 있어 경로를 앞에 붙인다
        d = Path(sys.executable).parent
        extra = [d, d / "Library" / "mingw-w64" / "bin", d / "Library" / "usr" / "bin", d / "Library" / "bin",
                 d / "Scripts"]
        env["PATH"] = os.pathsep.join(str(p) for p in extra if p.exists()) + os.pathsep + env.get("PATH", "")
        log = _open_log()
        t0 = time.time()
        _log(f"시작 {cur}")
        try:
            code = subprocess.call([sys.executable, "-u", "-m", "gpu_server.server"], cwd=str(rel),
                                   env=env, stdout=log, stderr=subprocess.STDOUT)
        finally:
            log.close()
        alive = time.time() - t0
        _log(f"종료 코드 {code} ({alive:.0f}초)")
        if code == 3:
            continue
        if switched and prev and alive < 60:
            _log(f"새 코드가 {alive:.0f}초 만에 멈춤 → {prev} 로 되돌림")
            with open(ROOT / "broken.txt", "a", encoding="utf-8") as f:
                f.write(cur + "\n")
            _write("pending.txt", prev)
            continue
        time.sleep(10)


if __name__ == "__main__":
    main()
