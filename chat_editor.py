"""A short-lived native Windows editor for the explicit VRChat typing session."""

import ctypes
from ctypes import wintypes as w
import os
import threading
import time
from typing import NamedTuple

from desktop_preview import Preview
from vrchat_input import CHATBOX_LIMIT


def _offset(text, index):
    return len(text[:index].replace("\n", "\r\n").encode("utf-16-le")) // 2


def _preview(raw, pair, previous):
    encoded = raw.encode("utf-16-le", "replace")

    def index(units):
        return len(encoded[:units * 2].decode("utf-16-le", "replace").replace("\r\n", "\n"))

    start, end = index(pair & 65535), index((pair >> 16) & 65535)
    backwards = (start != end and previous is not None and previous.selection[1] == end
                 and (previous.selection[0] != start or previous.caret == start))
    return Preview(raw.replace("\r\n", "\n"), start if backwards else end, (start, end))


if hasattr(ctypes, "WinDLL"):
    _api = ctypes.WinDLL("user32", use_last_error=True)
    _imm = ctypes.WinDLL("imm32", use_last_error=True)
    _api.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU,
                                      w.HINSTANCE, w.LPVOID)
    _api.CreateWindowExW.restype = w.HWND
    _api.GetForegroundWindow.restype = w.HWND
    _api.GetFocus.restype = w.HWND
    for _name in ("SetForegroundWindow", "SetFocus", "DestroyWindow", "IsWindow"):
        getattr(_api, _name).argtypes = (w.HWND,)
    _api.SetFocus.restype = w.HWND
    _api.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
    _api.AttachThreadInput.argtypes = (w.DWORD, w.DWORD, w.BOOL)
    _api.ShowWindow.argtypes = (w.HWND, ctypes.c_int)
    _api.GetWindowTextW.argtypes = (w.HWND, w.LPWSTR, ctypes.c_int)
    _api.SetWindowTextW.argtypes = (w.HWND, w.LPCWSTR)
    _api.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    _api.SendMessageW.restype = ctypes.c_ssize_t
    _api.PeekMessageW.argtypes = (ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT)
    _api.MsgWaitForMultipleObjectsEx.argtypes = (w.DWORD, ctypes.POINTER(w.HANDLE), w.DWORD,
                                                  w.DWORD, w.DWORD)
    _api.TranslateMessage.argtypes = (ctypes.POINTER(w.MSG),)
    _api.DispatchMessageW.argtypes = (ctypes.POINTER(w.MSG),)
    _api.DispatchMessageW.restype = ctypes.c_ssize_t
    _imm.ImmGetContext.argtypes = (w.HWND,)
    _imm.ImmGetContext.restype = w.HANDLE
    _imm.ImmReleaseContext.argtypes = (w.HWND, w.HANDLE)
    _imm.ImmGetCompositionStringW.argtypes = (w.HANDLE, w.DWORD, w.LPVOID, w.DWORD)
    _imm.ImmGetCompositionStringW.restype = w.LONG


class Reading(NamedTuple):
    text: str
    caret: int


def _composition(edit):
    """Read the uncommitted string on the EDIT's thread, separately from its value."""
    context = _imm.ImmGetContext(edit)
    if not context:
        return None
    try:
        get = _imm.ImmGetCompositionStringW
        size = get(context, 8, None, 0)  # GCS_COMPSTR, bytes
        if size <= 0:
            return None
        # An incomplete read still means Enter belongs to Windows.
        if size > 4 * CHATBOX_LIMIT or size % 2:
            return Reading("", 0)
        buf = ctypes.create_string_buffer(size)
        count = get(context, 8, buf, size)
        if not 0 < count <= size or count % 2:
            return Reading("", 0)
        data = buf.raw[:count]
        cursor = get(context, 0x80, None, 0)  # GCS_CURSORPOS, UTF-16 units
        text = data.decode("utf-16-le", "replace").rstrip("\0")
        at = len(data[:2 * cursor].decode("utf-16-le", "ignore")) if cursor >= 0 else len(text)
        return Reading(text, min(at, len(text)))
    finally:
        _imm.ImmReleaseContext(edit, context)


def _activate(root, edit, previous, previous_tid):
    if _api.GetForegroundWindow() != previous:
        return
    if _api.SetForegroundWindow(root):
        _api.SetFocus(edit)
        return
    # The VR shortcut is not a Windows mouse click. Focus the new edit only
    # during this explicit opening, never on a later change of foreground.
    tid = _api.GetWindowThreadProcessId(root, None)
    if (not previous_tid or previous_tid == tid or _api.GetForegroundWindow() != previous
            or not _api.AttachThreadInput(tid, previous_tid, True)):
        return
    try:
        if _api.GetForegroundWindow() == previous and _api.SetForegroundWindow(root):
            _api.SetFocus(edit)
    finally:
        _api.AttachThreadInput(tid, previous_tid, False)


class _EditorFocus:
    """Allow a short opening retry, then only recover within our own window."""

    def __init__(self, root, edit, previous, previous_tid):
        self.root, self.edit = root, edit
        self.previous, self.previous_tid = previous, previous_tid
        self.opened = time.monotonic()
        self.attempts = 0
        self.owned = False
        self.first_focus = None
        self.lost_at = None
        self.next_focus = 0.0

    def poll(self, now):
        foreground = _api.GetForegroundWindow()
        if foreground == self.root:
            self.owned = True
            focus = _api.GetFocus()
            if focus == self.edit:
                self.lost_at = None
                # Windows can briefly report English while restoring the IME
                # for this new thread. Keep the connecting hint until it settles.
                if self.first_focus is None:
                    self.first_focus = now
                if now - self.first_focus < 0.22:
                    return "waiting"
                return "ready"
            if focus in (None, self.root) and now >= self.next_focus:
                _api.SetFocus(self.edit)
                self.next_focus = now + 0.10
        elif not self.owned:
            if foreground and foreground != self.previous:
                return "foreground_changed"
            age = now - self.opened
            if age >= 1.2:
                return "foreground_denied"
            if foreground == self.previous and self.attempts < 3 and age >= (0, .15, .45)[self.attempts]:
                if self.previous and _api.GetWindowThreadProcessId(self.previous, None) != self.previous_tid:
                    return "foreground_changed"
                self.attempts += 1
                _activate(self.root, self.edit, self.previous, self.previous_tid)
            return "waiting"
        # Never pull focus back from another app. The IME may briefly take
        # focus while updating its candidate window and return it on its own.
        if self.lost_at is None:
            self.lost_at = now
        return "focus_lost" if now - self.lost_at >= 0.6 else "waiting"


class ChatEditor:
    """The UIA writer may only target this process and this exact top-level HWND."""

    def __init__(self, draft):
        self._preview = Preview(draft.text, draft.caret, draft.selection)
        self._sent = None
        self.reading = None
        self.sampled_at = 0.0
        self.root = None
        self.reason = "window_closed"
        self.done = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="Chatbox-IME", daemon=True)
        self._thread.start()

    @property
    def preview(self):
        # Hide the last published EDIT sample immediately, even if another
        # Enter or a close arrives before the window thread gets its next turn.
        return Preview("", 0, (0, 0)) if self._sent is not None else self._preview

    def clear_sent(self, text):
        self._sent = text

    def _clear_on_owner(self, edit, buffer):
        sent = self._sent
        _api.GetWindowTextW(edit, buffer, len(buffer))
        if buffer.value.replace("\r\n", "\n") == sent:
            if not _api.SetWindowTextW(edit, ""):
                return False
            self._preview = Preview("", 0, (0, 0))
        else:
            # Physical input may have changed the text since submission.
            self._preview = _preview(buffer.value, _api.SendMessageW(edit, 0x00B0, 0, 0), self._preview)
        self._sent = None
        return True

    @property
    def composing(self):
        return self.reading is not None

    def accepts(self, ticket):
        return bool(self.root and not self.done and ticket and ticket[:2] == (os.getpid(), self.root)
                    and _api.GetForegroundWindow() == self.root
                    and self.sampled_at and time.monotonic() - self.sampled_at < 0.25)

    def close(self):
        self._stop.set()
        self._thread.join(timeout=0.25)

    def _run(self):
        # A hidden or NOACTIVATE window cannot be the Windows IME owner.
        previous = _api.GetForegroundWindow()
        previous_tid = _api.GetWindowThreadProcessId(previous, None) if previous else 0
        root = None
        try:
            root = _api.CreateWindowExW(0x80, "STATIC", "Spatial Keyboard  ·  VRChat",
                                        0x80C00000, 24, max(0, _api.GetSystemMetrics(1) - 155),
                                        388, 80, None, None, None, None)
            if not root or self._stop.is_set():
                return
            raw = self.preview.text.replace("\n", "\r\n")
            # Multiline, auto-scroll, want return. Only the explicit VR submit
            # action may send OSC, including when a physical keyboard is used.
            edit = _api.CreateWindowExW(0, "EDIT", raw, 0x500010C4, 0, 0, 378, 48,
                                        root, None, None, None)
            if not edit:
                return
            _api.SendMessageW(edit, 0x00C5, CHATBOX_LIMIT, 0)  # EM_SETLIMITTEXT
            start, end = self.preview.selection
            if start == self.preview.caret:
                start, end = end, start
            _api.SendMessageW(edit, 0x00B1, _offset(self.preview.text, start),
                              _offset(self.preview.text, end))
            if self._stop.is_set() or _api.GetForegroundWindow() != previous:
                self.reason = "foreground_changed"
                return
            _api.ShowWindow(root, 4)  # SW_SHOWNOACTIVATE
            focus = _EditorFocus(root, edit, previous, previous_tid)
            message = w.MSG()
            buffer = ctypes.create_unicode_buffer(CHATBOX_LIMIT * 2 + 1)
            while not self._stop.is_set():
                # Clear only our own EDIT, before dispatching the next keystroke.
                if self._sent is not None and not self._clear_on_owner(edit, buffer):
                    self.reason = "clear_failed"
                    return
                while _api.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                    _api.TranslateMessage(ctypes.byref(message))
                    _api.DispatchMessageW(ctypes.byref(message))
                if not _api.IsWindow(edit):
                    return
                state = focus.poll(time.monotonic())
                if state == "ready":
                    _api.GetWindowTextW(edit, buffer, len(buffer))
                    selection = _api.SendMessageW(edit, 0x00B0, 0, 0)  # EM_GETSEL
                    self.reading = _composition(edit)
                    self._preview = _preview(buffer.value, selection, self._preview)
                    self.sampled_at = time.monotonic()
                    self.root = root
                else:
                    self.sampled_at = 0.0
                    if state != "waiting":
                        self.reason = state
                        return
                # Service synchronous UIA and IME calls immediately. A timed
                # sleep here adds a full frame to every property read.
                _api.MsgWaitForMultipleObjectsEx(0, None, 12, 0x04FF, 4)
        finally:
            self.done = True
            if root and _api.IsWindow(root):
                if (_api.GetForegroundWindow() == root and previous_tid
                        and _api.GetWindowThreadProcessId(previous, None) == previous_tid):
                    _api.SetForegroundWindow(previous)
                _api.DestroyWindow(root)
