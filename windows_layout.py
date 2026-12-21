"""Windows monitor geometry and saved widget placement."""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path


def monitors():
    """Return display and work rectangles in physical desktop coordinates."""
    user32 = ctypes.windll.user32

    class MonitorInfo(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
            ("szDevice", wintypes.WCHAR * 32),
        ]

    callback_type = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
        ctypes.POINTER(wintypes.RECT), wintypes.LPARAM,
    )
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, callback_type, wintypes.LPARAM]
    user32.EnumDisplayMonitors.restype = wintypes.BOOL
    result = []

    def add(handle, _hdc, _rect, _data):
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(MonitorInfo)
        if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            display = info.rcMonitor
            work = info.rcWork
            result.append({
                "device": info.szDevice,
                "primary": bool(info.dwFlags & 1),
                "display": (display.left, display.top, display.right, display.bottom),
                "work": (work.left, work.top, work.right, work.bottom),
            })
        return True

    if not user32.EnumDisplayMonitors(None, None, callback_type(add), 0):
        raise OSError("Não foi possível detectar os monitores")
    return sorted(result, key=lambda item: (not item["primary"], item["device"]))


def select_monitor(items, selector):
    if not items:
        raise ValueError("Nenhum monitor detectado")
    if selector == "secondary":
        return next((item for item in items if not item["primary"]), items[0])
    if selector in (None, "primary"):
        return next((item for item in items if item["primary"]), items[0])
    if isinstance(selector, str) and selector.isdecimal():
        index = int(selector) - 1
        if 0 <= index < len(items):
            return items[index]
        raise ValueError("Número de monitor indisponível")
    return next((item for item in items if item["device"] == selector), items[0])


def clamp(x, y, width, height, work):
    left, top, right, bottom = work
    return (
        max(left, min(int(x), right - width)),
        max(top, min(int(y), bottom - height)),
    )


def default_position(width, height, work):
    left, top, right, bottom = work
    return clamp(right - width - 16, bottom - height - 12, width, height, work)


def monitor_at(items, x, y):
    return next((item for item in items if item["display"][0] <= x < item["display"][2]
                 and item["display"][1] <= y < item["display"][3]), None)


def settings_path():
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return base / "QuotaBar" / "settings.json"


def load_settings():
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data):
    target = settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(target)
