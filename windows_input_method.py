"""Read and switch the input method of a verified Windows editor on the UIA worker."""

import ctypes
from ctypes import wintypes as w
from functools import lru_cache
from uuid import UUID


_TIP_SORT_KEY = (r"Software\Microsoft\CTF\SortOrder\AssemblyItem"
                 r"\0x00000804\{34745C63-B2F0-4784-8B67-5E12C8701A31}")
_TIP_REGISTERED_KEY = r"Software\Microsoft\CTF\TIP"


def _configured_chinese_tips(registry=None):
    """Distinct Chinese text services can share a single keyboard layout."""
    if registry is None:
        try:
            import winreg as registry
        except ImportError:
            return []

    def guid(key, name):
        value = UUID(str(registry.QueryValueEx(key, name)[0]))
        if not value.int:
            raise ValueError("empty profile")
        return "{" + str(value).upper() + "}"

    def enabled(clsid, profile):
        path = rf"{_TIP_REGISTERED_KEY}\{clsid}\LanguageProfile\0x00000804\{profile}"
        registered = False
        # A user's explicit Enable overrides the machine default.
        for root in (registry.HKEY_CURRENT_USER, registry.HKEY_LOCAL_MACHINE):
            try:
                with registry.OpenKey(root, path) as key:
                    registered = True
                    return bool(registry.QueryValueEx(key, "Enable")[0])
            except OSError:
                continue
        return registered

    items = []
    try:
        with registry.OpenKey(registry.HKEY_CURRENT_USER, _TIP_SORT_KEY) as order:
            for index in range(registry.QueryInfoKey(order)[0]):
                try:
                    with registry.OpenKey(order, registry.EnumKey(order, index)) as key:
                        identity = guid(key, "CLSID"), guid(key, "Profile")
                    if identity not in items and enabled(*identity):
                        items.append(identity)
                except (OSError, ValueError):
                    continue
    except OSError:
        pass
    return items


class _GuiThreadInfo(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("flags", w.DWORD),
                *((name, w.HWND) for name in ("active", "focus", "capture", "menu", "move", "caret")),
                ("rect", w.RECT)]


if hasattr(ctypes, "WinDLL"):
    _user = ctypes.WinDLL("user32", use_last_error=True)
    _imm = ctypes.WinDLL("imm32", use_last_error=True)
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _user.GetForegroundWindow.restype = w.HWND
    _user.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
    _user.GetKeyboardLayout.argtypes = (w.DWORD,)
    _user.GetKeyboardLayout.restype = w.HANDLE
    _user.GetKeyboardLayoutList.argtypes = (ctypes.c_int, ctypes.POINTER(w.HANDLE))
    _user.GetGUIThreadInfo.argtypes = (w.DWORD, ctypes.POINTER(_GuiThreadInfo))
    _user.GetAncestor.argtypes = (w.HWND, w.UINT)
    _user.GetAncestor.restype = w.HWND
    _user.PostMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    _user.SendMessageTimeoutW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT,
                                           w.UINT, ctypes.POINTER(ctypes.c_size_t))
    _user.SendMessageTimeoutW.restype = ctypes.c_ssize_t
    _imm.ImmGetDefaultIMEWnd.argtypes = (w.HWND,)
    _imm.ImmGetDefaultIMEWnd.restype = w.HWND
    _kernel.GetLocaleInfoW.argtypes = (w.DWORD, w.DWORD, w.LPWSTR, ctypes.c_int)


def _target(root):
    tid = _user.GetWindowThreadProcessId(root, None)
    info = _GuiThreadInfo(size=ctypes.sizeof(_GuiThreadInfo))
    if not tid or not _user.GetGUIThreadInfo(tid, ctypes.byref(info)):
        return None, None
    if not info.focus or _user.GetAncestor(info.focus, 2) != root:
        return None, None
    tid = _user.GetWindowThreadProcessId(info.focus, None)
    return info.focus, _user.GetKeyboardLayout(tid) if tid else None


def _ime_value(hwnd, command):
    result = ctypes.c_size_t()
    if hwnd and _user.SendMessageTimeoutW(hwnd, 0x0283, command, 0, 2, 20, ctypes.byref(result)):
        return result.value
    return None


@lru_cache(maxsize=32)
def _language(lang):
    if lang & 0x3ff == 9:
        return "ENG"
    buf = ctypes.create_unicode_buffer(16)
    if _kernel.GetLocaleInfoW(lang, 0x59, buf, len(buf)):  # LOCALE_SISO639LANGNAME
        return buf.value.upper()
    return "IME"


def input_badge(root):
    focus, layout = _target(root)
    if not layout:
        return "IME"
    lang = layout & 0xffff
    if lang != 0x0804:
        return _language(lang)
    ime = _imm.ImmGetDefaultIMEWnd(focus)
    opened = _ime_value(ime, 5)  # IMC_GETOPENSTATUS
    if opened == 0:
        return "英"
    mode = _ime_value(ime, 1)  # IMC_GETCONVERSIONMODE
    if mode is None:
        return "拼"
    return "中" if mode & 1 else "英"


def switch_method(root, send_keys):
    """Switch the verified editor's configured Chinese TIP or keyboard layout."""
    focus, current = _target(root)
    if not current:
        return False
    handles = (w.HANDLE * 64)()
    layouts = list(handles[:_user.GetKeyboardLayoutList(len(handles), handles)])
    if current not in layouts:
        return False
    chinese = current & 0xffff == 0x0804
    tips = _configured_chinese_tips() if chinese else []
    toggle = chinese and (input_badge(root) == "英" or (len(layouts) == 1 and len(tips) < 2))
    if _user.GetForegroundWindow() != root or _target(root) != (focus, current):
        return False
    if toggle:
        return send_keys(((0x10, False, False), (0x10, True, False)))
    if len(tips) >= 2:
        # Let Windows cycle profiles even when their layout handles match.
        return send_keys(((0x5B, False, True), (0x20, False, False),
                          (0x20, True, False), (0x5B, True, True)))
    if len(layouts) < 2:
        return False
    next_layout = layouts[(layouts.index(current) + 1) % len(layouts)]
    return bool(_user.PostMessageW(focus, 0x0050, 2, next_layout))
