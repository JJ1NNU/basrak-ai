"""CamTrap Review 실행기
=========================================================
python run.py            일반 실행 (점검 -> 서버 -> 브라우저)
python run.py --check    실행 전 점검만 하고 종료
python run.py --port N   다른 포트로 실행
python run.py --host 0.0.0.0   같은 네트워크의 다른 PC에서 접속 허용
python run.py --no-browser     브라우저 자동 열기 끄기
python run.py --reload         (개발용) 코드 수정 시 자동 재시작
=========================================================
문제가 생기면 이 창의 메시지와 로그 파일(work/logs/)을 확인하세요.
"""
import sys, os, argparse, socket, threading, traceback
import importlib.util
import logging, logging.handlers
from pathlib import Path

from app import __version__ as APP_VERSION   # app/__init__.py 만 읽음 (의존성 없음)

MIN_PYTHON = (3, 10)
CORE_PACKAGES = [           # (import 이름, pip 설치 이름)
    ("fastapi",   "fastapi"),
    ("uvicorn",   "uvicorn[standard]"),
    ("yaml",      "PyYAML"),
    ("pydantic",  "pydantic"),
    ("multipart", "python-multipart"),
]
GPU_PACKAGES = [
    ("torch",        "torch"),
    ("ultralytics",  "ultralytics"),
    ("transformers", "transformers"),
    ("cv2",          "opencv-python-headless"),
    ("PIL",          "pillow"),
    ("numpy",        "numpy"),
]
CLOUD_SYNC_MARKS = ("onedrive", "dropbox", "google drive", "googledrive")
BROWSER_WAIT_SEC = 40       # 서버 준비를 기다리는 최대 시간


# ------------------------------------------------------------------
# 출력 도우미
# ------------------------------------------------------------------
def _setup_console():
    """Windows 콘솔에서 한글이 깨지지 않게 UTF-8 로 전환"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def step(idx, total, label, result, details=None):
    print(f" [{idx}/{total}] {label:<14} {result}")
    for line in details or []:
        print(f"         {line}")


def fail_exit(reason, fixes=None):
    """실행 불가 - 원인과 해결 방법을 보여주고 종료"""
    print()
    print("=" * 58)
    print(f"  실행할 수 없습니다: {reason}")
    for f in fixes or []:
        print(f"  해결: {f}")
    print("=" * 58)
    _pause_if_interactive()
    sys.exit(1)


def _pause_if_interactive():
    """더블클릭 실행 시 창이 바로 닫히지 않게 대기"""
    if sys.platform == "win32" and sys.stdin and sys.stdin.isatty():
        try:
            input("\n엔터 키를 누르면 창이 닫힙니다...")
        except Exception:
            pass


# ------------------------------------------------------------------
# 실행 전 점검
# ------------------------------------------------------------------
def check_python():
    v = sys.version_info
    if v < MIN_PYTHON:
        step(1, 7, "파이썬 버전", f"실패 ({v.major}.{v.minor})")
        fail_exit(f"파이썬 {MIN_PYTHON[0]}.{MIN_PYTHON[1]} 이상이 필요합니다 (현재 {v.major}.{v.minor})",
                  ["https://python.org 에서 최신 버전을 설치한 뒤 다시 실행하세요"])
    step(1, 7, "파이썬 버전", f"OK ({v.major}.{v.minor}.{v.micro})")


def check_packages():
    missing = [pip for mod, pip in CORE_PACKAGES if importlib.util.find_spec(mod) is None]
    if missing:
        step(2, 7, "필수 패키지", "실패")
        fail_exit("필수 패키지가 설치되지 않았습니다: " + ", ".join(missing),
                  ["명령창에서  pip install -r requirements.txt  를 실행하세요"])
    step(2, 7, "필수 패키지", "OK")


def load_config():
    """config.yaml 을 읽는다. 문법 오류 등을 사람 말로 안내"""
    try:
        from app.config import cfg, CONFIG_PATH
        _ = cfg.base_dir, cfg.host, cfg.port   # 필수 항목 접근해 미리 검증
        step(3, 7, "설정 파일", f"OK ({Path(CONFIG_PATH).name})")
        return cfg
    except FileNotFoundError as e:
        step(3, 7, "설정 파일", "실패")
        fail_exit(f"설정 파일을 찾을 수 없습니다: {e.filename}",
                  ["config.yaml 이 run.py 와 같은 폴더에 있는지 확인하세요"])
    except KeyError as e:
        step(3, 7, "설정 파일", "실패")
        fail_exit(f"config.yaml 에 필수 항목이 없습니다: {e}",
                  ["config.yaml 의 server: host / port 항목을 확인하세요"])
    except Exception as e:   # yaml.YAMLError 포함
        step(3, 7, "설정 파일", "실패")
        fail_exit(f"config.yaml 을 읽는 중 오류가 났습니다\n  {e}",
                  ["config.yaml 을 열어 들여쓰기나 콜론(:)이 잘못되지 않았는지 확인하세요",
                   "고치기 어려우면 백업해 둔 config.yaml 로 되돌리세요"])


def check_paths(cfg):
    """경로 점검 + 폴더 자동 생성 + 클라우드 동기화 경고"""
    try:
        cfg.ensure_dirs()
    except Exception as e:
        step(4, 7, "폴더/경로", "실패")
        fail_exit(f"작업 폴더를 만들 수 없습니다: {e}",
                  [f"config.yaml 의 base_dir({cfg.base_dir}) 경로가 올바른지, 쓰기 권한이 있는지 확인하세요"])

    warns = []
    for it in cfg.health():
        if not it["exists"]:
            if it["required"]:
                step(4, 7, "폴더/경로", "실패")
                fail_exit(f"{it['label']} 이(가) 없습니다: {it['path']}",
                          ["config.yaml 의 base_dir 경로를 확인하세요"])
            warns.append(f"- {it['label']} 없음: {it['path'] or '(설정 안 됨)'}"
                         + ("  <- 앱의 [설정] 화면에서 지정할 수 있습니다" if it["editable"] else ""))

    wd = str(cfg.work_dir).lower().replace("\\", "/")
    if any(m in wd for m in CLOUD_SYNC_MARKS):
        warns.append("! 작업 폴더가 클라우드 동기화(OneDrive 등) 안에 있습니다.")
        warns.append("  동기화 중 DB 파일이 잠기거나 손상될 수 있으니")
        warns.append("  base_dir 를 동기화되지 않는 폴더(예: C:/camtrap)로 옮기는 것을 권장합니다.")

    step(4, 7, "폴더/경로", "OK" if not warns else f"주의 {len([w for w in warns if w.startswith('-') or w.startswith('!')])}건", warns)
    return warns


def check_mode(cfg):
    """모의/실서버 모드와 GPU 파이프라인 전제조건"""
    if getattr(cfg, "is_agent", False):                  # C2: 올리기 도구 — 로그인 · 판독 · 검수는 서버
        url = cfg.agent["server_url"]
        try:
            from app.agent.client import ServerClient
            h = ServerClient(url, timeout=10).health()
            step(5, 7, "처리 모드", f"올리기 도구 — 서버 OK ({h.get('server')} · 모델 {h.get('version')})")
            return []
        except Exception as e:
            w = [f"- {e}",
                 f"  주소 {url or '(config.yaml agent.server_url 이 비어 있음)'} · 서버가 꺼져 있으면 로그인할 수 없습니다."]
            step(5, 7, "처리 모드", "올리기 도구 - 주의 1건", w)
            return w
    if getattr(cfg, "remote_inference", False):          # S7: 판독은 GPU 서버가 한다
        inf = cfg.inference
        try:
            from app.inference.remote import client_from
            h = client_from(inf).health()
            g = (h.get("gpu") or {}).get("name") or "?"
            if h.get("ok"):
                step(5, 7, "처리 모드", f"원격 GPU 서버 OK ({g} · 모델 {h.get('version')})")
                return []
            w = ["- GPU 서버가 아직 준비 중이거나 모델을 못 불러왔습니다: "
                 + ("불러오는 중" if h.get("loading") else str(h.get("error")))]
        except Exception as e:
            w = [f"- GPU 서버에 연결할 수 없습니다: {e}",
                 f"  주소 {inf.get('url') or '(설정 안 됨)'} · 운영 시간({'평일 09~18시'}) 밖이면 정상입니다.",
                 "  검수 · 조사기록 · 통계는 그대로 쓸 수 있고, 판독은 서버가 켜진 뒤 [이어서 판독]."]
        step(5, 7, "처리 모드", "원격 GPU 서버 - 주의 1건", w)
        return w
    if cfg.mock_pipeline:
        step(5, 7, "처리 모드", "모의(mock) - 실제 GPU 처리는 하지 않습니다")
        return []
    warns = []
    missing = [pip for mod, pip in GPU_PACKAGES if importlib.util.find_spec(mod) is None]
    if missing:
        warns.append("- GPU 처리용 패키지 누락: " + ", ".join(missing))
        warns.append("  이대로 실행하면 검토/내보내기는 되지만 '실행'은 실패합니다.")
        warns.append("  해결: pip install " + " ".join(missing))
    for label, p in (("DINOv3 폴더", cfg.dino_model_dir), ("SAM3 체크포인트", cfg.sam_checkpoint)):
        if not (p and Path(p).exists()):
            warns.append(f"- {label} 없음: {p or '(설정 안 됨)'}  <- 앱의 [설정] 화면에서 지정 가능")
    step(5, 7, "처리 모드", "실서버(GPU)" + ("" if not warns else f" - 주의 {len([w for w in warns if w.startswith('-')])}건"), warns)
    return warns


def check_korean_path(cfg):
    """S4: 7번째 — 한글 · 띄어쓰기 경로에서 영상 · 사진 열기 · 촬영일시 · 썸네일 · 복사.
    작업 폴더 안에 「한글 경로 점검 임시」를 만들어 해 보고 지운다. 실패해도 실행은 계속(주의로 알림)."""
    try:
        from app import pathcheck
        res = pathcheck.quick(cfg.work_dir)
        fixes = pathcheck.FIXES
    except Exception as e:
        res, fixes = [("점검 실행", False, f"{type(e).__name__}: {e}")], []
    bad = [(n, d) for n, ok, d in res if not ok]
    if not bad:
        step(7, 7, "한글 경로", f"OK ({len(res)}항목)")
        return []
    details = [f"- {n} 실패: {d}" for n, d in bad] + ["  " + f for f in fixes]
    step(7, 7, "한글 경로", f"주의 {len(bad)}건", details)
    return details


def _is_agent_cfg():
    try:
        from app.config import cfg
        return bool(getattr(cfg, "is_agent", False))
    except Exception:
        return False


def check_port(host, port, no_browser):
    """포트 사용 여부. 우리 앱이 이미 떠 있으면 브라우저만 열고 종료"""
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    with socket.socket() as s:
        s.settimeout(1)
        in_use = s.connect_ex((probe_host, port)) == 0
    if not in_use:
        step(6, 7, f"포트({port})", "OK")
        return port

    env = _our_app_env(probe_host, port)
    # 0826: "같은 실행 파일"이 떠 있을 때만 그 화면을 연다. 다른 빌드(예: 뷰어 exe 가 켜진 채
    #       GPU 포함판을 실행)면 아래로 내려가 다음 포트로 새로 뜬다 — 옛 앱에 붙어 모의 모드로 도는 사고 방지.
    if env and env.get("exe") == sys.executable:
        step(6, 7, f"포트({port})", "이미 실행 중")
        print()
        print(f"  CamTrap Review 가 이미 켜져 있습니다: http://{probe_host}:{port}")
        if not no_browser:
            open_ui(f"http://{probe_host}:{port}", _is_agent_cfg())
            print("  기존 화면을 브라우저로 열었습니다. 이 창은 닫아도 됩니다.")
        _pause_if_interactive()
        sys.exit(0)

    # 다른 프로그램(또는 다른 빌드의 CamTrap Review)이 점유 -> 빈 포트 자동 탐색
    who = (f"다른 CamTrap Review({env.get('env_name', '?')})" if env else "다른 프로그램")
    for p in range(port + 1, port + 11):
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex((probe_host, p)) != 0:
                step(6, 7, f"포트({port})", f"사용 중 -> {p} 로 자동 변경",
                     [f"- {who}이 {port} 포트를 쓰고 있어 {p} 포트로 실행합니다"])
                return p
    step(6, 7, f"포트({port})", "실패")
    fail_exit(f"{port}~{port+10} 포트가 모두 사용 중입니다",
              ["다른 프로그램을 종료하거나  python run.py --port 9000  처럼 다른 포트를 지정하세요"])


def _our_app_env(host, port):
    """그 포트에 CamTrap Review 가 떠 있으면 /api/env 응답(dict), 아니면 None"""
    try:
        import urllib.request, json
        with urllib.request.urlopen(f"http://{host}:{port}/api/env", timeout=2) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
            return d if "env_name" in d else None
    except Exception:
        return None


def _is_our_app(host, port):
    return _our_app_env(host, port) is not None


# ------------------------------------------------------------------
# 로그 / DB 복구 / 브라우저
# ------------------------------------------------------------------
def setup_logging(cfg, debug=False):
    """콘솔 + 파일(work/logs/, 자정마다 교체, 60일 보관)"""
    log_dir = cfg.work_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "camtrap.log"

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                            datefmt="%Y-%m-%d %H:%M:%S")
    fh = logging.handlers.TimedRotatingFileHandler(
        log_file, when="midnight", backupCount=60, encoding="utf-8")
    fh.setFormatter(fmt)
    handlers = [fh]
    # 창 없는(exe windowed) 모드에서는 stderr 가 없을 수 있다 — 파일 로그만 남긴다
    if sys.stderr:
        ch = logging.StreamHandler()
        ch.setFormatter(logging.Formatter("%(asctime)s %(message)s", datefmt="%H:%M:%S"))
        handlers.append(ch)

    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    root.handlers = handlers
    # 접속 로그는 파일에도 너무 시끄러우니 평소엔 경고만 (디버그 시 전부)
    logging.getLogger("uvicorn.access").setLevel(logging.DEBUG if debug else logging.WARNING)
    return log_file


def recover_stale_runs(cfg):
    """지난번 비정상 종료로 '처리 중' 에 멈춘 실행을 실패 처리"""
    if not cfg.db_path.exists():
        return 0
    import sqlite3
    from datetime import datetime
    try:
        conn = sqlite3.connect(cfg.db_path)
        n = conn.execute(
            "UPDATE runs SET status='failed', finished_at=?,"
            " message='프로그램이 비정상 종료되어 중단된 실행입니다. 다시 실행해 주세요.'"
            " WHERE status IN ('pending','running')",
            (datetime.now().isoformat(timespec="seconds"),)).rowcount
        conn.commit()
        conn.close()
        return n
    except sqlite3.Error:
        return 0


def open_ui(url, app_window=False):
    """화면 열기. 올리기 도구(app_window)는 윈도우의 Edge · Chrome 을 「앱 창」(--app: 주소창 · 탭 없음)으로 —
    사용자에게는 웹이 아니라 프로그램 창. 둘 다 없으면 기본 브라우저."""
    import webbrowser
    if app_window and os.name == "nt":
        roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        rels = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"]
        for rel in rels:
            for root in roots:
                exe = os.path.join(root, rel) if root else None
                if exe and os.path.isfile(exe):
                    try:
                        import subprocess
                        subprocess.Popen([exe, f"--app={url}", "--window-size=1440,900"], close_fds=True)
                        return
                    except OSError:
                        pass
    webbrowser.open(url)


def open_browser_when_ready(url, probe_url, app_window=False):
    """서버가 실제로 응답한 뒤에 브라우저를 연다"""
    import time, urllib.request
    deadline = time.time() + BROWSER_WAIT_SEC
    while time.time() < deadline:
        try:
            urllib.request.urlopen(probe_url, timeout=1)
            open_ui(url, app_window)
            return
        except Exception:
            time.sleep(0.5)
    logging.getLogger("launcher").warning(
        "서버 준비를 %d초간 기다렸지만 응답이 없어 브라우저를 열지 않았습니다. 직접 접속: %s",
        BROWSER_WAIT_SEC, url)


def lan_address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return None


# ------------------------------------------------------------------
# 메인
# ------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="CamTrap Review 실행기", add_help=True)
    ap.add_argument("--check", action="store_true", help="실행 전 점검만 하고 종료")
    ap.add_argument("--host", help="접속 허용 주소 (기본: config.yaml, LAN 공개는 0.0.0.0)")
    ap.add_argument("--port", type=int, help="포트 번호 (기본: config.yaml)")
    ap.add_argument("--no-browser", action="store_true", help="브라우저 자동 열기 끄기")
    ap.add_argument("--reload", action="store_true", help="(개발용) 코드 수정 시 자동 재시작")
    ap.add_argument("--debug", action="store_true", help="상세 로그 남기기")
    args = ap.parse_args()

    print(f"\nCamTrap Review v{APP_VERSION} - 시작 준비를 확인합니다\n")
    check_python()
    check_packages()
    cfg = load_config()
    check_paths(cfg)
    check_mode(cfg)

    host = args.host or cfg.host
    port = args.port or cfg.port
    if args.check:
        # 점검 모드에서는 포트가 "이미 실행 중" 이어도 정상이라고만 알려준다
        probe = "127.0.0.1" if host in ("0.0.0.0", "") else host
        with socket.socket() as s:
            s.settimeout(1)
            used = s.connect_ex((probe, port)) == 0
        step(6, 7, f"포트({port})", "이미 실행 중 (앱)" if used and _is_our_app(probe, port)
             else ("다른 프로그램이 사용 중" if used else "OK"))
        check_korean_path(cfg)
        print("\n점검이 끝났습니다. 이 상태로 실행하려면  python run.py")
        _pause_if_interactive()
        return
    port = check_port(host, port, args.no_browser)
    check_korean_path(cfg)

    log_file = setup_logging(cfg, debug=args.debug)
    n = recover_stale_runs(cfg)
    if n:
        logging.getLogger("launcher").info("비정상 종료로 중단됐던 실행 %d건을 '실패' 처리했습니다", n)

    open_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    url = f"http://{open_host}:{port}"
    print()
    print("=" * 58)
    print(f"  CamTrap Review v{APP_VERSION}  [{cfg.env_name}]")
    print(f"  접속 주소 : {url}")
    if host in ("0.0.0.0", ""):
        ip = lan_address()
        if ip:
            print(f"  LAN 접속  : http://{ip}:{port}  (같은 네트워크의 다른 PC)")
    print(f"  처리 모드 : {'올리기 도구 → ' + (cfg.agent['server_url'] or '(서버 주소 없음)') if cfg.is_agent else '모의(mock)' if cfg.mock_pipeline else '실서버(GPU)'}")
    print(f"  로그 파일 : {log_file}")
    print(f"  끝내기    : 이 창에서 Ctrl+C 또는 창 닫기")
    print("=" * 58)

    if not args.no_browser:
        threading.Thread(target=open_browser_when_ready,
                         args=(url, f"{url}/api/env", bool(getattr(cfg, "is_agent", False))), daemon=True).start()

    import uvicorn
    uvicorn.run("app.api:app", host=host, port=port,
                reload=args.reload, log_config=None)


if __name__ == "__main__":
    _setup_console()
    try:
        main()
        print("\nCamTrap Review 를 종료했습니다.")
    except KeyboardInterrupt:
        print("\nCamTrap Review 를 종료했습니다.")
    except SystemExit:
        raise
    except Exception:
        # 예상 못 한 오류 - 화면과 로그에 남기고 창을 유지
        logging.getLogger("launcher").exception("실행기에서 예상하지 못한 오류가 났습니다")
        print("\n" + "=" * 58)
        print("  예상하지 못한 오류로 종료됐습니다. 아래 내용을 개발자에게 전달해 주세요.")
        print("=" * 58)
        traceback.print_exc()
        _pause_if_interactive()
        sys.exit(1)
