# -*- coding: utf-8 -*-
"""CamTrap 설치 프로그램 — 조사원 PC에서 이 파일 하나만 실행하면 된다(파이썬 · 다른 프로그램 필요 없음).

0927(사용자 17:54): 일반 프로그램 설치 마법사처럼 — 시작 → 설치 위치(찾아보기 · 필요한 공간) → 바로가기(바탕화면 · 시작 메뉴)
→ 설치 준비 → 설치 중(진행 막대) → 완료([✓] CamTrap 실행). 끝에 사용 방법 안내는 띄우지 않는다.
「앱 및 기능」(설정 › 앱)에 CamTrap 이 보이고 거기서 제거할 수 있다(HKCU — 관리자 권한 없이).

하는 일
  1. 설치 위치 기본 = %LOCALAPPDATA%\\CamTrapAgent (관리자 권한 없이). 사용자가 바꿀 수 있다.
     이미 설치돼 있으면(레지스트리 HKCU\\Software\\CamTrap InstallDir 또는 기본 위치) 그 자리를 새 버전으로 바꾼다(업데이트) —
     이 PC 기록 · 원본 복사본(work\\)과 설정(config.yaml)은 그대로 둔다.
  2. 바로가기(고른 것만): 바탕화면 「CamTrap」 · 시작 메뉴 「CamTrap」 「CamTrap 제거」. 옛 이름(CamTrap 올리기 도구) 바로가기는 지운다.
  3. 레지스트리: HKCU\\Software\\CamTrap(InstallDir · Version) · 제거 항목(HKCU\\…\\Uninstall\\CamTrap).
  4. 완료 화면에서 [✓] CamTrap 실행이면 프로그램을 켠다(프로그램 창 = Edge · Chrome 앱 창).

만들기: 빌드_설치파일.bat 이 PyInstaller 로 CamTrapAgent(폴더)를 만든 뒤 그 폴더를 agent_payload.zip 으로 묶어
        이 파일과 함께 한 파일(CamTrap_설치.exe)로 만든다(CamTrapAgentSetup.spec).

시험(리눅스 · 윈도우 공통): python agent_setup.py --payload <zip> --target <폴더> --quiet --no-shortcut --no-launch
"""
import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

APP = "CamTrapAgent"
EXE = "CamTrapAgent.exe"
TITLE = "CamTrap 설치"
NAME = "CamTrap"
LNK = "CamTrap"
OLD_LNK = ("CamTrap 올리기 도구",)            # 0927 전 이름 — 업데이트할 때 지운다
KEEP = {"work", "config.yaml", "logs"}          # 업데이트 때 지우지 않는 것(이 PC 기록 · 원본 복사본 · 설정)
PUBLISHER = "국립공원공단"
REG_APP = r"Software\CamTrap"
REG_UNI = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\CamTrap"
GREEN, GREEN2, INK, SUB, LINE = "#1E4632", "#3C7454", "#15181A", "#58695F", "#CDD8D1"


def res_path(name) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name


def payload_path(arg=None) -> Path:
    return Path(arg) if arg else res_path("agent_payload.zip")


def default_target() -> Path:
    la = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(la) / APP


def payload_info(zpath: Path) -> dict:
    """묶음 안 버전(version.txt) · 풀었을 때 크기"""
    out = {"version": "", "bytes": 0}
    try:
        with zipfile.ZipFile(zpath) as z:
            out["bytes"] = sum(i.file_size for i in z.infolist())
            for n in ("version.txt", APP + "/version.txt"):
                if n in z.namelist():
                    out["version"] = z.read(n).decode("utf-8", "replace").strip()[:40]
                    break
    except Exception:
        pass
    return out


# ---------------------------------------------------------------- 레지스트리(윈도우) — 없으면 조용히 넘어간다
def reg_get(name, key=REG_APP):
    if os.name != "nt":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def reg_write(target: Path, version: str, size_bytes: int):
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_APP) as k:
            winreg.SetValueEx(k, "InstallDir", 0, winreg.REG_SZ, str(target))
            winreg.SetValueEx(k, "Version", 0, winreg.REG_SZ, version or "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_UNI) as k:
            vals = {"DisplayName": NAME, "DisplayVersion": version or "", "Publisher": PUBLISHER,
                    "DisplayIcon": f"{target / EXE},0", "InstallLocation": str(target),
                    "UninstallString": f'"{target / "제거.bat"}"', "InstallDate": datetime.now().strftime("%Y%m%d")}
            for n, v in vals.items():
                winreg.SetValueEx(k, n, 0, winreg.REG_SZ, v)
            winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, int(size_bytes // 1024))
        return True
    except OSError:
        return False


def installed_dir():
    """이미 설치된 자리 — 레지스트리(사용자가 고른 자리) → 기본 자리"""
    d = reg_get("InstallDir")
    if d and (Path(d) / EXE).exists():
        return Path(d)
    t = default_target()
    return t if (t / EXE).exists() else None


# ---------------------------------------------------------------- 설치
def _tasklist_has(name):
    """작업 관리자에 name 프로세스가 있는지 — True · False, 알 수 없으면 None"""
    try:
        r = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"], capture_output=True,
                           timeout=20, creationflags=0x08000000 if os.name == "nt" else 0)
        out = (r.stdout or b"").decode("mbcs" if os.name == "nt" else "utf-8", "replace")
        return f'"{name.lower()}"' in out.lower()
    except Exception:
        return None


def running(target: Path) -> bool:
    """켜져 있는 CamTrap 이 있는지(윈도우 작업 관리자 목록).
    0928(사용자 09:50 「업데이트할 때마다 액세스가 거부되었습니다」): 전에는 exe 이름을 바꿔 보고 판단했는데, 윈도우는 켜져 있는
    exe 도 이름은 바꿀 수 있어 늘 「꺼져 있음」으로 보고 끄지 않은 채 지우다 실패했다(켜진 exe 는 지울 수 없음 — WinError 5)"""
    if not (target / EXE).exists() or os.name != "nt":
        return False
    t = _tasklist_has(EXE)
    return True if t is None else t                    # 모르면 켜져 있다고 보고 끈다(끄는 것은 해가 없음)


def stop_app():
    """켜져 있는 CamTrap 을 끄고 목록에서 사라질 때까지 기다린다(/T 는 쓰지 않음 — 업데이트 때 이 설치 프로그램이 그 자식)"""
    if os.name != "nt":
        return
    for _ in range(3):
        subprocess.run(["taskkill", "/F", "/IM", EXE], capture_output=True, creationflags=0x08000000)
        for _ in range(30):
            if _tasklist_has(EXE) is False:
                time.sleep(1.0)                         # 파일 잠금이 풀릴 틈
                return
            time.sleep(0.5)


def _unlink_retry(p: Path, tries=20):
    """지우기 — 막히면(끈 직후 · 백신 검사) 잠깐씩 기다려 다시. 그래도 안 되면 이름을 바꿔 비켜 둔다(다음 설치 때 지움)"""
    last = None
    for _ in range(tries):
        try:
            p.unlink()
            return
        except FileNotFoundError:
            return
        except OSError as e:
            last = e
            time.sleep(0.5)
    try:
        p.rename(p.with_name(f"{p.name}.old-{int(time.time())}"))
    except OSError:
        raise last


def _rmtree_retry(p: Path, tries=20):
    last = None
    for _ in range(tries):
        try:
            shutil.rmtree(p)
            return
        except FileNotFoundError:
            return
        except OSError as e:
            last = e
            time.sleep(0.5)
    try:
        p.rename(p.with_name(f"{p.name}.old-{int(time.time())}"))
    except OSError:
        raise last


def remove_old(target: Path):
    """옛 프로그램 파일만 지운다(work · config.yaml · logs 는 둠). 지난번에 비켜 둔 「….old-시각」도 지울 수 있으면 지운다"""
    if not target.exists():
        return
    for p in list(target.iterdir()):
        if p.name in KEEP:
            continue
        if ".old-" in p.name:
            try:
                shutil.rmtree(p) if p.is_dir() else p.unlink()
            except OSError:
                pass
            continue
        if p.is_dir():
            _rmtree_retry(p)
        else:
            _unlink_retry(p)


def extract(zpath: Path, target: Path, prog=None) -> dict:
    """zip 안 CamTrapAgent/… 를 target/… 로. config.yaml 은 없을 때만 넣는다(있으면 서버 주소 등 그대로)"""
    target.mkdir(parents=True, exist_ok=True)
    kept_cfg = (target / "config.yaml").exists()
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        total = sum(z.getinfo(n).file_size for n in names) or 1
        done = 0
        for n in names:
            rel = n.split("/", 1)[1] if n.startswith(APP + "/") else n
            if not rel:
                continue
            if rel == "config.yaml" and kept_cfg:
                continue
            dst = target / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            with z.open(n) as src, open(dst, "wb") as out:
                while True:
                    b = src.read(1 << 20)
                    if not b:
                        break
                    out.write(b)
                    done += len(b)
                    if prog:
                        prog(min(99, done * 100 // total), rel)
            mode = (z.getinfo(n).external_attr >> 16) & 0o777
            if os.name != "nt" and mode:              # 리눅스 시험: 실행 권한(윈도우는 해당 없음)
                os.chmod(dst, mode)
    return {"files": len(names), "kept_config": kept_cfg}


UNINSTALL_BAT = r"""@echo off
chcp 65001 >nul
echo CamTrap 을 제거합니다. 이 PC 기록 · 원본 복사본(work 폴더)은 남깁니다.
choice /M "계속할까요"
if errorlevel 2 exit /b 0
taskkill /F /IM CamTrapAgent.exe >nul 2>&1
timeout /t 2 /nobreak >nul
cd /d "%~dp0"
if exist _internal rmdir /s /q _internal
if exist CamTrapAgent.exe del /q CamTrapAgent.exe
powershell -NoProfile -ExecutionPolicy Bypass -Command "foreach($n in @('CamTrap','CamTrap 올리기 도구')){ foreach($d in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))){ Remove-Item -LiteralPath (Join-Path $d ($n+'.lnk')) -ErrorAction SilentlyContinue; Remove-Item -LiteralPath (Join-Path $d ($n+' 제거.lnk')) -ErrorAction SilentlyContinue } }"
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\CamTrap" /f >nul 2>&1
reg delete "HKCU\Software\CamTrap" /f >nul 2>&1
echo.
echo 제거했습니다. 남은 기록: %~dp0work
pause
(goto) 2>nul & del "%~f0"
"""


def write_uninstaller(target: Path) -> Path:
    p = target / "제거.bat"
    p.write_bytes(UNINSTALL_BAT.replace("\n", "\r\n").encode("utf-8"))
    return p


def shortcuts(target: Path, desktop=True, startmenu=True):
    """바탕화면 · 시작 메뉴 바로가기(.lnk) — 윈도우에 늘 있는 PowerShell(WScript.Shell). 한글 경로는 환경 변수로 넘긴다.
    고르지 않은 바로가기는 있으면 지운다(업데이트 때 선택을 따름)"""
    if os.name != "nt":
        return False
    ps = (
        "$w=New-Object -ComObject WScript.Shell;"
        "$dk=[Environment]::GetFolderPath('Desktop'); $pg=[Environment]::GetFolderPath('Programs');"
        "function Mk($p,$t,$ico,$desc){ $s=$w.CreateShortcut($p); $s.TargetPath=$t; $s.WorkingDirectory=$env:CT_DIR;"
        " if($ico){ $s.IconLocation=$ico }; if($desc){ $s.Description=$desc }; $s.Save() };"
        "$desc='CamTrap — 국립공원 야생동물 모니터링';"
        "if($env:CT_DESK -eq '1'){ Mk (Join-Path $dk ($env:CT_NAME+'.lnk')) $env:CT_EXE ($env:CT_EXE+',0') $desc }"
        " else { Remove-Item -LiteralPath (Join-Path $dk ($env:CT_NAME+'.lnk')) -ErrorAction SilentlyContinue };"
        "if($env:CT_MENU -eq '1'){ Mk (Join-Path $pg ($env:CT_NAME+'.lnk')) $env:CT_EXE ($env:CT_EXE+',0') $desc;"
        " Mk (Join-Path $pg ($env:CT_NAME+' 제거.lnk')) $env:CT_UNI '' '' }"
        " else { Remove-Item -LiteralPath (Join-Path $pg ($env:CT_NAME+'.lnk')) -ErrorAction SilentlyContinue;"
        " Remove-Item -LiteralPath (Join-Path $pg ($env:CT_NAME+' 제거.lnk')) -ErrorAction SilentlyContinue };"
        "foreach($o in ($env:CT_OLD -split '[|]')){ if($o){ foreach($d in @($dk, $pg)){"
        " Remove-Item -LiteralPath (Join-Path $d ($o+'.lnk')) -ErrorAction SilentlyContinue; Remove-Item -LiteralPath (Join-Path $d ($o+' 제거.lnk')) -ErrorAction SilentlyContinue } } }"
    )
    env = {**os.environ, "CT_NAME": LNK, "CT_EXE": str(target / EXE), "CT_DIR": str(target), "CT_UNI": str(target / "제거.bat"),
           "CT_OLD": "|".join(OLD_LNK), "CT_DESK": "1" if desktop else "0", "CT_MENU": "1" if startmenu else "0"}
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], env=env,
                       capture_output=True, creationflags=0x08000000)
    return r.returncode == 0


def launch(target: Path):
    exe = target / EXE
    if os.name == "nt" and exe.exists():
        subprocess.Popen([str(exe)], cwd=str(target), creationflags=0x00000008)     # DETACHED_PROCESS


def refresh_icons():
    """0928(사용자 15:38 「작업 표시줄 · 바탕화면에도 아이콘 삭제」): 새 exe 는 투명 아이콘 — 윈도우가 옛 아이콘을 기억해 두고 계속
    보여 주므로 아이콘 캐시를 새로 읽게 한다(윈도우 10 · 11 ie4uinit -show). 못 해도 설치는 그대로"""
    if os.name != "nt":
        return False
    try:
        subprocess.run(["ie4uinit.exe", "-show"], timeout=20, creationflags=0x08000000,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def install(zpath: Path, target: Path, desktop=True, startmenu=True, prog=None, links=True) -> dict:
    """설치 본체(창 · 조용한 설치 공용). prog(pct, text) — 진행 표시"""
    if not zpath.exists():
        raise FileNotFoundError(f"설치 파일이 손상되었습니다(agent_payload.zip 없음): {zpath}")
    info = payload_info(zpath)
    upgrade = (target / EXE).exists() or (target / "_internal").exists()
    if prog:
        prog(1, "옛 파일 정리 중…" if upgrade else "설치 준비 중…")
    remove_old(target)
    r = extract(zpath, target, (lambda p, f: prog(p, f"파일 복사 중… {f}")) if prog else None)
    write_uninstaller(target)
    if prog:
        prog(99, "바로가기 · 등록 정보 만드는 중…")
    r["links"] = shortcuts(target, desktop, startmenu) if links and (desktop or startmenu or upgrade) else False   # 0928: --update 는 바로가기를 건드리지 않음
    r["registered"] = reg_write(target, info["version"], info["bytes"])
    refresh_icons()
    if prog:
        prog(100, "마쳤습니다")
    r.update(upgrade=upgrade, target=str(target), version=info["version"])
    return r


def free_bytes(p: Path) -> int:
    q = Path(p)
    while not q.exists() and q.parent != q:
        q = q.parent
    try:
        return shutil.disk_usage(str(q)).free
    except OSError:
        return -1


def writable(p: Path) -> bool:
    try:
        p.mkdir(parents=True, exist_ok=True)
        t = p / ".camtrap_setup_check"
        t.write_bytes(b"ok")
        t.unlink()
        return True
    except OSError:
        return False


def msgbox(text, yesno=False, quiet=False, warn=False):
    if quiet:
        return True
    if os.name == "nt":
        import ctypes
        flags = (0x30 if warn else 0x40) | (0x04 if yesno else 0x00)
        r = ctypes.windll.user32.MessageBoxW(None, text, TITLE, flags | 0x00040000)   # 맨 앞에
        return r == 6 if yesno else True
    print(text)
    return True


def human(n) -> str:
    if n < 0:
        return "알 수 없음"
    return f"{n / 2**30:.1f}GB" if n >= 2**30 else f"{max(1, round(n / 2**20))}MB"


# ---------------------------------------------------------------- 설치 마법사(tkinter)
class Wizard:
    STEPS = ["시작", "설치 위치", "바로가기", "설치", "완료"]

    def __init__(self, zpath: Path, target=None):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.zpath = zpath
        self.info = payload_info(zpath)
        self.cur_dir = installed_dir()
        self.upgrade = self.cur_dir is not None and target is None
        self.target = Path(target) if target else (self.cur_dir or default_target())
        self.result = None
        self.error = None
        self.busy = False
        if os.name == "nt":
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)       # 흐리지 않게
            except Exception:
                pass
        r = self.root = tk.Tk()
        r.title(TITLE)
        k = max(1.0, r.winfo_fpixels("1i") / 96.0)
        self.k = k
        W, H = int(620 * k), int(430 * k)
        r.geometry(f"{W}x{H}+{max(0, (r.winfo_screenwidth() - W) // 2)}+{max(0, (r.winfo_screenheight() - H) // 3)}")
        r.resizable(False, False)
        r.protocol("WM_DELETE_WINDOW", self.cancel)
        fam = "맑은 고딕" if os.name == "nt" else "Noto Sans CJK KR"
        self.f = {"t": (fam, 13, "bold"), "b": (fam, 9), "bb": (fam, 9, "bold"), "s": (fam, 8), "side": (fam, 9),
                  "brand": (fam, 15, "bold")}
        self.logo = None                               # 0928(사용자 12:11): 로고 · 아이콘 없음
        try:
            self._blank = tk.PhotoImage(width=1, height=1)   # 창 아이콘도 비움(tk 기본 깃털 아이콘 대신)
            r.iconphoto(True, self._blank)
        except Exception:
            pass
        st = ttk.Style(r)
        try:
            st.theme_use("vista" if os.name == "nt" else "clam")
        except Exception:
            pass
        st.configure("G.Horizontal.TProgressbar", troughcolor="#E4ECE6", background=GREEN)
        st.configure("W.TCheckbutton", background="#fff", font=self.f["b"])
        # 왼쪽 띠(능선 초록) · 오른쪽 본문 · 아래 단추
        self.side = tk.Frame(r, bg=GREEN, width=int(168 * k))
        self.side.pack(side="left", fill="y")
        self.side.pack_propagate(False)
        if self.logo:
            tk.Label(self.side, image=self.logo, bg=GREEN).pack(pady=(int(26 * k), int(6 * k)))
        tk.Label(self.side, text=NAME, font=self.f["brand"], fg="#fff", bg=GREEN).pack()
        tk.Label(self.side, text="야생동물 모니터링", font=self.f["s"], fg="#CFE0D5", bg=GREEN).pack(pady=(0, int(22 * k)))
        self.step_labels = []
        for s in self.STEPS:
            lb = tk.Label(self.side, text=s, font=self.f["side"], fg="#A9C4B2", bg=GREEN, anchor="w")
            lb.pack(fill="x", padx=int(26 * k), pady=int(3 * k))
            self.step_labels.append(lb)
        if self.info["version"]:
            tk.Label(self.side, text=f"버전 {self.info['version']}", font=self.f["s"], fg="#A9C4B2", bg=GREEN).pack(side="bottom", pady=int(12 * k))
        right = tk.Frame(r, bg="#fff")
        right.pack(side="left", fill="both", expand=True)
        bar = tk.Frame(right, bg="#F3F6F4")
        bar.pack(side="bottom", fill="x")
        tk.Frame(right, bg=LINE, height=1).pack(side="bottom", fill="x")
        self.b_cancel = ttk.Button(bar, text="취소", command=self.cancel, width=10)
        self.b_cancel.pack(side="right", padx=(int(6 * k), int(14 * k)), pady=int(10 * k))
        self.b_next = ttk.Button(bar, text="다음 >", command=self.next, width=10)
        self.b_next.pack(side="right", padx=int(2 * k))
        self.b_back = ttk.Button(bar, text="< 뒤로", command=self.back, width=10)
        self.b_back.pack(side="right", padx=int(2 * k))
        self.body = tk.Frame(right, bg="#fff")
        self.body.pack(side="top", fill="both", expand=True, padx=int(26 * k), pady=(int(24 * k), int(10 * k)))
        self.v_desk = tk.BooleanVar(value=True)
        self.v_menu = tk.BooleanVar(value=True)
        self.v_run = tk.BooleanVar(value=True)
        self.v_path = tk.StringVar(value=str(self.target))
        if self.upgrade and not self._desktop_lnk_exists():     # 업데이트: 바탕화면 바로가기를 지웠던 PC 는 그대로(안 만듦)
            self.v_desk.set(False)
        self.page = 0
        self.show()

    def _desktop_lnk_exists(self):
        if os.name != "nt":
            return True
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                               capture_output=True, text=True, creationflags=0x08000000, timeout=15)
            d = r.stdout.strip()
            return bool(d) and (Path(d) / (LNK + ".lnk")).exists()
        except Exception:
            return True

    # ---- 화면
    def clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def head(self, title, sub=None):
        tk = self.tk
        tk.Label(self.body, text=title, font=self.f["t"], fg=INK, bg="#fff", anchor="w").pack(fill="x")
        if sub:
            tk.Label(self.body, text=sub, font=self.f["b"], fg=SUB, bg="#fff", anchor="w", justify="left",
                     wraplength=int(400 * self.k)).pack(fill="x", pady=(int(6 * self.k), int(14 * self.k)))

    def para(self, text, fg=None, pad=4, bold=False):
        return self.tk.Label(self.body, text=text, font=self.f["bb" if bold else "b"], fg=fg or "#33383B", bg="#fff",
                             anchor="w", justify="left", wraplength=int(400 * self.k))

    STEP_OF = {0: 0, 1: 1, 2: 2, 3: 3, 4: 3, 5: 4}          # 화면 → 왼쪽 단계(준비 · 설치 중 = 「설치」)

    def show(self):
        self.clear()
        cur = self.STEP_OF[self.page]
        for i, lb in enumerate(self.step_labels):
            on = i == cur
            lb.configure(fg="#fff" if on else ("#CFE0D5" if i < cur else "#8FB09C"),
                         font=self.f["bb"] if on else self.f["side"], text=("▸ " if on else "   ") + self.STEPS[i])
        getattr(self, "p%d" % self.page)()

    def p0(self):
        if self.upgrade:
            self.head("CamTrap 을 새 버전으로 바꿉니다",
                      "이 컴퓨터에 설치된 CamTrap 을 새 버전으로 바꿉니다. 이 PC 기록 · 원본 복사본 · 서버 주소 설정은 그대로 둡니다.")
        else:
            self.head("CamTrap 설치를 시작합니다",
                      "국립공원 센서카메라 영상의 업로드 · AI 판독 결과 검수 · 조사기록 · 모니터링 프로그램 CamTrap 을 이 컴퓨터에 설치합니다.")
        self.para("관리자 권한은 필요하지 않습니다. 계속하려면 [다음]을 누르세요.").pack(fill="x")
        self.buttons(back=False, nxt="다음 >")

    def p1(self):
        tk, ttk, k = self.tk, self.ttk, self.k
        self.head("설치 위치", "CamTrap 을 설치할 폴더입니다." + (" 업데이트는 지금 설치된 자리에 합니다." if self.upgrade else
                                                              " 다른 폴더에 설치하려면 [찾아보기]를 누르세요."))
        row = tk.Frame(self.body, bg="#fff")
        row.pack(fill="x")
        e = ttk.Entry(row, textvariable=self.v_path, font=self.f["b"])
        e.pack(side="left", fill="x", expand=True, ipady=int(2 * k))
        b = ttk.Button(row, text="찾아보기…", command=self.browse, width=10)
        b.pack(side="left", padx=(int(6 * k), 0))
        if self.upgrade:
            e.state(["disabled"])
            b.state(["disabled"])
        self.space = tk.Label(self.body, font=self.f["s"], fg=SUB, bg="#fff", anchor="w", justify="left")
        self.space.pack(fill="x", pady=(int(12 * k), 0))
        if not getattr(self, "_traced", False):
            self._traced = True
            self.v_path.trace_add("write", lambda *a: self.update_space())
        self.update_space()
        self.buttons(back=True, nxt="다음 >")

    def update_space(self):
        try:
            need = self.info["bytes"] or 0
            free = free_bytes(Path(self.v_path.get().strip() or "."))
            self.space.configure(text=f"필요한 공간  약 {human(need)}\n사용 가능한 공간  {human(free)}")
        except Exception:
            pass

    def browse(self):
        from tkinter import filedialog
        cur = Path(self.v_path.get().strip() or str(default_target()))
        start = cur if cur.exists() else (cur.parent if cur.parent.exists() else Path.home())
        d = filedialog.askdirectory(parent=self.root, initialdir=str(start), title="설치할 폴더 고르기", mustexist=False)
        if not d:
            return
        p = Path(d)
        if not (p / EXE).exists() and "camtrap" not in p.name.lower():
            p = p / NAME                                   # 고른 폴더 안에 「CamTrap」 폴더를 만든다(흔한 설치 프로그램처럼)
        self.v_path.set(str(p))

    def p2(self):
        ttk, k = self.ttk, self.k
        self.head("바로가기", "CamTrap 을 켤 바로가기를 만들 곳을 고르세요.")
        ttk.Checkbutton(self.body, text="바탕화면에 바로가기 만들기", variable=self.v_desk, style="W.TCheckbutton").pack(anchor="w", pady=int(3 * k))
        ttk.Checkbutton(self.body, text="시작 메뉴에 등록", variable=self.v_menu, style="W.TCheckbutton").pack(anchor="w", pady=int(3 * k))
        self.buttons(back=True, nxt="다음 >")

    def p3(self):
        tk, k = self.tk, self.k
        self.head("설치 준비를 마쳤습니다", "[설치]를 누르면 아래 내용대로 " + ("새 버전으로 바꿉니다." if self.upgrade else "설치합니다."))
        box = tk.Frame(self.body, bg="#F3F6F4", highlightthickness=1, highlightbackground=LINE)
        box.pack(fill="x")
        rows = [("설치 위치", str(self.target)),
                ("바로가기", " · ".join(x for x, on in (("바탕화면", self.v_desk.get()), ("시작 메뉴", self.v_menu.get())) if on) or "만들지 않음")]
        if self.upgrade:
            rows.append(("기존 기록", "이 PC 기록 · 원본 복사본 · 설정 유지"))
        if self.info["version"]:
            rows.insert(0, ("버전", self.info["version"]))
        for a, b in rows:
            r = tk.Frame(box, bg="#F3F6F4")
            r.pack(fill="x", padx=int(12 * k), pady=int(4 * k))
            tk.Label(r, text=a, font=self.f["s"], fg=SUB, bg="#F3F6F4", width=10, anchor="w").pack(side="left")
            tk.Label(r, text=b, font=self.f["b"], fg=INK, bg="#F3F6F4", anchor="w", justify="left",
                     wraplength=int(300 * k)).pack(side="left", fill="x")
        self.buttons(back=True, nxt="설치")

    def p4(self):
        tk, ttk, k = self.tk, self.ttk, self.k
        self.head("설치하는 중입니다", "잠시 기다려 주세요.")
        self.pb = ttk.Progressbar(self.body, mode="determinate", maximum=100, style="G.Horizontal.TProgressbar")
        self.pb.pack(fill="x", pady=(int(4 * k), int(8 * k)))
        self.lab = tk.Label(self.body, text="", font=self.f["s"], fg=SUB, bg="#fff", anchor="w")
        self.lab.pack(fill="x")
        for b in (self.b_back, self.b_next, self.b_cancel):
            b.state(["disabled"])
        self.busy = True
        threading.Thread(target=self.work, daemon=True).start()

    def p5(self):
        ttk, k = self.ttk, self.k
        if self.error:
            self.head("설치하지 못했습니다", str(self.error))
            self.para("CamTrap 을 끄고 설치 파일을 다시 실행해 보세요.").pack(fill="x")
            self.v_run.set(False)
        else:
            self.head("CamTrap " + ("을 새 버전으로 바꿨습니다" if self.result and self.result.get("upgrade") else "설치를 마쳤습니다"),
                      "[마침]을 누르면 설치 창이 닫힙니다.")
            ttk.Checkbutton(self.body, text="지금 CamTrap 실행", variable=self.v_run, style="W.TCheckbutton").pack(anchor="w", pady=int(4 * k))
        self.b_back.pack_forget()
        self.b_cancel.pack_forget()
        self.b_next.pack_configure(padx=(0, int(14 * k)), pady=int(10 * k))
        self.b_next.configure(text="마침" if not self.error else "닫기", command=self.finish)
        self.b_next.state(["!disabled"])

    def buttons(self, back=True, nxt="다음 >"):
        self.b_back.state(["!disabled"] if back else ["disabled"])
        self.b_next.configure(text=nxt)
        self.b_next.state(["!disabled"])
        self.b_cancel.state(["!disabled"])

    # ---- 동작
    def next(self):
        if self.page == 1 and not self.check_path():
            return
        if self.page == 3:
            if running(self.target):
                if not msgbox("CamTrap 이 켜져 있습니다.\n끄고 새 버전으로 바꿀까요?\n(보내던 영상은 다시 켜면 이어서 보냅니다)", yesno=True):
                    return
                stop_app()
        self.page = min(self.page + 1, 4)
        self.show()

    def back(self):
        if self.page > 0 and not self.busy:
            self.page -= 1
            self.show()

    def check_path(self):
        from tkinter import messagebox
        s = self.v_path.get().strip().strip('"')
        if not s or not os.path.isabs(s):
            messagebox.showwarning(TITLE, "설치할 폴더를 전체 경로로 넣어 주세요(예: C:\\CamTrap).", parent=self.root)
            return False
        p = Path(s)
        if p.exists() and any(p.iterdir()) and not (p / EXE).exists() and not (p / "_internal").exists():
            if not messagebox.askyesno(TITLE, f"{p}\n\n폴더가 비어 있지 않습니다. 이 폴더에 설치할까요?", parent=self.root):
                return False
        if not writable(p):
            messagebox.showwarning(TITLE, f"{p}\n\n이 폴더에는 쓸 수 없습니다. 다른 폴더를 고르세요.", parent=self.root)
            return False
        need, free = self.info["bytes"] or 0, free_bytes(p)
        if 0 <= free < need:
            messagebox.showwarning(TITLE, f"공간이 모자랍니다(필요 {human(need)} · 남은 공간 {human(free)}).", parent=self.root)
            return False
        self.target = p
        if (p / EXE).exists():
            self.upgrade = True
        return True

    def work(self):
        def prog(p, text):
            self.root.after(0, lambda: (self.pb.configure(value=p), self.lab.configure(text=text[:80])))
        try:
            self.result = install(self.zpath, self.target, self.v_desk.get(), self.v_menu.get(), prog)
        except Exception as e:                      # 창 스레드로 넘겨 완료 화면에 사유
            self.error = e
        self.root.after(0, self.done)

    def done(self):
        self.busy = False
        self.page = 5
        self.show()

    def cancel(self):
        from tkinter import messagebox
        if self.busy:
            return
        if self.page >= 5 or messagebox.askyesno(TITLE, "설치를 그만둘까요?", parent=self.root):
            self.result = self.result or {"canceled": True}
            self.root.destroy()

    def finish(self):
        run = self.v_run.get() and not self.error
        self.root.destroy()
        if run:
            launch(self.target)

    def run(self):
        self.root.mainloop()
        return self.result, self.error


def update_main(zpath, a) -> int:
    """0928(사용자 #27): 프로그램의 [업데이트] — 켜져 있는 CamTrap 을 끄고 같은 자리에 새 버전을 풀고(work · config.yaml · logs 그대로)
    다시 켠다. 묻지 않는다. 실패하면 알림 창(옛 버전이 지워졌으면 이 설치 파일을 다시 실행하면 됨)"""
    target = Path(a.target) if a.target else (installed_dir() or default_target())
    log = target / "logs" / "update.log"
    def note(t):
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {t}\n")
        except OSError:
            pass
    time.sleep(2)                                      # 부른 프로그램이 응답을 마칠 때까지
    stop_app()                                         # 0928(09:50): 켜져 있는지 묻지 않고 늘 끈다(부른 프로그램이 켜져 있으므로)
    try:
        r = install(zpath, target, links=False)
        note(f"업데이트 완료 {r.get('version')} → {target}")
    except Exception as e:
        note(f"업데이트 실패: {e}")
        msgbox(f"CamTrap 을 새 버전으로 바꾸지 못했습니다.\n\n{e}\n\n이 PC 에서 CamTrap 을 끈 뒤(작업 관리자 › CamTrapAgent › 작업 끝내기) 설치 파일을 다시 실행하세요.",
               quiet=a.quiet, warn=True)
        return 2
    if not a.no_launch:
        launch(target)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=TITLE)
    ap.add_argument("--payload")
    ap.add_argument("--target")
    ap.add_argument("--quiet", action="store_true", help="묻지 않고 설치(시험 · 일괄 배포)")
    ap.add_argument("--no-shortcut", action="store_true")
    ap.add_argument("--no-launch", action="store_true")
    ap.add_argument("--update", action="store_true", help="0928: 프로그램이 부름 — 설치된 자리에 새 버전(묻지 않음 · 바로가기 그대로) 뒤 다시 켬")
    a = ap.parse_args(argv)
    zpath = payload_path(a.payload)
    if a.update:
        return update_main(zpath, a)
    if a.quiet:
        target = Path(a.target) if a.target else (installed_dir() or default_target())
        if running(target):
            stop_app()
        r = install(zpath, target, desktop=not a.no_shortcut, startmenu=not a.no_shortcut)
        if not a.no_launch:
            launch(target)
        print("설치 완료", r)
        return 0
    try:
        wz = Wizard(zpath, a.target)
    except Exception as e:                            # tkinter 를 못 띄우는 PC — 메시지 상자로 묻고 기본 자리에
        target = Path(a.target) if a.target else (installed_dir() or default_target())
        again = (target / EXE).exists()
        if not msgbox(f"CamTrap 을 {'새 버전으로 바꿀까요' if again else '설치할까요'}?\n\n설치 위치: {target}", yesno=True):
            return 1
        try:
            if running(target):
                stop_app()
            install(zpath, target, desktop=not a.no_shortcut, startmenu=not a.no_shortcut)
        except Exception as e2:
            msgbox(f"설치하지 못했습니다.\n\n{e2}\n\nCamTrap 을 끄고 다시 실행해 보세요.", warn=True)
            return 2
        if not a.no_launch:
            launch(target)
        return 0
    r, err = wz.run()
    if err:
        return 2
    if not r or r.get("canceled"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
