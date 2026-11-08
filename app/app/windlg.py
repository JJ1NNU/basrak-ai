# -*- coding: utf-8 -*-
"""윈도우 기본 폴더 선택 대화상자 (0826)

브라우저와 서버가 같은 PC 에 있으므로, 화면에서 [폴더 선택]을 누르면 서버가 윈도우의
표준 폴더 선택창(IFileOpenDialog + FOS_PICKFOLDERS — 탐색기와 같은 모양)을 띄우고
사용자가 고른 경로를 돌려준다. ctypes 만 쓰므로 exe(PyInstaller)에서도 그대로 동작한다.
윈도우가 아니면 supported=False 를 돌려주고, 화면은 기존 앱 내 탐색기로 대신한다.
"""
import os, sys, threading

_lock = threading.Lock()


def pick_folder(start: str = None, title: str = "영상 폴더 선택", multi: bool = False) -> dict:
    """multi(0928 사용자 04:51) = Ctrl · Shift 로 폴더 여러 개(윈도우 창의 한계로 같은 폴더 안에 나란히 있는 것만) —
    결과 paths(고른 순서가 아닌 창이 준 순서), path = 첫 번째(전과 같은 모양)"""
    if os.name != "nt":
        return {"supported": False, "path": None}
    if not _lock.acquire(blocking=False):
        return {"supported": True, "path": None, "busy": True}
    out = {"supported": True, "path": None}

    def worker():
        try:
            ps = _pick(start, title, multi)
            out["path"] = ps[0] if ps else None
            if multi:
                out["paths"] = ps or []
        except Exception as e:            # 대화상자 실패 → 화면이 앱 내 탐색기로 대체
            out["supported"] = False
            out["error"] = str(e)

    try:
        t = threading.Thread(target=worker, daemon=True)   # COM 은 전용 STA 스레드에서
        t.start(); t.join(timeout=600)
    finally:
        _lock.release()
    return out


def _pick(start, title, multi=False):
    """고른 폴더 경로 목록(취소면 None)"""
    import ctypes
    from ctypes import wintypes as w, POINTER, byref, cast, c_void_p, c_long, c_uint, c_ulong, Structure, WINFUNCTYPE

    ole32, shell32, user32 = ctypes.windll.ole32, ctypes.windll.shell32, ctypes.windll.user32

    class GUID(Structure):
        _fields_ = [("d1", c_ulong), ("d2", ctypes.c_ushort), ("d3", ctypes.c_ushort), ("d4", ctypes.c_ubyte * 8)]

    def guid(s):
        g = GUID(); ole32.CLSIDFromString(ctypes.c_wchar_p(s), byref(g)); return g

    CLSID_FileOpenDialog = guid("{DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7}")
    IID_IFileOpenDialog = guid("{d57c7288-d4ad-4768-be02-9d969532d960}")
    IID_IShellItem = guid("{43826d1e-e718-42ee-bc55-a1e261c37bfe}")
    FOS_NOCHANGEDIR, FOS_PICKFOLDERS, FOS_FORCEFILESYSTEM, FOS_ALLOWMULTISELECT = 0x8, 0x20, 0x40, 0x200
    SIGDN_FILESYSPATH = 0x80058000
    HR_CANCELLED = -2147023673                 # 0x800704C7 = 사용자가 취소

    def method(obj, idx, restype, *argtypes):
        """COM 인터페이스 포인터 obj 의 vtable[idx] 를 파이썬 함수로"""
        vtbl = cast(cast(obj, POINTER(c_void_p)).contents.value, POINTER(c_void_p))
        return WINFUNCTYPE(restype, c_void_p, *argtypes)(vtbl[idx])

    def check(hr, what):
        if hr != 0:
            raise OSError(f"{what} 실패 (HRESULT 0x{hr & 0xFFFFFFFF:08X})")

    check(ole32.CoInitializeEx(None, 0x2), "CoInitializeEx")          # APARTMENTTHREADED
    pdlg = c_void_p()
    try:
        check(ole32.CoCreateInstance(byref(CLSID_FileOpenDialog), None, 1,
                                     byref(IID_IFileOpenDialog), byref(pdlg)), "대화상자 생성")
        # IFileDialog vtable: 0~2 IUnknown, 3 IModalWindow::Show, 4 SetFileTypes, 5 SetFileTypeIndex, 6 GetFileTypeIndex,
        #   7 Advise, 8 Unadvise, 9 SetOptions, 10 GetOptions, 11 SetDefaultFolder, 12 SetFolder, 13 GetFolder,
        #   14 GetCurrentSelection, 15 SetFileName, 16 GetFileName, 17 SetTitle, 18 SetOkButtonLabel, 19 SetFileNameLabel, 20 GetResult
        Release = method(pdlg, 2, w.ULONG)
        Show = method(pdlg, 3, c_long, w.HWND)
        SetOptions = method(pdlg, 9, c_long, w.DWORD)
        GetOptions = method(pdlg, 10, c_long, POINTER(w.DWORD))
        SetFolder = method(pdlg, 12, c_long, c_void_p)
        SetTitle = method(pdlg, 17, c_long, w.LPCWSTR)
        GetResult = method(pdlg, 20, c_long, POINTER(c_void_p))
        GetResults = method(pdlg, 27, c_long, POINTER(c_void_p))              # IFileOpenDialog::GetResults(IShellItemArray)

        opts = w.DWORD(0); GetOptions(pdlg, byref(opts))
        check(SetOptions(pdlg, opts.value | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_NOCHANGEDIR
                         | (FOS_ALLOWMULTISELECT if multi else 0)), "옵션")
        SetTitle(pdlg, title)
        if start and os.path.isdir(start):                               # 시작 폴더
            psi = c_void_p()
            if shell32.SHCreateItemFromParsingName(ctypes.c_wchar_p(os.path.abspath(start)), None,
                                                   byref(IID_IShellItem), byref(psi)) == 0 and psi:
                SetFolder(pdlg, psi); method(psi, 2, w.ULONG)(psi)

        owner = user32.GetForegroundWindow()     # 버튼을 누른 브라우저 창 앞에 뜨도록
        hr = Show(pdlg, owner)
        if hr == HR_CANCELLED:
            return None
        check(hr, "대화상자 표시")

        def item_path(pitem):
            GetDisplayName = method(pitem, 5, c_long, c_uint, POINTER(w.LPWSTR))   # IShellItem::GetDisplayName
            name = w.LPWSTR(); check(GetDisplayName(pitem, SIGDN_FILESYSPATH, byref(name)), "경로 읽기")
            path = name.value
            ole32.CoTaskMemFree(name)
            return path

        parr = c_void_p()
        if multi and GetResults(pdlg, byref(parr)) == 0 and parr:      # 여러 개를 못 읽으면 아래 한 개(GetResult)로
            try:
                # IShellItemArray vtable: 0~2 IUnknown, 3 BindToHandler, 4 GetPropertyStore, 5 GetPropertyDescriptionList,
                #   6 GetAttributes, 7 GetCount, 8 GetItemAt, 9 EnumItems
                GetCount = method(parr, 7, c_long, POINTER(w.DWORD))
                GetItemAt = method(parr, 8, c_long, w.DWORD, POINTER(c_void_p))
                n = w.DWORD(0); check(GetCount(parr, byref(n)), "선택 개수")
                paths = []
                for i in range(n.value):
                    pitem = c_void_p(); check(GetItemAt(parr, i, byref(pitem)), "선택 항목")
                    try:
                        paths.append(item_path(pitem))
                    finally:
                        method(pitem, 2, w.ULONG)(pitem)
                return paths
            finally:
                method(parr, 2, w.ULONG)(parr)
        pitem = c_void_p(); check(GetResult(pdlg, byref(pitem)), "선택 결과")
        try:
            return [item_path(pitem)]
        finally:
            method(pitem, 2, w.ULONG)(pitem)
    finally:
        if pdlg:
            method(pdlg, 2, w.ULONG)(pdlg)
        ole32.CoUninitialize()
