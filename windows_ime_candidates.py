"""Read Sogou and Baidu candidates only from the active editor's GUI thread."""

import ctypes
from ctypes import wintypes as w
from dataclasses import dataclass, field
import os
import struct

from PIL import Image, ImageOps

from windows_input_method import _target

_SOGOU = "SoPY_Comp"
_BAIDU = "BAIDU_CLASS_IME_87C946A9-47CC-4068-A02B-9381C1F11B24"


@dataclass(frozen=True)
class CandidateGlyph:
    size: tuple[int, int]
    pixels: bytes = field(repr=False)
    # Horizontal pixel offset within a reading. Candidate words have no caret.
    caret: int | None = None


if hasattr(ctypes, "WinDLL"):
    _user = ctypes.WinDLL("user32", use_last_error=True)
    _imm = ctypes.WinDLL("imm32", use_last_error=True)
    _gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    _user.GetForegroundWindow.restype = w.HWND
    _user.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
    _user.GetWindowThreadProcessId.restype = w.DWORD
    _user.FindWindowExW.argtypes = (w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR)
    _user.FindWindowExW.restype = w.HWND
    _user.IsWindowVisible.argtypes = (w.HWND,)
    _user.IsHungAppWindow.argtypes = (w.HWND,)
    _user.GetWindowRect.argtypes = (w.HWND, ctypes.POINTER(w.RECT))
    _user.PrintWindow.argtypes = (w.HWND, w.HDC, w.UINT)
    _imm.ImmGetContext.argtypes = (w.HWND,)
    _imm.ImmGetContext.restype = w.HANDLE
    _imm.ImmReleaseContext.argtypes = (w.HWND, w.HANDLE)
    _imm.ImmGetCandidateListW.argtypes = (w.HANDLE, w.DWORD, w.LPVOID, w.DWORD)
    _imm.ImmGetCandidateListW.restype = w.DWORD
    _gdi.CreateCompatibleDC.argtypes = (w.HDC,)
    _gdi.CreateCompatibleDC.restype = w.HDC
    _gdi.CreateDIBSection.argtypes = (w.HDC, w.LPVOID, w.UINT, ctypes.POINTER(w.LPVOID),
                                      w.HANDLE, w.DWORD)
    _gdi.CreateDIBSection.restype = w.HANDLE
    _gdi.SelectObject.argtypes = (w.HDC, w.HANDLE)
    _gdi.SelectObject.restype = w.HANDLE
    _gdi.DeleteObject.argtypes = (w.HANDLE,)
    _gdi.DeleteDC.argtypes = (w.HDC,)


def _host(root, edit):
    pid = w.DWORD()
    tid = _user.GetWindowThreadProcessId(edit, ctypes.byref(pid))
    if not tid or root != _user.GetForegroundWindow():
        return None
    # The Baidu status bar has the same class as the candidate window.
    for vendor, name, title in (("sogou", _SOGOU, None), ("baidu", _BAIDU, "inputBar")):
        hwnd = None
        for _ in range(16):
            hwnd = _user.FindWindowExW(None, hwnd, name, title)
            if not hwnd:
                break
            if _user.IsWindowVisible(hwnd) and _user.GetWindowThreadProcessId(hwnd, None) == tid:
                return vendor, hwnd, pid.value
    return None


def _parse_list(data):
    if len(data) < 28:
        return ()
    size, _, count, _, start, page_size = struct.unpack_from("<6I", data)
    if not (24 + 4 * count <= size <= len(data) and start < count and page_size):
        return ()
    words = []
    for i in range(start, min(start + page_size, count, start + 9)):
        offset = struct.unpack_from("<I", data, 24 + 4*i)[0]
        if offset % 2 or offset < 24 + 4 * count or offset >= size:
            return ()
        limit = min(size, offset + 258)
        if i + 1 < count:
            limit = min(limit, struct.unpack_from("<I", data, 24 + 4*(i+1))[0])
        end = next((pos for pos in range(offset, limit-1, 2) if data[pos:pos+2] == b"\0\0"), None)
        if end is None:
            return ()
        try:
            word = data[offset:end].decode("utf-16-le").rstrip()
        except UnicodeDecodeError:
            return ()
        if not word or "\n" in word or "\r" in word:
            return ()
        words.append(word)
    return tuple(words)


def _imm_words(edit):
    context = _imm.ImmGetContext(edit)
    if not context:
        return ()
    try:
        size = _imm.ImmGetCandidateListW(context, 0, None, 0)
        if not 28 <= size <= 65536:
            return ()
        buf = ctypes.create_string_buffer(size)
        if _imm.ImmGetCandidateListW(context, 0, buf, size) == size:
            return _parse_list(buf.raw)
        return ()
    finally:
        _imm.ImmReleaseContext(edit, context)


def _window_image(hwnd):
    """Request just the known IME popup. Never sample the desktop behind it."""
    rect = w.RECT()
    if _user.IsHungAppWindow(hwnd) or not _user.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if not (80 <= width <= 2400 and 42 <= height <= 360):
        return None
    dc = _gdi.CreateCompatibleDC(None)
    if not dc:
        return None
    bitmap = old = None
    try:
        header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, width*height*4, 0, 0, 0, 0)
        pixels = w.LPVOID()
        bitmap = _gdi.CreateDIBSection(dc, header, 0, ctypes.byref(pixels), None, 0)
        if not bitmap or not pixels:
            return None
        old = _gdi.SelectObject(dc, bitmap)
        if not old or not _user.PrintWindow(hwnd, dc, 2):
            return None
        return Image.frombytes("RGB", (width, height), ctypes.string_at(pixels, width*height*4),
                               "raw", "BGRX")
    finally:
        if old:
            _gdi.SelectObject(dc, old)
        if bitmap:
            _gdi.DeleteObject(bitmap)
        _gdi.DeleteDC(dc)


def _glyphs(image, vendor):
    """Split a horizontal light-skin candidate row at its smaller number labels."""
    if image is None:
        return ()
    width, height = image.size
    baidu = vendor == "baidu"
    scale = height / (113 if baidu else 79)
    left, top, margin, bottom = (12, 57, 53, 85) if baidu else (15, 36, 83, 63)
    box = round(left*scale), round(top*scale), width-round(margin*scale), round(bottom*scale)
    if box[2] <= box[0]:
        return ()
    ink = ImageOps.invert(image.crop(box).convert("L")).point(lambda n: 0 if n < 37 else n)
    cols, _ = ink.getprojection()
    labels = []
    x = last = 0
    while x < len(cols):
        if not cols[x]:
            x += 1
            continue
        start = x
        while x < len(cols) and cols[x]:
            x += 1
        if not last or start - last >= 10 * scale:
            _, y0, _, y1 = ink.crop((start, 0, x, ink.height)).getbbox()
            if x-start <= 9*scale and 7*scale <= y1-y0 <= 13*scale:
                labels.append((start, x))
            elif not last or start - last >= 13 * scale:
                # Missing a number would shift every subsequent selection.
                return ()
        last = x
    if not 1 <= len(labels) <= 9 or labels[0][0] > 18*scale:
        return ()
    words = []
    for i, (_, x) in enumerate(labels):
        end = labels[i+1][0] if i+1 < len(labels) else ink.width
        glyph = ink.crop((x, 0, end, ink.height))
        bounds = glyph.getbbox()
        if not bounds or bounds[0] > 16*scale:
            return ()
        glyph = glyph.crop(bounds)
        words.append(CandidateGlyph(glyph.size, glyph.tobytes()))
    return tuple(words)


def _popup_spelling(image, vendor):
    """The default light popups draw the reading and its caret above the choices."""
    if image is None:
        return None
    baidu = vendor == "baidu"
    scale = image.height / (113 if baidu else 79)
    # Exclude the shadow, toolbar and any intermediate conversion row.
    left, top, margin, bottom = (12, 7, 48, 28) if baidu else (14, 10, 83, 35)
    box = round(left*scale), round(top*scale), image.width-round(margin*scale), round(bottom*scale)
    if box[2] <= box[0]:
        return None
    row = ImageOps.invert(image.crop(box).convert("L")).point(lambda n: 0 if n < 37 else n)
    bounds = row.getbbox()
    if not bounds:
        return None
    left, top, right, bottom = bounds
    if left > 18*scale or bottom-top < 5*scale or top == 0 or bottom == row.height:
        return None
    # A tall, narrow stroke crosses both margins of the letter line. Remove
    # only that stroke so the panel can draw one caret in the theme colour.
    caret = None
    y0, y1 = round(4*scale), round((15 if baidu else 19)*scale)
    if top <= y0 and bottom > y1:
        a = row.crop((left, y0, right, y0+1)).tobytes()
        b = row.crop((left, y1, right, y1+1)).tobytes()
        columns = [x for x, (u, v) in enumerate(zip(a, b)) if u and v]
        if columns and columns[-1] - columns[0] + 1 <= round(3*scale):
            x0, x1 = left + columns[0], left + columns[-1] + 1
            if row.crop((x0, y0, x1, y1+1)).getextrema()[0]:
                row.paste(0, (x0, 0, x1, row.height))
                bounds = row.getbbox()
                if not bounds:
                    return None
                left, _, right, _ = bounds
                caret = min(right-left, max(0, (x0+x1)//2 - left))
    # Keep the line height stable as letters with ascenders/descenders appear.
    glyph = row.crop((left, 0, right, row.height))
    return CandidateGlyph(glyph.size, glyph.tobytes(), caret)


def _baidu_spelling(image):
    return _popup_spelling(image, "baidu")


def native_candidates():
    if not hasattr(ctypes, "WinDLL"):
        return None
    root = _user.GetForegroundWindow()
    edit, _ = _target(root)
    host = _host(root, edit) if edit else None
    if not host:
        return None
    vendor, hwnd, pid = host
    words = _imm_words(edit) if vendor == "sogou" and pid == os.getpid() else ()
    # Sogou can publish an IMM word list without an IMM composition string.
    image = _window_image(hwnd)
    if not words:
        words = _glyphs(image, vendor)
    spelling = _popup_spelling(image, vendor)
    if _host(root, edit) != host or _target(root)[0] != edit:
        return None
    return vendor, hwnd, words, spelling
