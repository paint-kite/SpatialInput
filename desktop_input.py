"""Conservative, focus-guarded text input for Windows desktop controls.

UI Automation is kept on a worker thread.  Callers may sample ``focus()`` at a
high rate without making a COM call; ``write()`` merely appends to a small
bounded queue.  Only the visible desktop keyboard requests a text preview.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import queue
import threading
import time
from typing import Hashable, Optional

from desktop_preview import Preview, read_preview
from windows_candidates import CandidateAction, CandidatePage, WindowsCandidates, chinese_layout

_IS_WINDOWS = hasattr(ctypes, "WinDLL")
if _IS_WINDOWS:
    from windows_ime_keys import has_unsafe_modifiers, ime_key_sequence
    from windows_input_method import input_badge, switch_method

# UI Automation constants (from UIAutomationClient.h).
_UIA_VALUE_PATTERN_ID = 10002
_UIA_TEXT_PATTERN_ID = 10014
_UIA_CONTROL_TYPE_PROPERTY_ID = 30003
_UIA_HAS_KEYBOARD_FOCUS_PROPERTY_ID = 30008
_UIA_IS_ENABLED_PROPERTY_ID = 30010
_UIA_IS_PASSWORD_PROPERTY_ID = 30019
_UIA_PROCESS_ID_PROPERTY_ID = 30002
_UIA_NATIVE_WINDOW_HANDLE_PROPERTY_ID = 30020
_UIA_FRAMEWORK_ID_PROPERTY_ID = 30024
_UIA_COMBOBOX_CONTROL_TYPE_ID = 50003
_UIA_EDIT_CONTROL_TYPE_ID = 50004
_UIA_GROUP_CONTROL_TYPE_ID = 50026
_UIA_DOCUMENT_CONTROL_TYPE_ID = 50030
_UIA_IS_READ_ONLY_ATTRIBUTE_ID = 40015

_FOCUS_MAX_AGE = 0.4
_PREVIEW_MISSING_GRACE = 0.22
_KEY_MAX_AGE = 0.4
_CLICK_RECHECK_SECONDS = 0.25
_GA_ROOT = 2
_CONSOLE_CLASSES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"}

_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_KEYEVENTF_EXTENDEDKEY = 0x0001
_VK_LBUTTON = 0x01


@dataclass(frozen=True)
class _FocusedEdit:
    ticket: tuple[int, int, tuple[int, ...]]
    bounds: tuple[int, int, int, int] | None


@dataclass(frozen=True)
class _PendingClick:
    root: int
    x: int
    y: int
    expires: float
    foreground_at_press: int


if _IS_WINDOWS:
    _ULONG_PTR = wintypes.WPARAM

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = (
            ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR),
        )

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = (("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD))

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = (
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        )

    class _INPUT_UNION(ctypes.Union):
        _fields_ = (("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT))

    class _INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = (("type", wintypes.DWORD), ("u", _INPUT_UNION))

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.GetForegroundWindow.argtypes = ()
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    _user32.GetAncestor.restype = wintypes.HWND
    _user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.GetPhysicalCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
    _user32.GetPhysicalCursorPos.restype = wintypes.BOOL
    _user32.WindowFromPhysicalPoint.argtypes = (wintypes.POINT,)
    _user32.WindowFromPhysicalPoint.restype = wintypes.HWND
    _user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)
    _user32.SendInput.restype = wintypes.UINT


class DesktopInput:
    """Track a writable focused UIA edit and inject focus-guarded keystrokes."""

    def __init__(self, poll_interval: float = 0.10, queue_size: int = 64, *, ime: bool = True) -> None:
        self.error: Optional[str] = None
        self._ime = ime
        self._poll_interval = max(0.01, float(poll_interval))
        self._commands: queue.Queue[tuple[Hashable, str | CandidateAction,
                                         float, int, bool]] = queue.Queue(
            maxsize=max(1, int(queue_size))
        )
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._refresh = False
        self._caret_interface = self._raw_walker = None
        self._focused: Optional[_FocusedEdit] = None
        self._focused_at = 0.0
        self._focus_errors = 0
        self._watch = None
        self._preview_watch = None
        self._preview: Preview | None = None
        self._preview_at = 0.0
        self._preview_success_at = 0.0
        self._caret_at = 0.0
        self._preview_missing = False
        self._candidates = None
        self._ime_page = None
        self._chinese = False
        self._badge = "IME"
        self._shift_owner = None
        self._output_at = 0.0
        self._generation = 0
        self._mouse_down = None
        self._drag_ticket = None
        self._pending_click: _PendingClick | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="DesktopInput-UIA", daemon=True
        )
        self._thread.start()

    def focus(self) -> Optional[Hashable]:
        """Return the last positively confirmed writable focused-control ID."""
        current = self._current_edit()
        return current.ticket if current is not None else None

    def _clear_worker_state(self) -> None:
        """Discard state that cannot safely cross a UIA worker restart."""
        with self._lock:
            self._release_shift()
            self._output_at = 0.0
            self._generation += 1
            self._focused = None
            self._focused_at = 0.0
            self._focus_errors = 0
            self._watch = self._preview = self._ime_page = None
            self._preview_at = 0.0
            self._preview_success_at = 0.0
            self._preview_missing = False
            self._chinese = False
            while True:
                try:
                    self._commands.get_nowait()
                except queue.Empty:
                    break

    def _current_edit(self) -> Optional[_FocusedEdit]:
        with self._lock:
            focused, confirmed_at = self._focused, self._focused_at
        if focused is None or time.monotonic() - confirmed_at > _FOCUS_MAX_AGE:
            return None
        return focused if focused.ticket[1] == _user32.GetForegroundWindow() else None

    def pointer_click(self, focus: Optional[Hashable], *, ray_press=False) -> tuple[Optional[Hashable], bool]:
        """Match one fresh press to the editor under it, even if focus arrives later."""
        if not _IS_WINDOWS:
            return None, False
        down = bool(_user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000)
        clicked = down and self._mouse_down is False
        if self._mouse_down and not down:
            if self._drag_ticket is not None and self._drag_ticket == focus:
                self._refresh_caret(focus)
            self._drag_ticket = None
        self._mouse_down = down
        now = time.monotonic()
        if clicked or ray_press:
            self._pending_click = None
            self._drag_ticket = None
            pos = wintypes.POINT()
            if not _user32.GetPhysicalCursorPos(ctypes.byref(pos)):
                return None, False
            hit = _user32.WindowFromPhysicalPoint(pos)
            root = _user32.GetAncestor(hit, _GA_ROOT) if hit else None
            if not root:
                return None, False
            # The preceding UIA sample might still point to a different field,
            # or to no editor at all. Only the clicked window can claim this press.
            self._pending_click = _PendingClick(root, pos.x, pos.y, now + _CLICK_RECHECK_SECONDS,
                                                _user32.GetForegroundWindow())
        press = self._pending_click
        if press is None:
            return None, False
        foreground = _user32.GetForegroundWindow()
        if now >= press.expires or foreground not in (press.foreground_at_press, press.root):
            self._pending_click = None
            return None, False
        if foreground != press.root:
            return None, False
        if press.foreground_at_press != press.root:
            # Once activated, the target cannot claim this click after losing focus.
            self._pending_click = _PendingClick(press.root, press.x, press.y, press.expires, press.root)
        if focus is None or focus[1] != press.root:
            return None, False
        current = self._current_edit()
        if current is None or current.ticket != focus or current.bounds is None:
            return None, False
        left, top, right, bottom = current.bounds
        if left >= right or top >= bottom:
            return None, False
        if left <= press.x < right and top <= press.y < bottom:
            self._pending_click = None
            self._drag_ticket = focus if down else None
            self._refresh_caret(focus)
            return current.ticket, False
        # Dismiss once. A corrected rectangle can still confirm this exact click.
        return None, clicked or ray_press

    def _refresh_caret(self, focus):
        with self._lock:
            if self._watch and self._watch[0] == focus:
                # Keep the last complete sample visible, but invalidate a read
                # that started before the press or the end of a drag.
                self._watch = (focus,)
                self._caret_at = 0.0
                self._refresh = True
                self._wake.set()

    def discard_pending(self, *, cancel_click=False, keep_preview=False, reset_pointer=False) -> None:
        if cancel_click:
            self._pending_click = None
            self._drag_ticket = None
        if reset_pointer:
            self._mouse_down = None
        with self._lock:
            self._release_shift()
            self._output_at = 0.0
            self._generation += 1
            if not keep_preview:
                self._watch = self._preview = self._ime_page = None
                self._preview_at = self._preview_success_at = 0.0
                self._preview_missing = False

    def watch(self, focus: Hashable | None) -> None:
        """Subscribe only for the visible editor. A new subscription invalidates in-flight reads."""
        with self._lock:
            if self._shift_owner is not None and self._shift_owner != focus:
                self._release_shift()
            if focus is None:
                self._watch = self._preview = self._ime_page = None
            elif self._watch is None or self._watch[0] != focus:
                self._watch = (focus,)
                self._caret_at = 0.0
                self._preview = self._ime_page = None
                self._preview_at = 0.0
                self._preview_success_at = 0.0
                self._preview_missing = False
                self._refresh = True
                self._wake.set()

    def preview(self, focus: Hashable) -> Preview | None:
        return self.preview_state(focus)[0]

    def preview_state(self, focus: Hashable) -> tuple[Preview | None, object | None, bool]:
        """Read text, its watch identity and whether it predates the last edit atomically."""
        if focus is None or self.focus() != focus:
            return None, None, False
        with self._lock:
            if self._watch is not None and self._watch[0] == focus and self._preview is not None:
                now = time.monotonic()
                valid = (now - self._preview_success_at <= _PREVIEW_MISSING_GRACE
                         if self._preview_missing else now - self._preview_at <= _FOCUS_MAX_AGE)
                if valid:
                    pending = self._preview_success_at <= self._output_at
                    return self._preview, self._preview_watch, pending
        return None, None, False

    def ime_status(self, focus: Hashable) -> tuple[bool, CandidatePage | None]:
        if focus is None or self.focus() != focus:
            return False, None
        with self._lock:
            if (self._watch and self._watch[0] == focus
                    and time.monotonic() - self._preview_at <= _FOCUS_MAX_AGE):
                return self._chinese, self._ime_page
        return False, None

    def ime_badge(self, focus):
        if focus is None or self.focus() != focus:
            return "IME"
        with self._lock:
            if (self._watch and self._watch[0] == focus
                    and time.monotonic() - self._preview_at <= _FOCUS_MAX_AGE):
                return self._badge
        return "IME"

    @staticmethod
    def create_chat_editor(draft):
        from chat_editor import ChatEditor
        return ChatEditor(draft)

    def editor_settled(self, focus, sampled_at):
        """A fresh read must follow the last queued edit before a Chatbox submission."""
        if focus is None or self.focus() != focus:
            return False
        with self._lock:
            return bool(self._watch and self._watch[0] == focus
                        and min(self._preview_at, sampled_at) >= self._output_at + 0.02
                        and time.monotonic() - self._preview_at <= _FOCUS_MAX_AGE)

    def switch_ime(self, focus):
        return self._enqueue(focus, "SWITCH_IME", False)

    def set_shift(self, focus, down):
        if self._enqueue(focus, "SHIFT_DOWN" if down else "SHIFT_UP", False):
            return True
        if not down:
            self.discard_pending(keep_preview=True)
        return False

    def _release_shift(self):
        # Called with _lock held. Never send key-up for a physical-only press.
        if self._shift_owner is not None:
            if self._send_key_sequence(((0xA0, True, False),)):
                self._shift_owner = None

    def _press_shift(self, ticket):
        if self._watch is None or self._watch[0] != ticket:
            return False
        if self._shift_owner == ticket:
            return True
        if self._shift_owner is not None or has_unsafe_modifiers():
            return False
        if not self._send_key_sequence(((0xA0, False, False),)):
            return False
        self._shift_owner = ticket
        return True

    def choose_ime(self, focus, page, action):
        if not page or not page.allows(action) or self.ime_status(focus)[1] != page:
            return False
        return self._enqueue(focus, CandidateAction(page, action), False)

    def write(self, expected_focus: Hashable, token: str) -> bool:
        """Queue one literal character or supported editing key without blocking."""
        if not isinstance(token, str) or (token not in _EDIT_TOKENS and len(token) != 1):
            return False
        return self._enqueue(expected_focus, token, False)

    def write_pinyin(self, expected_focus: Hashable, text: str) -> bool:
        """Queue one short lowercase ASCII pinyin run for batched key injection."""
        if (not isinstance(text, str) or not 1 <= len(text) <= 16
                or any(ch < "a" or ch > "z" for ch in text)):
            return False
        return self._enqueue(expected_focus, text, True)

    def write_letters(self, expected_focus: Hashable, text: str) -> bool:
        """Queue the confirmed spelling as one focus-checked keystroke batch."""
        if not isinstance(text, str) or not 1 <= len(text) <= 16 or not text.isascii() or not text.isalpha():
            return False
        return self._enqueue(expected_focus, text, True)

    def commit_ime_spelling(self, expected_focus: Hashable) -> bool:
        """Confirm an existing native composition, never a cached candidate."""
        return self._enqueue(expected_focus, "IME_ENTER", False)

    def _enqueue(self, expected_focus, text, is_pinyin):
        if self._stop.is_set() or expected_focus is None or self.focus() != expected_focus:
            return False
        with self._lock:
            try:
                self._commands.put_nowait((expected_focus, text, time.monotonic() + _KEY_MAX_AGE,
                                           self._generation, is_pinyin))
                self._output_at = float("inf")
                self._wake.set()
                return True
            except queue.Full:
                return False

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        self.discard_pending()
        self._thread.join(timeout=1.0)
        with self._lock:
            self._focused = None

    def _publish(self, value: Optional[_FocusedEdit]) -> None:
        with self._lock:
            if self._focused and (value is None or self._focused.ticket != value.ticket):
                self._release_shift()
                self._output_at = 0.0
                self._generation += 1
                self._watch = self._preview = self._ime_page = None
                self._preview_at = self._preview_success_at = 0.0
                self._preview_missing = False
            self._focused = value
            self._focused_at = time.monotonic()

    def _run(self) -> None:
        if not _IS_WINDOWS:
            self.error = "DesktopInput requires Windows"
            return
        retry_delay = max(0.25, self._poll_interval)
        while not self._stop.is_set():
            try:
                self._run_once()
                if not self._stop.is_set() and self.error is None:
                    self.error = "UI Automation worker stopped unexpectedly"
            except Exception as exc:
                self.error = f"UI Automation unavailable: {type(exc).__name__}"
            if self._stop.is_set():
                return
            self._clear_worker_state()
            self._stop.wait(retry_delay)

    def _run_once(self) -> None:
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        try:
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as UIA

            automation = comtypes.client.CreateObject(
                UIA.CUIAutomation, interface=UIA.IUIAutomation
            )
            self._value_pattern_interface = UIA.IUIAutomationValuePattern
            self._text_pattern_interface = UIA.IUIAutomationTextPattern
            self._caret_interface = getattr(UIA, "IUIAutomationTextPattern2", None)
            self._raw_walker = automation.RawViewWalker
            if self._ime:
                try:
                    self._candidates = WindowsCandidates(automation, UIA)
                except Exception:
                    self._candidates = None
            walker = automation.ControlViewWalker
            self.error = None
            self._event_loop(automation, walker)
        finally:
            self._candidates = None
            self._raw_walker = None
            comtypes.CoUninitialize()

    def _event_loop(self, automation, walker) -> None:
        next_check = 0.0
        while not self._stop.is_set():
            self._wake.clear()
            with self._lock:
                if self._refresh:
                    next_check = 0.0
                    self._refresh = False
            if time.monotonic() >= next_check and self._commands.empty():
                self._publish(self._inspect_focus(automation, walker, sample=True))
                next_check = time.monotonic() + self._poll_interval
            try:
                expected, token, expires_at, generation, is_pinyin = self._commands.get_nowait()
            except queue.Empty:
                self._wake.wait(max(0, next_check - time.monotonic()))
                continue
            if token == "SHIFT_UP":
                # Even a slow or expired UIA read must never strand a key.
                with self._lock:
                    if generation == self._generation and self._shift_owner == expected:
                        self._release_shift()
                    if generation == self._generation and self._commands.empty():
                        self._output_at = time.monotonic()
                continue
            if generation != self._generation or time.monotonic() >= expires_at:
                continue
            # A normal Enter goes directly to Windows even if it beats the
            # first candidate snapshot. A cached IME page needs a live check
            # so a dismissed composition cannot turn into a chat submission.
            confirm_spelling = token == "IME_ENTER"
            confirmed = self._inspect_focus(automation, walker, sample=confirm_spelling)
            self._publish(confirmed)
            # Refresh once Windows has had a chance to process the keystroke.
            next_check = min(next_check, time.monotonic() + 0.025)
            if (not self._stop.is_set() and time.monotonic() < expires_at and confirmed is not None
                    and expected == confirmed.ticket
                    and expected[1] == _user32.GetForegroundWindow()):
                if confirm_spelling:
                    if not self.ime_status(expected)[1]:
                        continue
                    token = "ENTER"
                if isinstance(token, CandidateAction):
                    self._invoke_candidate(automation, walker, expected, token, generation, expires_at)
                    next_check = time.monotonic() + 0.025
                    continue
                with self._lock:
                    if generation == self._generation:
                        self._ime_page = None
                        if token == "SHIFT_DOWN":
                            result = self._press_shift(expected)
                        elif token == "SWITCH_IME":
                            result = (not has_unsafe_modifiers()
                                      and switch_method(expected[1], self._send_key_sequence))
                        else:
                            result = (self._send_pinyin(token, expected[1]) if is_pinyin
                                      else self._send_token(token, expected[1]))
                        if self._commands.empty() and result:
                            self._output_at = time.monotonic()
                        self.error = "Windows did not accept a keystroke." if result is False else None

    def _invoke_candidate(self, automation, walker, ticket, command, generation, expires):
        def valid():
            edit = self._inspect_focus(automation, walker)
            if (edit is None or ticket != edit.ticket or time.monotonic() >= expires
                    or self._stop.is_set() or has_unsafe_modifiers(include_shift=self._shift_owner is None)
                    or ticket[1] != _user32.GetForegroundWindow()):
                return False
            with self._lock:
                return (self._generation == generation and self._watch is not None
                        and self._watch[0] == ticket and self._ime_page == command.page)

        if self._candidates and self.ime_status(ticket)[1] == command.page:
            if command.page.provider in ("sogou", "baidu"):
                performed = self._native_candidate(command, valid, ticket, generation)
            else:
                performed = self._candidates.perform(command, valid)
            with self._lock:
                if generation == self._generation:
                    self._ime_page = None
                    if performed and self._commands.empty():
                        self._output_at = time.monotonic()

    def _native_candidate(self, command, valid, ticket, generation):
        # These IMEs expose no UIA Invoke buttons. Their native access keys
        # are valid only for the same visible popup, page and focused field.
        if not command.page.allows(command.action) or not valid():
            return False
        if self._candidates.read() != command.page or not valid():
            return False
        vk = {"PREV": 0x21, "NEXT": 0x22}.get(command.action)
        extended = vk is not None
        if not extended:
            vk = ord("1") + int(command.action[4:])
        with self._lock:
            if (generation != self._generation or self._shift_owner is not None or has_unsafe_modifiers()
                    or not self._watch or self._watch[0] != ticket or self._ime_page != command.page
                    or _user32.GetForegroundWindow() != ticket[1]):
                return False
            return self._send_key_sequence(((vk, False, extended), (vk, True, extended)))

    @staticmethod
    def _property(element, property_id: int):
        return element.GetCurrentPropertyValue(property_id)

    def _inspect_focus(self, automation, walker, *, sample=False) -> Optional[_FocusedEdit]:
        try:
            element = automation.GetFocusedElement()
        except Exception:
            # Repeated failures of the client itself need a new COM session.
            # A stale element further below is normal and only loses focus.
            self._focus_errors += 1
            if self._focus_errors >= 3:
                raise
            return None
        self._focus_errors = 0
        try:
            if element is None:
                return None
            control_type = int(self._property(element, _UIA_CONTROL_TYPE_PROPERTY_ID))
            if control_type not in (_UIA_EDIT_CONTROL_TYPE_ID, _UIA_DOCUMENT_CONTROL_TYPE_ID,
                                    _UIA_GROUP_CONTROL_TYPE_ID, _UIA_COMBOBOX_CONTROL_TYPE_ID):
                return None
            if not bool(self._property(element, _UIA_IS_ENABLED_PROPERTY_ID)):
                return None
            if not bool(self._property(element, _UIA_HAS_KEYBOARD_FOCUS_PROPERTY_ID)):
                return None
            if bool(self._property(element, _UIA_IS_PASSWORD_PROPERTY_ID)):
                return None
            if not self._is_writable(element, control_type):
                return None

            pid = int(self._property(element, _UIA_PROCESS_ID_PROPERTY_ID))
            root_hwnd = self._root_hwnd(element, walker)
            if not root_hwnd or root_hwnd != _user32.GetForegroundWindow():
                return None
            window_class = ctypes.create_unicode_buffer(120)
            _user32.GetClassNameW(root_hwnd, window_class, len(window_class))
            if window_class.value in _CONSOLE_CLASSES:
                return None
            # Chrome's new-tab search is an editable combo box, unlike the
            # omnibox. Never treat an arbitrary selector as a text target.
            if control_type == _UIA_COMBOBOX_CONTROL_TYPE_ID and (
                    not window_class.value.startswith("Chrome_WidgetWin")
                    or self._property(element, _UIA_FRAMEWORK_ID_PROPERTY_ID) != "Chrome"):
                return None

            runtime_id = tuple(int(part) for part in element.GetRuntimeId())
            if not runtime_id:
                return None
            try:
                rect = element.CurrentBoundingRectangle
                bounds = (rect.left, rect.top, rect.right, rect.bottom)
            except Exception:
                bounds = None
            edit = _FocusedEdit((pid, root_hwnd, runtime_id), bounds)
            if sample:
                with self._lock:
                    watch = self._watch
                if watch and watch[0] == edit.ticket:
                    started = time.monotonic()
                    previous = (self._preview if self._preview_watch is watch
                                and started - self._caret_at <= _PREVIEW_MISSING_GRACE else None)
                    # An Electron page can expose a focusable Document containing
                    # the entire conversation, toolbar, and composer together.
                    blocked_document = (control_type == _UIA_DOCUMENT_CONTROL_TYPE_ID
                                        and window_class.value.startswith("Chrome_WidgetWin"))
                    preview = None
                    if not blocked_document:
                        preview = read_preview(element, self._text_pattern_interface,
                                               self._value_pattern_interface, control_type,
                                               self._raw_walker, self._caret_interface, previous)
                    badge = input_badge(root_hwnd) if self._ime else "IME"
                    pinyin = bool(self._candidates and chinese_layout(root_hwnd))
                    page = self._candidates.read() if pinyin else None
                    if page:
                        badge = "中"
                    chinese = pinyin and badge != "英"
                    if (root_hwnd != _user32.GetForegroundWindow()
                            or not self._property(element, _UIA_HAS_KEYBOARD_FOCUS_PROPERTY_ID)
                            or self._property(element, _UIA_IS_PASSWORD_PROPERTY_ID)):
                        return None
                    with self._lock:
                        if self._watch is watch and not self._stop.is_set():
                            self._preview_at = started
                            if blocked_document:
                                self._preview = None
                                self._preview_success_at = 0.0
                                self._preview_missing = False
                            elif preview is None:
                                self._preview_missing = True
                            else:
                                self._preview = preview
                                self._preview_watch = watch
                                if preview.caret is not None:
                                    self._caret_at = started
                                self._preview_success_at = started
                                self._preview_missing = False
                            self._chinese, self._ime_page, self._badge = chinese, page, badge
            return edit
        except Exception:
            # UIA elements routinely become stale/disconnected between calls.
            return None

    def _is_writable(self, element, control_type) -> bool:
        value = element.GetCurrentPattern(_UIA_VALUE_PATTERN_ID)
        if value:
            return not bool(value.QueryInterface(self._value_pattern_interface).CurrentIsReadOnly)
        # QQ's Chromium editor is a Group with a writable ValuePattern.
        # A container with only a document range may include unrelated content.
        if control_type in (_UIA_GROUP_CONTROL_TYPE_ID, _UIA_COMBOBOX_CONTROL_TYPE_ID):
            return False
        text = element.GetCurrentPattern(_UIA_TEXT_PATTERN_ID)
        if not text:
            return False
        document = text.QueryInterface(self._text_pattern_interface).DocumentRange
        return document.GetAttributeValue(_UIA_IS_READ_ONLY_ATTRIBUTE_ID) is False

    def _root_hwnd(self, element, walker) -> int:
        node = element
        for _ in range(24):
            if not node:
                break
            candidate = int(self._property(node, _UIA_NATIVE_WINDOW_HANDLE_PROPERTY_ID))
            if candidate:
                return _user32.GetAncestor(candidate, _GA_ROOT) or candidate
            node = walker.GetParentElement(node)
        return 0

    def _send_token(self, token: str, hwnd: int) -> bool | None:
        held = self._shift_owner is not None
        if has_unsafe_modifiers(include_shift=not held):
            return None
        if token in _EDIT_TOKENS or (self._ime and len(token) == 1):
            sequence = ime_key_sequence(token, hwnd)
            if sequence is not None:
                if held and sequence[0][0] == 0x10:
                    # The latched key already surrounds the whole sequence.
                    sequence = sequence[1:-1]
                elif held and len(token) == 1 and token != " ":
                    # Caps + Shift can request a literal lowercase letter.
                    sequence = None
                if sequence:
                    return self._send_key_sequence(sequence)
            if token in _EDIT_TOKENS:
                return False

        # KEYEVENTF_UNICODE consumes UTF-16 code units, including surrogate
        # pairs for non-BMP characters.
        units = token.encode("utf-16-le", errors="strict")
        inputs = []
        for offset in range(0, len(units), 2):
            scan = int.from_bytes(units[offset : offset + 2], "little")
            inputs.append(_INPUT(type=_INPUT_KEYBOARD, ki=_KEYBDINPUT(0, scan, _KEYEVENTF_UNICODE, 0, 0)))
            inputs.append(_INPUT(type=_INPUT_KEYBOARD, ki=_KEYBDINPUT(0, scan, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP, 0, 0)))
        array = (_INPUT * len(inputs))(*inputs)
        sent = _user32.SendInput(len(array), array, ctypes.sizeof(_INPUT))
        return sent == len(array)

    def _send_pinyin(self, text: str, hwnd: int) -> bool | None:
        held = self._shift_owner is not None
        if has_unsafe_modifiers(include_shift=not held):
            return None
        events = []
        for character in text:
            sequence = ime_key_sequence(character, hwnd)
            if sequence is None:
                return False
            if held:
                if sequence[0][0] == 0x10:
                    sequence = sequence[1:-1]
                else:
                    sequence = ((0xA0, True, False), *sequence, (0xA0, False, False))
            events.extend(sequence)
        return self._send_key_sequence(events)

    @staticmethod
    def _send_key_sequence(events) -> bool:
        inputs = (_INPUT * len(events))(*(
            _INPUT(type=_INPUT_KEYBOARD, ki=_KEYBDINPUT(
                vk, 0, (_KEYEVENTF_KEYUP if up else 0) |
                (_KEYEVENTF_EXTENDEDKEY if extended else 0), 0, 0
            )) for vk, up, extended in events
        ))
        sent = _user32.SendInput(len(inputs), inputs, ctypes.sizeof(_INPUT))
        if 0 < sent < len(inputs):
            # A partially accepted chord must not leave Shift or an arrow held.
            held = {}
            for vk, up, extended in events[:sent]:
                if up:
                    held.pop(vk, None)
                else:
                    held[vk] = extended
            if held:
                DesktopInput._send_key_sequence([(vk, True, held[vk]) for vk in reversed(held)])
        return sent == len(inputs)

    def __enter__(self) -> "DesktopInput":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


_EDIT_TOKENS = {
    "BACKSPACE", "ENTER", "LEFT", "RIGHT", "UP", "DOWN", "SHIFT+LEFT",
    "SHIFT+RIGHT", "SHIFT+UP", "SHIFT+DOWN", "SHIFT+ENTER",
}

