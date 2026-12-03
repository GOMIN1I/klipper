"""Системные мелочи для macOS и Windows: открыть/показать файл, Корзина, уведомления, буфер обмена,
диалоги выбора файлов, автозапуск, хранение секретов, сведения о компьютере."""
from __future__ import annotations

import logging
import os
import platform
import plistlib
import subprocess
import sys
from pathlib import Path

from . import IS_MAC, IS_WIN

log = logging.getLogger("klipper.osutil")
_window = None
APP_ROOT = Path(__file__).resolve().parent.parent
LAUNCH_AGENT = Path.home() / "Library" / "LaunchAgents" / "ru.klipper.mac.plist"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def set_window(w) -> None:
    global _window
    _window = w


def _run(args, timeout=15, **kw):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, **kw, encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return None


# --- macOS: AppleScript ------------------------------------------------------------------------
def _osa(script: str, timeout: float = 600) -> str | None:
    r = _run(["osascript", "-e", script], timeout=timeout)
    return r.stdout.strip() if r and r.returncode == 0 else None


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# --- файлы --------------------------------------------------------------------------------------
def open_path(p: str) -> None:
    if IS_WIN:
        os.startfile(p)  # type: ignore[attr-defined]
    elif IS_MAC:
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])


def open_url(u: str) -> None:
    if u.startswith(("http://", "https://", "mailto:")):
        import webbrowser
        webbrowser.open(u)


def reveal(p: str) -> None:
    path = Path(p)
    if IS_WIN:
        if path.exists():
            subprocess.Popen(["explorer", "/select,", str(path)])
        elif path.parent.exists():
            os.startfile(str(path.parent))  # type: ignore[attr-defined]
        return
    if path.exists():
        subprocess.Popen(["open", "-R", p])
    elif path.parent.exists():
        subprocess.Popen(["open", str(path.parent)])


def trash(p: str) -> bool:
    if IS_MAC:
        try:
            from Foundation import NSFileManager, NSURL
            ok, _, _ = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
                NSURL.fileURLWithPath_(p), None, None)
            if ok:
                return True
        except Exception:  # noqa: BLE001
            log.debug("NSFileManager trash failed", exc_info=True)
        return _osa(f'tell application "Finder" to delete (POSIX file {_q(p)})') is not None
    try:
        from send2trash import send2trash
        send2trash(p)
        return True
    except Exception:  # noqa: BLE001
        log.debug("send2trash failed", exc_info=True)
        return False


# --- уведомления --------------------------------------------------------------------------------
def notify(title: str, text: str) -> None:
    if IS_MAC:
        _osa(f"display notification {_q(text)} with title {_q(title)}", timeout=10)
        return
    if IS_WIN:
        try:
            from . import menubar
            if menubar.notify(title, text):
                return
        except Exception:  # noqa: BLE001
            pass
        ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
              "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1);"
              f"$x = $t.GetElementsByTagName('text'); $x.Item(0).AppendChild($t.CreateTextNode('{text.replace(chr(39), '')}')) > $null;"
              "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Klipper').Show("
              "[Windows.UI.Notifications.ToastNotification]::new($t))")
        _run(["powershell", "-NoProfile", "-Command", ps], timeout=15)


# --- буфер обмена -------------------------------------------------------------------------------
def _win_clip_get() -> str:
    import ctypes
    from ctypes import wintypes
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32  # type: ignore[attr-defined]
    u32.GetClipboardData.restype = wintypes.HANDLE
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    if not u32.OpenClipboard(None):
        return ""
    try:
        h = u32.GetClipboardData(13)          # CF_UNICODETEXT
        if not h:
            return ""
        ptr = k32.GlobalLock(h)
        try:
            return ctypes.wstring_at(ptr) if ptr else ""
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


def _win_clip_set(text: str) -> bool:
    import ctypes
    from ctypes import wintypes
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32  # type: ignore[attr-defined]
    k32.GlobalAlloc.restype = wintypes.HGLOBAL
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    data = (text + "\0").encode("utf-16-le")
    if not u32.OpenClipboard(None):
        return False
    try:
        u32.EmptyClipboard()
        h = k32.GlobalAlloc(0x0042, len(data))  # GMEM_MOVEABLE | GMEM_ZEROINIT
        p = k32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        return bool(u32.SetClipboardData(13, h))
    finally:
        u32.CloseClipboard()


def clipboard_get() -> str:
    try:
        if IS_WIN:
            return _win_clip_get()
        r = _run(["pbpaste"], timeout=3)
        return r.stdout if r else ""
    except Exception:  # noqa: BLE001
        return ""


def clipboard_set(text: str) -> bool:
    try:
        if IS_WIN:
            return _win_clip_set(text)
        subprocess.run(["pbcopy"], input=text, text=True, timeout=3, check=True, encoding="utf-8", errors="replace")
        return True
    except Exception:  # noqa: BLE001
        return False


# --- диалоги ------------------------------------------------------------------------------------
def _dialog(kind: str, types: list[str] | None = None, start: str | None = None, multiple: bool = False):
    w = _window
    if w is not None:
        try:
            import webview
            ft = ()
            if types:
                ft = (f"Файлы ({';'.join('*.' + t for t in types)})",)
            dk = webview.FileDialog.FOLDER if kind == "folder" else webview.FileDialog.OPEN
            r = w.create_file_dialog(dk, directory=start or "", allow_multiple=multiple, file_types=ft)
            if not r:
                return None
            return list(r) if multiple else (r if isinstance(r, str) else r[0])
        except Exception:  # noqa: BLE001
            log.debug("pywebview dialog failed", exc_info=True)
    if IS_MAC:
        loc = f" default location (POSIX file {_q(start)})" if start and Path(start).exists() else ""
        if kind == "folder":
            return _osa(f"POSIX path of (choose folder with prompt \"Выбери папку\"{loc})") or None
        of = " of type {" + ", ".join(_q(t) for t in types) + "}" if types else ""
        return _osa(f"POSIX path of (choose file with prompt \"Выбери файл\"{of}{loc})") or None
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if kind == "folder":
            r = filedialog.askdirectory(initialdir=start or "")
        else:
            ft = [("Файлы", " ".join("*." + t for t in types))] if types else []
            r = filedialog.askopenfilename(initialdir=start or "", filetypes=ft)
        root.destroy()
        return r or None
    except Exception:  # noqa: BLE001
        return None


def pick_file(types=None, start=None):
    return _dialog("file", types, start)


def pick_folder(start=None):
    return _dialog("folder", None, start)


# --- автозапуск ---------------------------------------------------------------------------------
def _bundle() -> Path | None:
    for p in APP_ROOT.parents:
        if p.suffix == ".app":
            return p
    return None


def set_autostart(on: bool) -> bool:
    if IS_WIN:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                pyw = Path(sys.executable).with_name("pythonw.exe")
                exe = pyw if pyw.exists() else Path(sys.executable)
                code = (f"import os,sys;os.chdir(r'{APP_ROOT}');sys.path.insert(0,r'{APP_ROOT}');"
                        "import klipper.app as a;a.main(['--hidden'])")
                winreg.SetValueEx(k, "Klipper", 0, winreg.REG_SZ, f'"{exe}" -c "{code}"')
            else:
                try:
                    winreg.DeleteValue(k, "Klipper")
                except FileNotFoundError:
                    pass
        return autostart()
    if on:
        b = _bundle()
        args = (["/usr/bin/open", "-a", str(b), "--args", "--hidden"] if b
                else ["/bin/bash", str(APP_ROOT / "run.command"), "--hidden"])
        LAUNCH_AGENT.parent.mkdir(parents=True, exist_ok=True)
        with open(LAUNCH_AGENT, "wb") as f:
            plistlib.dump({"Label": "ru.klipper.mac", "ProgramArguments": args, "RunAtLoad": True}, f)
    elif LAUNCH_AGENT.exists():
        LAUNCH_AGENT.unlink()
    return LAUNCH_AGENT.exists()


def autostart() -> bool:
    if IS_WIN:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, "Klipper")
                return True
        except (OSError, ImportError):
            return False
    return LAUNCH_AGENT.exists()


# --- сведения и секреты -------------------------------------------------------------------------
def system_info() -> dict:
    info = {"os": platform.platform(), "arch": platform.machine(), "python": sys.version.split()[0],
            "cpu": platform.processor()}
    if IS_MAC:
        r = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
        m = _run(["sysctl", "-n", "hw.memsize"])
        info["cpu"] = r.stdout.strip() if r else info["cpu"]
        try:
            info["ram_gb"] = round(int(m.stdout.strip()) / 2**30, 1) if m else None
        except ValueError:
            pass
    return info


def keychain_get(account: str) -> str:
    if IS_MAC:
        r = _run(["security", "find-generic-password", "-s", "Klipper", "-a", account, "-w"], timeout=5)
        return r.stdout.strip() if r and r.returncode == 0 else ""
    try:
        import keyring
        return keyring.get_password("Klipper", account) or ""
    except Exception:  # noqa: BLE001
        return ""


def keychain_set(account: str, secret: str) -> bool:
    if IS_MAC:
        r = _run(["security", "add-generic-password", "-U", "-s", "Klipper", "-a", account, "-w", secret], timeout=5)
        return bool(r and r.returncode == 0)
    try:
        import keyring
        keyring.set_password("Klipper", account, secret)
        return True
    except Exception:  # noqa: BLE001
        return False


def keychain_delete(account: str) -> None:
    if IS_MAC:
        _run(["security", "delete-generic-password", "-s", "Klipper", "-a", account], timeout=5)
        return
    try:
        import keyring
        keyring.delete_password("Klipper", account)
    except Exception:  # noqa: BLE001
        pass
