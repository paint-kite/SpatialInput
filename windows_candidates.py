"""Read the active Windows candidate page and verify it again at selection."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import os

from windows_ime_candidates import CandidateGlyph, native_candidates


@dataclass(frozen=True)
class CandidatePage:
    host: int
    items: tuple[tuple[str, str | CandidateGlyph], ...]
    previous: bool
    next: bool
    provider: str = "microsoft"
    # A blinking caret in the spelling must not invalidate a held candidate.
    spelling: CandidateGlyph | None = field(default=None, compare=False, repr=False)

    def allows(self, action):
        if action == "PREV":
            return self.previous
        if action == "NEXT":
            return self.next
        return action in {f"PICK{i}" for i in range(len(self.items))}


@dataclass(frozen=True)
class CandidateAction:
    page: CandidatePage
    action: str


if hasattr(ctypes, "WinDLL"):
    _user = ctypes.WinDLL("user32", use_last_error=True)
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _user.FindWindowExW.argtypes = (wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
    _user.FindWindowExW.restype = wintypes.HWND
    _user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    _user.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user.GetKeyboardLayout.argtypes = (wintypes.DWORD,)
    _user.GetKeyboardLayout.restype = wintypes.HANDLE
    _user.IsWindowVisible.argtypes = (wintypes.HWND,)
    _kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel.OpenProcess.restype = wintypes.HANDLE
    _kernel.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)


def chinese_layout(hwnd):
    thread = _user.GetWindowThreadProcessId(hwnd, None)
    return bool(thread and ((_user.GetKeyboardLayout(thread) or 0) & 0xffff) == 0x0804)


def _input_host(hwnd):
    pid = wintypes.DWORD()
    if not _user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
        return False
    handle = _kernel.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        path = ctypes.create_unicode_buffer(1024)
        length = wintypes.DWORD(len(path))
        if not _kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(length)):
            return False
        base = os.path.join(os.environ["WINDIR"], "SystemApps", "").casefold()
        return (path.value.casefold().startswith(base)
                and os.path.basename(path.value).casefold() == "textinputhost.exe")
    finally:
        _kernel.CloseHandle(handle)


def _hosts():
    # Immersive ApplicationFrameWindow instances are absent from EnumWindows.
    frame = None
    for _ in range(48):
        frame = _user.FindWindowExW(None, frame, "ApplicationFrameWindow", None)
        if not frame:
            break
        if _user.IsWindowVisible(frame):
            child = _user.FindWindowExW(frame, None, "Windows.UI.Core.CoreWindow", None)
            if child and _user.IsWindowVisible(child) and _input_host(child):
                yield child


def _parse(host, rows):
    items = []
    buttons = {}
    for row in rows:
        if row.CachedIsOffscreen or not row.CachedIsEnabled:
            continue
        if row.CachedControlType == 50007:  # ListItem
            key, word = row.CachedAccessKey, row.CachedName
            if (len(items) >= 9 or key != str(len(items)+1) or not word
                    or len(word) > 128 or "\n" in word or "\r" in word):
                return None, {}
            buttons[f"PICK{len(items)}"] = row
            items.append((key, word))
        elif row.CachedControlType == 50000:
            if row.CachedAutomationId == "TEMPLATE_PART_PagePreviousButton":
                buttons["PREV"] = row
            elif row.CachedAutomationId == "TEMPLATE_PART_PageNextButton":
                buttons["NEXT"] = row
    if not items:
        return None, {}
    return CandidatePage(host, tuple(items), "PREV" in buttons, "NEXT" in buttons), buttons


class WindowsCandidates:
    def __init__(self, automation, uia):
        self.automation = automation
        self.invoke = uia.IUIAutomationInvokePattern
        self.menu = automation.CreatePropertyCondition(30011, "IME_Candidate_Window")
        self.panel = automation.CreatePropertyCondition(30011, "TEMPLATE_PART_CandidatePanel")
        self.all = automation.CreateTrueCondition()
        self.cache = automation.CreateCacheRequest()
        for prop in (30003, 30005, 30007, 30010, 30011, 30022):
            self.cache.AddProperty(prop)

    def _current(self):
        for hwnd in _hosts():
            root = self.automation.ElementFromHandle(hwnd)
            menu = root.FindFirst(2, self.menu)
            if not menu or menu.CurrentIsOffscreen:
                continue
            panel = menu.FindFirst(4, self.panel)
            if not panel or panel.CurrentIsOffscreen:
                continue
            found = panel.FindAllBuildCache(2, self.all, self.cache)
            if found and 0 < found.Length <= 48:
                return _parse(hwnd, (found.GetElement(i) for i in range(found.Length)))
        return None, {}

    def read(self):
        try:
            native = native_candidates()
            if native:
                vendor, hwnd, words, spelling = native
                items = tuple((str(i), word) for i, word in enumerate(words, 1))
                # A visible but unreadable page still owns Enter and Space.
                return CandidatePage(hwnd, items, bool(items), bool(items), vendor, spelling)
            return self._current()[0]
        except Exception:
            # The menu is destroyed asynchronously when IME composition ends.
            return None

    def perform(self, command, valid):
        try:
            if command.page.provider != "microsoft":
                return False
            page, buttons = self._current()
            if not page or command.page != page or command.action not in buttons:
                return False
            item = buttons[command.action]
            invoke = item.GetCurrentPattern(10000).QueryInterface(self.invoke)
            if not valid():
                return False
            invoke.Invoke()
            return True
        except Exception:
            # Never replace a failed Invoke with a digit or a second text insert.
            return False
