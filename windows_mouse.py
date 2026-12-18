"""Small Win32 mouse helper using physical desktop coordinates."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from desktop_input import _INPUT, _MOUSEINPUT, _IS_WINDOWS, _user32

_INPUT_MOUSE = 0
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_WHEEL = 0x0800
_WHEEL_DELTA = 120

_SM_CXSCREEN = 0
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79

if _IS_WINDOWS:
    _user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _user32.SetPhysicalCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
    _user32.SetPhysicalCursorPos.restype = wintypes.BOOL


def _require_windows() -> None:
    if not _IS_WINDOWS:
        raise OSError("WindowsMouse requires Windows")


def _last_error(operation: str) -> OSError:
    code = ctypes.get_last_error()
    return OSError(code, f"{operation} failed", None, code)


class WindowsMouse:
    """Read physical desktop geometry and inject Win32 mouse input."""

    def position(self) -> tuple[int, int]:
        _require_windows()
        point = wintypes.POINT()
        if not _user32.GetPhysicalCursorPos(ctypes.byref(point)):
            raise _last_error("GetPhysicalCursorPos")
        return int(point.x), int(point.y)

    def bounds(self) -> tuple[int, int, int, int]:
        _require_windows()
        left = int(_user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
        top = int(_user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
        width = int(_user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN))
        height = int(_user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN))
        if width <= 0 or height <= 0:
            raise _last_error("GetSystemMetrics virtual desktop")
        return left, top, left + width - 1, top + height - 1

    def primary_width(self) -> int:
        _require_windows()
        width = int(_user32.GetSystemMetrics(_SM_CXSCREEN))
        if width <= 0:
            raise _last_error("GetSystemMetrics primary screen")
        return width

    def move(self, x: int, y: int) -> None:
        _require_windows()
        if not _user32.SetPhysicalCursorPos(int(x), int(y)):
            raise _last_error("SetPhysicalCursorPos")

    @staticmethod
    def _send(flags: int, data: int = 0) -> None:
        _require_windows()
        event = _INPUT(
            type=_INPUT_MOUSE,
            mi=_MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0),
        )
        if _user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_INPUT)) != 1:
            raise _last_error("SendInput")

    def button(self, name: str, down: bool) -> None:
        flags = {
            ("left", True): _MOUSEEVENTF_LEFTDOWN,
            ("left", False): _MOUSEEVENTF_LEFTUP,
            ("right", True): _MOUSEEVENTF_RIGHTDOWN,
            ("right", False): _MOUSEEVENTF_RIGHTUP,
        }.get((name, bool(down)))
        if flags is None:
            raise ValueError("name must be 'left' or 'right'")
        self._send(flags)

    def scroll(self, steps: int) -> None:
        self._send(_MOUSEEVENTF_WHEEL, int(steps) * _WHEEL_DELTA)
