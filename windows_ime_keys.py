"""Translate text tokens to real-key sequences for Windows IME input.

This module only describes key events.  It neither changes IME state nor sends
input; the caller remains responsible for checking ``has_unsafe_modifiers``
immediately before submitting the returned sequence.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes


_VK_BACK = 0x08
_VK_RETURN = 0x0D
_VK_SHIFT = 0x10
_VK_LEFT = 0x25
_VK_UP = 0x26
_VK_RIGHT = 0x27
_VK_DOWN = 0x28
_VK_CONTROL = 0x11
_VK_MENU = 0x12
_VK_CAPITAL = 0x14
_VK_LWIN = 0x5B
_VK_RWIN = 0x5C

_SHIFT_STATE = 0x01

_user32 = ctypes.WinDLL("user32", use_last_error=True)

_GetWindowThreadProcessId = _user32.GetWindowThreadProcessId
_GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
_GetWindowThreadProcessId.restype = wintypes.DWORD

_GetKeyboardLayout = _user32.GetKeyboardLayout
_GetKeyboardLayout.argtypes = (wintypes.DWORD,)
_GetKeyboardLayout.restype = wintypes.HANDLE

_VkKeyScanExW = _user32.VkKeyScanExW
_VkKeyScanExW.argtypes = (wintypes.WCHAR, wintypes.HANDLE)
_VkKeyScanExW.restype = ctypes.c_short

_GetKeyState = _user32.GetKeyState
_GetKeyState.argtypes = (ctypes.c_int,)
_GetKeyState.restype = ctypes.c_short

_GetAsyncKeyState = _user32.GetAsyncKeyState
_GetAsyncKeyState.argtypes = (ctypes.c_int,)
_GetAsyncKeyState.restype = ctypes.c_short


def has_unsafe_modifiers(*, include_shift: bool = True) -> bool:
    """Return whether a held physical modifier could alter injected key input.

    Shift is included by default because it can change letters and punctuation.
    Set ``include_shift=False`` only if the caller has another way to serialize
    Shift state safely.  Caps Lock is a toggle, not a held unsafe modifier.
    """

    keys = [_VK_CONTROL, _VK_MENU, _VK_LWIN, _VK_RWIN]
    if include_shift:
        keys.append(_VK_SHIFT)
    return any(_GetAsyncKeyState(vk) & 0x8000 for vk in keys)


_DIRECTION_KEYS = {
    "LEFT": _VK_LEFT, "RIGHT": _VK_RIGHT, "UP": _VK_UP, "DOWN": _VK_DOWN,
}


def ime_key_sequence(token: str, hwnd: int) -> tuple[tuple[int, bool, bool], ...] | None:
    """Map one token using the target window thread's keyboard layout.

    Each result item is ``(virtual_key, is_key_up, is_extended)``.  ``None`` means that no
    conservative real-key mapping is available and literal Unicode input may be
    used instead.  Ctrl/Alt mappings (including AltGr) are deliberately refused.
    """

    if token == "BACKSPACE":
        return ((_VK_BACK, False, False), (_VK_BACK, True, False))
    if token == "ENTER":
        return ((_VK_RETURN, False, False), (_VK_RETURN, True, False))
    if token == "SHIFT+ENTER":
        return ((_VK_SHIFT, False, False), (_VK_RETURN, False, False),
                (_VK_RETURN, True, False), (_VK_SHIFT, True, False))
    direction = token.removeprefix("SHIFT+")
    if direction in _DIRECTION_KEYS:
        vk = _DIRECTION_KEYS[direction]
        extended = True
        if token.startswith("SHIFT+"):
            return ((_VK_SHIFT, False, False), (vk, False, extended),
                    (vk, True, extended), (_VK_SHIFT, True, False))
        return ((vk, False, extended), (vk, True, extended))
    if len(token) != 1 or ord(token) > 0xFFFF or not hwnd:
        return None

    thread_id = int(_GetWindowThreadProcessId(wintypes.HWND(hwnd), None))
    if not thread_id:
        return None
    layout = _GetKeyboardLayout(thread_id)
    if not layout:
        return None

    mapped = int(_VkKeyScanExW(token, layout))
    if mapped == -1:
        return None
    packed = mapped & 0xFFFF
    vk = packed & 0xFF
    modifiers = (packed >> 8) & 0xFF

    # Bits other than Shift require state we cannot safely synthesize here.
    if modifiers & ~_SHIFT_STATE:
        return None

    needs_shift = bool(modifiers & _SHIFT_STATE)
    # VkKeyScanEx describes the nominal layout mapping.  For ASCII English
    # letters, an active Caps Lock reverses Shift's effect, so compensate while
    # leaving locale-specific/non-letter mappings exactly as the layout reports.
    if token.isascii() and token.isalpha() and (_GetKeyState(_VK_CAPITAL) & 1):
        needs_shift = not needs_shift

    if needs_shift:
        return (
            (_VK_SHIFT, False, False),
            (vk, False, False),
            (vk, True, False),
            (_VK_SHIFT, True, False),
        )
    return ((vk, False, False), (vk, True, False))


__all__ = ["has_unsafe_modifiers", "ime_key_sequence"]
