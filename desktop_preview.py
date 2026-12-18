"""Small, read-only UIA snapshots of an already verified editor."""

import ctypes
from ctypes import wintypes
from typing import NamedTuple


class Preview(NamedTuple):
    text: str
    caret: int | None
    selection: tuple[int, int] | None


_START, _END, _CHARACTER = 0, 1, 0
_CONTEXT = 64
_SELECTION_ACTIVE_END = 40037
_TEXT_PATTERN, _TEXT_PATTERN2, _VALUE_PATTERN = 10014, 10024, 10002
_COMBO, _EDIT, _GROUP, _DOCUMENT = 50003, 50004, 50026, 50030
if hasattr(ctypes, "WinDLL"):
    _api = ctypes.WinDLL("user32", use_last_error=True)
    _api.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    _api.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    _api.SendMessageTimeoutW.argtypes = (
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT,
        wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))
    _api.SendMessageTimeoutW.restype = ctypes.c_ssize_t


def _clean(text):
    # RichEdit returns a null BSTR for collapsed ranges. At the boundary
    # of a non-empty range a provider can also split a UTF-16 pair.
    return (text or "").replace("\r\n", "\n").replace("\r", "\n").encode(
        "utf-8", "replace").decode("utf-8")


def _native_selection(element, value):
    # The Win32 Edit provider can expose ValuePattern alone. EM_GETSEL
    # returns two UTF-16 offsets packed in the result, without any pointers.
    hwnd = element.CurrentNativeWindowHandle
    name = ctypes.create_unicode_buffer(32)
    pid = wintypes.DWORD()
    if (not hwnd or not _api.GetClassNameW(hwnd, name, len(name)) or name.value != "Edit"
            or not _api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            or pid.value != element.CurrentProcessId):
        return None
    pair = ctypes.c_size_t()
    if (not _api.SendMessageTimeoutW(hwnd, 0x00B0, 0, 0, 2, 25, ctypes.byref(pair))
            or pair.value & 0xffffffff == 0xffffffff):
        return None
    start, end = pair.value & 65535, (pair.value >> 16) & 65535
    encoded = value[:end + 2 * _CONTEXT].encode("utf-16-le")
    if start > end or end * 2 > len(encoded):
        return None
    before = _clean(encoded[:end * 2].decode("utf-16-le", "replace"))[-_CONTEXT:]
    after = _clean(encoded[end * 2:].decode("utf-16-le", "replace"))[:_CONTEXT]
    length = len(_clean(encoded[start * 2:end * 2].decode("utf-16-le", "replace")))
    caret = len(before)
    return Preview(before + after, caret, (max(0, caret - length), caret))


def _native_text_control(element):
    """Recognize standard controls whose provider ranges stay within the HWND."""
    hwnd = getattr(element, "CurrentNativeWindowHandle", None)
    if not isinstance(hwnd, int) or not hasattr(ctypes, "WinDLL"):
        return False
    name = ctypes.create_unicode_buffer(32)
    pid = wintypes.DWORD()
    if (not hwnd or not _api.GetClassNameW(hwnd, name, len(name))
            or name.value.casefold() not in {"edit", "richedit", "richedit20w", "richedit50w"}
            or not _api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            or pid.value != element.CurrentProcessId):
        return False
    return True


def _around(selection, document):
    if (selection.CompareEndpoints(_START, document, _START) < 0
            or selection.CompareEndpoints(_END, document, _END) > 0):
        return None
    selected = _clean(selection.GetText(2 * _CONTEXT))
    backwards = False
    if selected:
        try:
            backwards = selection.GetAttributeValue(_SELECTION_ACTIVE_END) == 1
        except Exception:
            pass
    anchor = _START if backwards else _END
    left = selection.Clone()
    left.MoveEndpointByRange(1 - anchor, selection, anchor)
    right = left.Clone()
    left.MoveEndpointByUnit(_START, _CHARACTER, -_CONTEXT)
    right.MoveEndpointByUnit(_END, _CHARACTER, _CONTEXT)
    if left.CompareEndpoints(_START, document, _START) < 0:
        left.MoveEndpointByRange(_START, document, _START)
    if right.CompareEndpoints(_END, document, _END) > 0:
        right.MoveEndpointByRange(_END, document, _END)
    before = _clean(left.GetText(2 * _CONTEXT))[-_CONTEXT:]
    after = _clean(right.GetText(2 * _CONTEXT))[:_CONTEXT]
    caret = len(before)
    if backwards:
        span = caret, caret + min(len(selected), len(after))
    else:
        span = max(0, caret - len(selected)), caret
    return Preview(before + after, caret, span)


def _belongs_to_field(element, selection, walker):
    """A rich editor's innermost enclosing element can be a text run."""
    try:
        expected = tuple(element.GetRuntimeId())
        node = selection.GetEnclosingElement()
        for _ in range(7):
            if not expected or not node:
                return False
            if tuple(node.GetRuntimeId()) == expected:
                return True
            if (walker is None or node.CurrentProcessId != element.CurrentProcessId
                    or node.CurrentIsPassword or node.CurrentControlType in (_EDIT, _DOCUMENT)):
                return False
            node = walker.GetParentElement(node)
    except Exception:
        return False
    return False


def _value_preview(element, text, selection, document, walker):
    """Accept UIA offsets only when their complete context maps into Value."""
    if not _belongs_to_field(element, selection, walker):
        return None
    preview = _around(selection, document)
    if preview is None or not preview.text:
        return None
    before = preview.text[:preview.caret]
    after = preview.text[preview.caret:]
    # Check the two partial ends and use fast string search in the interior.
    window = min(_CONTEXT, len(text) + 1)
    matches = set()
    for index in (*range(window), *range(len(text) + 1 - window, len(text) + 1)):
        expected_before = text[max(0, index - _CONTEXT):index]
        expected_after = text[index:index + _CONTEXT]
        if before.endswith(expected_before) and after.startswith(expected_after):
            matches.add(index)
    if len(before) == len(after) == _CONTEXT:
        index = text.find(preview.text)
        if index >= 0:
            if text.find(preview.text, index + 1) >= 0:
                return None
            matches.add(index + _CONTEXT)
    if len(matches) > 1 and len(text) <= 2 * _CONTEXT:
        # A held key can fill the entire context with one character. Use
        # the nearer document edge only if the whole range is this field.
        if _clean(document.GetText(2 * _CONTEXT + 1)) == text:
            offset = len(before) if len(before) < _CONTEXT else len(text) - len(after)
            matches.intersection_update((offset,))
    if len(matches) != 1:
        return None
    caret = matches.pop()
    span = (max(0, caret + preview.selection[0] - preview.caret),
            min(len(text), caret + preview.selection[1] - preview.caret))
    # Rebuild the visible text from Value so the provider cannot supply page text.
    left = max(0, caret - _CONTEXT)
    right = min(len(text), caret + _CONTEXT)
    return Preview(text[left:right], caret - left,
                   (max(0, span[0] - left), min(right - left, span[1] - left)))


def _editor_ranges(element, text, caret_interface):
    """Keep real selections intact. An active insertion point can be newer than GetSelection."""
    selection = None
    try:
        ranges = text.GetSelection()
        if ranges and ranges.Length > 1:
            return
        if ranges and ranges.Length == 1:
            selection = ranges.GetElement(0)
            if selection.CompareEndpoints(_START, selection, _END) != 0:
                yield selection
                return
    except Exception:
        pass
    if caret_interface is not None:
        try:
            pattern = element.GetCurrentPattern(_TEXT_PATTERN2)
            if pattern:
                active, caret = pattern.QueryInterface(caret_interface).GetCaretRange()
                if active and caret and caret.CompareEndpoints(_START, caret, _END) == 0:
                    yield caret
        except Exception:
            pass
    if selection is not None:
        yield selection


def read_preview(element, text_interface, value_interface, control_type,
                 walker=None, caret_interface=None, previous=None):
    """Prefer the actual field value. Never use a Group's surrounding text."""
    raw = None
    if control_type in (_EDIT, _GROUP, _COMBO):
        try:
            value = element.GetCurrentPattern(_VALUE_PATTERN)
            if value:
                field = value.QueryInterface(value_interface)
                if field.CurrentIsReadOnly:
                    return None
                raw = field.CurrentValue
                if raw is None or "\ufffc" in raw:
                    return None
                if raw == "" and control_type in (_GROUP, _COMBO):
                    return Preview("", None, None)
                if control_type == _EDIT and hasattr(ctypes, "WinDLL"):
                    try:
                        native = _native_selection(element, raw)
                        if native is not None:
                            return native
                    except Exception:
                        pass
                raw = _clean(raw)
                if raw == "":
                    return Preview("", None, None)
        except Exception:
            return None
    if raw is None and control_type in (_GROUP, _COMBO):
        return None
    try:
        pattern = element.GetCurrentPattern(_TEXT_PATTERN)
        if not pattern:
            raise LookupError("TextPattern unavailable")
        text = pattern.QueryInterface(text_interface)
        document = text.DocumentRange
        if raw is None and control_type == _EDIT and not _native_text_control(element):
            # An unscoped browser provider may expose a page here instead of the edit.
            fragment = document.GetText(2 * _CONTEXT + 1) or ""
            if len(fragment) > 2 * _CONTEXT or "\ufffc" in fragment:
                raise LookupError("TextPattern range is not scoped to the edit")
        for selection in _editor_ranges(element, text, caret_interface):
            try:
                preview = (_value_preview(element, raw, selection, document, walker)
                           if raw is not None else _around(selection, document))
            except Exception:
                continue
            if preview and "\ufffc" not in preview.text:
                return preview
    except Exception:
        pass
    if raw is not None:
        if previous is not None and len(raw) > _CONTEXT and len(previous.text) >= _CONTEXT:
            # Losing just the selection for one poll should not jump to the
            # end of a long field. Reuse only a unique, still-present window.
            index = raw.find(previous.text)
            if index >= 0 and raw.find(previous.text, index + 1) < 0:
                return Preview(previous.text, None, None)
        return Preview(raw[-_CONTEXT:], None, None)
    return None
