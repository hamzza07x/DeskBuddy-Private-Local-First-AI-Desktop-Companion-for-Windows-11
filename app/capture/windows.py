"""Windows-specific desktop inspection helpers (no input capture, no hooks)."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"

_FRIENDLY_NAMES = {
    "code": "Visual Studio Code",
    "code - insiders": "Visual Studio Code Insiders",
    "chrome": "Google Chrome",
    "msedge": "Microsoft Edge",
    "firefox": "Mozilla Firefox",
    "brave": "Brave Browser",
    "opera": "Opera",
    "explorer": "File Explorer",
    "python": "Python",
    "pythonw": "Python",
    "windowsterminal": "Windows Terminal",
    "cmd": "Command Prompt",
    "powershell": "PowerShell",
    "pwsh": "PowerShell",
    "wt": "Windows Terminal",
    "notepad": "Notepad",
    "notepad++": "Notepad++",
    "word": "Microsoft Word",
    "winword": "Microsoft Word",
    "excel": "Microsoft Excel",
    "powerpnt": "Microsoft PowerPoint",
    "olk": "Microsoft Outlook",
    "outlook": "Microsoft Outlook",
    "teams": "Microsoft Teams",
    "ms-teams": "Microsoft Teams",
    "slack": "Slack",
    "discord": "Discord",
    "spotify": "Spotify",
    "vlc": "VLC media player",
    "obs64": "OBS Studio",
    "figma": "Figma",
    "photoshop": "Adobe Photoshop",
    "illustrator": "Adobe Illustrator",
    "acrobat": "Adobe Acrobat",
    "acrord32": "Adobe Acrobat Reader",
    "idea64": "IntelliJ IDEA",
    "pycharm64": "PyCharm",
    "devenv": "Microsoft Visual Studio",
    "zoom": "Zoom",
    "telegram": "Telegram",
    "whatsapp": "WhatsApp",
    "signal": "Signal",
    "keepassxc": "KeePassXC",
    "1password": "1Password",
    "bitwarden": "Bitwarden",
    "deskbuddy": "DeskBuddy",
}


@dataclass(slots=True)
class ActiveWindow:
    app_name: str
    process_name: str
    title: str = ""
    pid: int = 0
    hwnd: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "app_name": self.app_name,
            "process_name": self.process_name,
            "title": self.title,
            "pid": self.pid,
            "hwnd": self.hwnd,
        }


def friendly_app_name(process_name: str) -> str:
    base = os.path.basename((process_name or "").strip())
    stem, _ext = os.path.splitext(base)
    key = stem.lower()
    return _FRIENDLY_NAMES.get(key, stem or base or "Unknown")


def _process_name_for_pid(pid: int) -> str:
    if not pid:
        return ""
    if IS_WINDOWS:
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if handle:
                try:
                    size = wintypes.DWORD(1024)
                    buffer = ctypes.create_unicode_buffer(size.value)
                    if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                        return os.path.basename(buffer.value)
                finally:
                    kernel32.CloseHandle(handle)
        except Exception:
            logger.debug("OpenProcess lookup failed", exc_info=True)
    try:
        import psutil

        return psutil.Process(int(pid)).name()
    except Exception:
        return ""


def get_active_window_info() -> ActiveWindow:
    """Return foreground application + window title. Never touches keystrokes/content."""
    if not IS_WINDOWS:
        return ActiveWindow("Unknown", "", "", 0, 0)
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = int(user32.GetForegroundWindow())
        if not hwnd:
            return ActiveWindow("Unknown", "", "", 0, 0)
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        length = int(user32.GetWindowTextLengthW(wintypes.HWND(hwnd)))
        buffer = ctypes.create_unicode_buffer(min(max(length + 1, 2), 1024))
        user32.GetWindowTextW(wintypes.HWND(hwnd), buffer, len(buffer))
        title = buffer.value.strip()
        process_name = _process_name_for_pid(int(pid.value))
        app_name = friendly_app_name(process_name) if process_name else "Unknown"
        return ActiveWindow(app_name, process_name, title, int(pid.value), hwnd)
    except Exception:
        logger.debug("Foreground window inspection failed", exc_info=True)
        return ActiveWindow("Unknown", "", "", 0, 0)


def is_secure_desktop_active() -> bool:
    """True for the lock screen, sign-in screen, UAC or any non-default input desktop.

    This fails closed: if the input desktop cannot be inspected, capture is not
    permitted. Opening/reading the desktop name requires no administrator rights.
    """
    if not IS_WINDOWS:
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.OpenInputDesktop.restype = wintypes.HANDLE
        user32.OpenInputDesktop.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        user32.CloseDesktop.argtypes = (wintypes.HANDLE,)
        user32.CloseDesktop.restype = wintypes.BOOL
        user32.GetUserObjectInformationW.argtypes = (
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        )
        DESKTOP_READOBJECTS = 0x0001
        UOI_NAME = 2
        desktop = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
        if not desktop:
            return True
        try:
            buffer = ctypes.create_unicode_buffer(256)
            needed = wintypes.DWORD(0)
            ok = user32.GetUserObjectInformationW(
                desktop, UOI_NAME, buffer, ctypes.sizeof(buffer), ctypes.byref(needed)
            )
            if not ok:
                return True
            return buffer.value.strip().lower() != "default"
        finally:
            user32.CloseDesktop(desktop)
    except Exception:
        logger.debug("Secure desktop check failed; failing closed", exc_info=True)
        return True


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]


def get_window_monitor_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return (left, top, width, height) of the monitor hosting ``hwnd``."""
    if not IS_WINDOWS or not hwnd:
        return None
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        handle = user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)  # NEAREST
        if not handle:
            return None
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(wintypes.HANDLE(handle), ctypes.byref(info)):
            return None
        rect = info.rcMonitor
        return (int(rect.left), int(rect.top), int(rect.right - rect.left), int(rect.bottom - rect.top))
    except Exception:
        return None


def select_monitor(monitors: list[dict[str, int]], window_rect: tuple[int, int, int, int] | None) -> int:
    """Pick the MSS monitor index for the foreground window (falls back to primary)."""
    if len(monitors) <= 1:
        return 0
    if window_rect is None:
        return 0  # mss[1] is the primary/all-in-one monitor
    left, top, width, height = window_rect
    best_index = 1 if len(monitors) > 1 else 0
    best_area = -1
    for index, monitor in enumerate(monitors):
        if index == 0:
            continue
        ml, mt, mw, mh = monitor["left"], monitor["top"], monitor["width"], monitor["height"]
        overlap_w = max(0, min(left + width, ml + mw) - max(left, ml))
        overlap_h = max(0, min(top + height, mt + mh) - max(top, mt))
        area = overlap_w * overlap_h
        if area > best_area:
            best_area = area
            best_index = index
    return best_index if best_area >= 0 else 0
