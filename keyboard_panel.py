"""Pillow layers shared by the SteamVR keyboard and the offline preview."""

from functools import lru_cache
from math import ceil, sqrt
import re
import unicodedata

from PIL import Image, ImageDraw, ImageFont

from panel_fonts import CHINESE, FONT_PATH, label_font
from keyboard_layout import (BIND_PAGE_ROWS, BIND_PAGE_TABS, BIND_PAGES, DEFAULT, EXTRA_KEYS,
                             FIELD_RECT, HEADER, Key, MAX_OPTIONS, MENU_SIZE, MENU_X,
                             PANEL_TOP, SETTING_ROWS, SIDE_INSET, SIDE_SIZE, SIDE_X, SIZE, STRIP_END,
                             TOOL_HEIGHT, close_key, filter_ticks, ime_strip, option_keys, sensitivity_track)
from keyboard_menu import setting_choices
from keyboard_model import DIRECTIONS, character
from paired_keys import PAIRS
from motion_profile import MIN_SPAN, MAX_SPAN
from vrchat_input import CHATBOX_LIMIT
from windows_ime_candidates import CandidateGlyph


def key_at(x, y):
    return DEFAULT.layouts["qwerty"].key_at(x, y)


def center(token):
    return DEFAULT.layouts["qwerty"].center(token)


def _label(theme, name):
    return theme.labels[name][0 if CHINESE else 1]


@lru_cache(maxsize=32)
def _font(size, latin=False):
    path = FONT_PATH.with_name("seguisb.ttf" if latin else "msyh.ttc")
    return ImageFont.truetype(str(path), size) if path.is_file() else label_font(size)


_EMOJI = re.compile(r"([\U0001f000-\U0001faff\u2600-\u27bf\ufe0f\u200d]+)")


@lru_cache(maxsize=8)
def _emoji_font(size):
    path = FONT_PATH.with_name("seguiemj.ttf")
    return ImageFont.truetype(str(path), size) if path.is_file() else _font(size)


def _preview_text(text):
    """Replace control glyphs without changing caret offsets."""
    return "".join("\n" if char in "\n\u2028\u2029\u21b5" else
                   "\u200b" if char == "\r" else
                   " " if unicodedata.category(char) == "Cc" else char for char in text)


def _empty_placeholder(text):
    return not any(char not in "\ufffc\u2028\u2029" and unicodedata.category(char) not in
                   ("Cc", "Cf", "Cs") for char in text)


def _fit(draw, text, size, width):
    font = _font(size, text.isascii())
    while size > 13 and draw.textlength(text, font=font) > width:
        size -= 1
        font = _font(size, text.isascii())
    return font


def _caption(draw, text, x, y, size, width, color, *, anchor="mm"):
    font = _fit(draw, text, size, width)
    if draw.textlength(text, font=font) > width:
        while text and draw.textlength(text + "…", font=font) > width:
            text = text[:-1]
        text += "…"
    draw.text((x, y - 1), text, font=font, fill=color, anchor=anchor)


def _shell(d, rect, c, radius=26):
    d.rounded_rectangle(rect, radius, fill=c["background"], outline=c["line"])


def _chevron(d, x, y, color, direction):
    if direction == "down":
        points = [(x-9, y-4), (x, y+5), (x+9, y-4)]
    else:
        sign = -1 if direction == "left" else 1
        points = [(x-4*sign, y-8), (x+4*sign, y), (x-4*sign, y+8)]
    d.line(points, color, 3, joint="curve")


def _edit_field(d, mode, draft, pending, c, size, hint_position, composing=False, vrchat_mode="send",
                reading=None, spelling=None, spelling_caret=None):
    left, top, right, bottom = FIELD_RECT
    _shell(d, (left, 0, right, bottom-top), c, 36)
    y = (bottom-top)//2
    for dx in (28, 37):
        for dy in (-9, 0, 9):
            x = left + dx
            d.ellipse((x-2, y+dy-2, x+2, y+dy+2), fill=c["muted"])
    echo = isinstance(draft, str)
    if echo:
        text, caret, selection = draft, len(draft), (len(draft), len(draft))
    else:
        text, caret, selection = draft
    if echo or caret is None:
        caret, selection = hint_position or (len(text), (len(text), len(text)))
    caret = max(0, min(len(text), caret))
    selection = tuple(max(0, min(len(text), point)) for point in selection)
    title = {"desktop": ("桌面同步", "Desktop sync"), "manual": ("桌面待连接 · 本地暂存", "Desktop pending · local draft"),
             "practice": ("练习 · 仅本地", "Local practice"),
             "vrchat": ("VRChat 直发", "VRChat send") if vrchat_mode == "send"
                       else ("VRChat 草稿", "VRChat draft")}[mode]
    if mode == "desktop" and echo:
        title = ("仅按键回显", "Keys only")
    title = title[0 if CHINESE else 1]
    if mode == "vrchat":
        title += f"  ·  {len(text.encode('utf-16-le')) // 2}/{CHATBOX_LIMIT}"
    badge_width = int(d.textlength(title, font=_font(18, title.isascii()))) + 32
    end = right - badge_width - 17
    d.rounded_rectangle((end, y-19, right-17, y+19), 19, c["key"])
    _caption(d, title, end+badge_width//2, y, 18, badge_width-12,
             c["accent"] if (mode == "desktop" and not echo) or (
                 mode == "vrchat" and vrchat_mode == "send") else c["muted"])
    x = left + 64
    width = end - x - 24
    mask = None
    caret_inset = 0
    if isinstance(spelling, CandidateGlyph):
        mask = Image.frombytes("L", spelling.size, spelling.pixels)
        scale = size * 1.28 / mask.height
        mask = mask.resize((max(1, round(mask.width*scale)), round(mask.height*scale)),
                           Image.Resampling.LANCZOS)
        cursor = mask.width if spelling.caret is None else round(spelling.caret * scale)
        available = width - 10
        if mask.width > available:
            offset = min(mask.width - available, max(0, cursor - available * 2//3))
            mask = mask.crop((offset, 0, offset + available, mask.height))
            cursor -= offset
        caret_inset = mask.width - cursor
        # A single layout slot for the popup bitmap. _preview_text removes
        # control characters from real input before this slot is inserted.
        pending = "\0"
    elif reading:
        pending = reading.text
    elif spelling:
        pending = spelling
    placeholder_only = _empty_placeholder(text) and not pending
    if placeholder_only:
        hint = ("开始输入…" if CHINESE else "Start typing…")
        if mode == "manual":
            hint = "等待确认桌面输入框 · 暂存内容不会自动发送" if CHINESE else "Waiting for a desktop editor · Draft stays local"
        elif mode == "practice":
            hint = "仅练习，点「设置」可切到桌面" if CHINESE else "Practice only. Use Settings to switch to desktop."
        elif composing and mode in ("desktop", "vrchat"):
            hint = "输入法组词中，回车输入原字母" if CHINESE else "Composing · Enter keeps the letters"
        elif mode == "vrchat":
            if vrchat_mode == "send":
                hint = "回车直接发送，Shift + 回车换行" if CHINESE else "Enter to send · Shift + Enter for a new line"
            else:
                hint = "回车填入草稿，在游戏里确认发送" if CHINESE else "Enter to fill the chatbox · Confirm in VRChat"
        elif mode == "desktop":
            if echo:
                hint = "按键回显，内容以桌面为准" if CHINESE else "Check the desktop for actual text"
            else:
                hint = "输入到桌面，回车发送或换行" if CHINESE else "Enter sends or starts a new line"
        d.text((x+9, y-1), hint, font=_font(21), fill=c["muted"], anchor="lm")
        text, caret, selection = "", 0, (0, 0)
    # Clip around the caret so selection and preedit never spill into the badge.
    font = _font(size)
    text = _preview_text(text)
    start, stop = selection
    if pending:
        text = text[:start] + pending + text[stop:]
        pending_end = start + len(pending)
        caret = pending_end
        if mask is None:
            if reading:
                caret = start + reading.caret
            elif spelling and spelling_caret is not None:
                caret = start + min(len(pending), spelling_caret)
        stop = start
    def line(part, at=None, color=None):
        length = 0
        for i, run in enumerate(_EMOJI.split(part)):
            if run:
                face = _emoji_font(size) if i % 2 else font
                chunks = re.split("([\n\0])", run)
                for chunk in chunks:
                    if chunk == "\0" and mask is not None:
                        if at is not None:
                            d.bitmap((round(at+length), y-mask.height//2), mask, fill=color)
                        length += mask.width
                    elif chunk == "\n":
                        if at is not None:
                            px = at + length
                            d.line((px+1, y-2, px+size*.45, y-2, px+size*.45, y+5,
                                    px+size*.3, y+5), fill=color, width=2)
                            d.line((px+size*.3, y+5, px+size*.38, y+1), fill=color, width=2)
                            d.line((px+size*.3, y+5, px+size*.42, y+7), fill=color, width=2)
                        length += size * .6
                    elif chunk:
                        visible = "".join(char for char in chunk if char != "\ufffc"
                                          and (char == "\u200d" or unicodedata.category(char)
                                               not in ("Cc", "Cf", "Cs")))
                        if visible:
                            if at is not None:
                                d.text((at+length, y-1), visible, font=face, fill=color, anchor="lm")
                            length += d.textlength(visible, font=face)
        return length

    # Reserve room for the following text when editing in the middle of a line.
    reserve = min(width * 0.4, line(text[caret:caret+24]))
    if mask is not None:
        reserve = min(reserve, width - mask.width - 8)
    left, hi = max(0, caret-64), caret
    while left < hi:
        mid = (left+hi)//2
        if line(text[mid:caret]) > width-8-reserve:
            left = mid+1
        else:
            hi = mid
    right, hi = caret, min(len(text), caret+64)
    while right < hi:
        mid = (right+hi+1)//2
        if line(text[left:mid]) > width:
            hi = mid-1
        else:
            right = mid

    def pos(i):
        return x + line(text[left:max(left, min(i, right))])

    if start < stop and start < right and stop > left:
        d.rectangle((pos(start), y-19, pos(stop), y+19), fill=c["active"])
    if pending:
        start = max(left, start)
        pending_end = min(right, pending_end)
        line(text[left:start], x, c["text"])
        line(text[start:pending_end], pos(start), c["accent"])
        d.line((pos(start), y+18, pos(pending_end), y+18), c["accent"], 2)
        line(text[pending_end:right], pos(pending_end), c["text"])
    else:
        line(text[left:right], x, c["text"])
    cx = round(pos(caret)) - caret_inset
    color = c["accent"]
    d.line((cx, y-17, cx, y+17), color, 3)
    for cap_y in (y-17, y+17):
        d.line((cx-4, cap_y, cx+4, cap_y), color, 3)


def _toolbar(d, theme, prefs, side):
    c = theme.colors
    toolbar = theme.layouts[prefs.layout].toolbar
    _shell(d, (STRIP_END+14, HEADER, SIZE[0]-1, HEADER+TOOL_HEIGHT-1), c, 32)
    for token, key in toolbar.items():
        x, y = key.center
        y += HEADER
        l, t, r, b = key.rect
        if token == "MORE" and side in ("settings", *BIND_PAGES):
            d.rounded_rectangle((l, t+HEADER, r, b+HEADER), 26, c["active"])
        color = c["accent"] if token == "MORE" and side in ("settings", *BIND_PAGES) else c["muted"]
        icon = x - (31 if CHINESE or r-l < 130 else 42)
        if token == "MORE":
            for offset, knob in ((-7, -4), (0, 4), (7, -2)):
                d.line((icon-10, y+offset, icon+10, y+offset), fill=color, width=2)
                d.ellipse((icon-3+knob, y+offset-3, icon+3+knob, y+offset+3), fill=color)
        else:
            _chevron(d, icon, y, color, "down")
        _caption(d, _label(theme, token), x+16, y, 19, min(r-l-44, 2*(x+16-icon-15)), c["text"])


def _choices(d, theme, model, mode, scrubbing):
    c, prefs, comp = theme.colors, model.prefs, model.compose
    system = comp.system
    keys = ime_strip(len(comp.visible)) if system is not None else theme.layouts[prefs.layout].strip
    _shell(d, (0, HEADER, STRIP_END, HEADER+TOOL_HEIGHT-1), c, 32)
    if scrubbing:
        y = HEADER + TOOL_HEIGHT//2
        _chevron(d, 35, y, c["accent"], "left")
        _chevron(d, STRIP_END-35, y, c["accent"], "right")
        _caption(d, "光标微调    左右转腕或拨摇杆，松开结束" if CHINESE
                 else "Turn wrist or move stick sideways · Release to finish",
                 STRIP_END//2, y, 21, STRIP_END-96, c["accent"])
        return
    x, y = keys["CODE"].center
    y += HEADER
    if comp.pairs:
        _caption(d, ("‹" if comp.manual is not None else "Aa"), x, y, 18, 36, c["accent"])
    elif comp.pages > 1:
        _caption(d, f"{comp.page+1}/{comp.pages}", x, y, 18, 36, c["accent"])
    else:
        d.rounded_rectangle((x-2, y-14, x+2, y+14), radius=2, fill=c["accent"])
    if not comp.options and system is None:
        if mode == "vrchat" and model.chat_status in ("connecting", "reconnecting"):
            hint = ("正在连接 Windows 输入法…", "Connecting to the Windows editor…")
        elif mode == "vrchat" and model.chat_status in ("foreground_changed", "foreground_denied", "focus_lost"):
            hint = ("编辑框未获焦，可输入英文 · 点「输入法」重试", "Editor not focused · English only · Tap IME to retry")
        elif mode == "vrchat" and model.chat_status:
            hint = ("未连接编辑框，可输入英文 · 点「输入法」重试", "Editor unavailable · English only · Tap IME to retry")
        elif prefs.layout == "paired":
            hint = ("点双字母键，再选拼写 · 点 Aa 逐字纠错", "Tap pairs, then choose a spelling · Aa to correct")
        elif mode == "manual":
            hint = ("尚未连接桌面输入框 · 暂存不会自动发送", "Desktop editor not connected · Draft stays local")
        elif mode == "practice":
            hint = ("练习模式不可切换系统输入法", "IME switching is unavailable in practice")
        elif model.follow_windows:
            hint = (f"Windows 输入法 · {model.ime_badge}", f"Windows IME · {model.ime_badge}")
        else:
            hint = ("输入英文字母可补全单词", "Type letters for word completions")
        d.text((x+22, y-1), hint[0 if CHINESE else 1], font=_font(20), fill=c["muted"], anchor="lm")
    elif system is not None and not comp.options:
        hint = "输入法组词中 · 空格选首词，回车保留字母" if CHINESE else "Space selects the first word · Enter keeps the letters"
        d.text((x+22, y-1), hint, font=_font(20), fill=c["muted"], anchor="lm")
    for index, value in enumerate(comp.visible):
        key = keys[f"PICK{index}"]
        l, t, r, b = key.rect
        if index == 0:
            d.rounded_rectangle((l, t+HEADER, r, b+HEADER), 25, c["active"], c["accent"])
        if system is not None:
            access_key, word = system.items[index]
            _caption(d, access_key, key.center[0], y-12, 14, r-l-8, c["accent"])
            if isinstance(word, CandidateGlyph):
                mask = Image.frombytes("L", word.size, word.pixels)
                scale = min((r-l-9)/mask.width, 20/mask.height)
                mask = mask.resize((max(1, round(mask.width*scale)), max(1, round(mask.height*scale))),
                                   Image.Resampling.LANCZOS)
                d.bitmap((key.center[0]-mask.width//2, y+9-mask.height//2), mask, fill=c["text"])
            else:
                _caption(d, word, key.center[0], y+9, 21, r-l-8, c["text"])
            continue
        if comp.pairs and not model.follow_windows and model.caps ^ model.shift:
            value = value.upper()
        _caption(d, value, key.center[0], y, 24, r-l-8, c["text"] if index == 0 else c["muted"])
    has_prev = system.previous if system is not None else comp.pages > 1
    has_next = system.next if system is not None else comp.pages > 1
    if has_prev:
        _chevron(d, keys["PREV"].center[0], y, c["muted"], "left")
    if has_next:
        _chevron(d, keys["NEXT"].center[0], y, c["muted"], "right")
    if system is None and (comp.options or comp.prefix):
        x = keys["CLEAR"].center[0]
        d.ellipse((x-18, y-18, x+18, y+18), fill=c["key"])
        for m in (-7, 7):
            d.line((x-7, y-m, x+7, y+m), c["muted"], 2)


def top_bar(mode, draft, model, side=None, theme=DEFAULT, *, scrubbing=None):
    image = Image.new("RGBA", (SIZE[0], HEADER+TOOL_HEIGHT))
    d = ImageDraw.Draw(image)
    spelling = model.popup_spelling if mode in ("desktop", "vrchat") else None
    if mode == "desktop" and isinstance(draft, str) and model.echo_contains_spelling:
        # With no editor sample at all, only our own keystrokes are visible.
        spelling = None
    pending = model.compose.visible[0] if model.compose.pairs else ""
    if model.compose.manual is not None:
        pending = model.compose.manual + "_"
    if pending and not model.follow_windows and model.caps ^ model.shift:
        pending = pending.upper()
    _edit_field(d, mode, draft, pending, theme.colors, theme.style["title"],
                model.caret_hint() if mode == "desktop" else None,
                composing=model.compose.system is not None, vrchat_mode=model.prefs.vrchat_mode,
                reading=model.chat_reading if mode == "vrchat" and not pending else None, spelling=spelling,
                spelling_caret=model.spelling_caret)
    _choices(d, theme, model, mode, scrubbing)
    _toolbar(d, theme, model.prefs, side)
    return image


@lru_cache(maxsize=8)
def _key_icon(name):
    # Draw the small line icons once with subpixel edges, independent of theme tint.
    mask = Image.new("L", (192, 192))
    draw = ImageDraw.Draw(mask)

    def stroke(*points, width=3):
        draw.line([(96 + x*4, 96 + y*4) for x, y in points], 255, width*4, joint="curve")

    if name == "ENTER":
        stroke((15, -12), (15, 4), (-13, 4), width=4)
        stroke((-3, -6), (-13, 4), (-3, 14), width=4)
    elif name == "BACKSPACE":
        stroke((-18, 0), (-8, -12), (17, -12), (17, 12), (-8, 12), (-18, 0), (-15, -3))
        for m in (-5, 5):
            stroke((-1, -m), (9, m))
    elif name == "SHIFT":
        stroke((0, -15), (15, 0), (7, 0), (7, 13), (-7, 13), (-7, 0), (-15, 0), (0, -15), (3, -12))
    else:
        dx, dy = {"LEFT": (-1, 0), "RIGHT": (1, 0), "UP": (0, -1), "DOWN": (0, 1)}[name]
        stroke((-13*dx, -13*dy), (13*dx, 13*dy))
        stroke((3*dx-10*dy, 3*dy+10*dx), (13*dx, 13*dy), (3*dx+10*dy, 3*dy-10*dx))
    return mask.resize((48, 48), Image.Resampling.LANCZOS)


def _key(d, theme, key, caps, shift, ime_badge="IME", follow_windows=False,
         mode="desktop"):
    c, s = theme.colors, theme.style
    name = key.token
    x, y = key.center
    l, t, r, b = key.rect
    active = {"SHIFT": shift, "CASE": caps, "IME": follow_windows and mode not in ("practice", "manual")}.get(name, False)
    function = name in theme.labels and name != "SPACE"
    fill, ink, line = ("field", "muted", "line") if function else ("key", "text", "border")
    if name == "ENTER" or (name == "SHIFT" and shift):
        fill, ink, line = "accent", "highlight", "accent"
    elif active:
        fill, ink, line = "active", "text", "accent"
    d.rounded_rectangle(key.rect, radius=s["radius"], fill=c[fill], outline=c[line])
    if active:
        d.rounded_rectangle((x-10, b-10, x+10, b-8), 1, c["accent"])
    if ((name in DIRECTIONS or name in ("BACKSPACE", "ENTER", "SHIFT"))
            and theme.labels[name] == DEFAULT.labels[name] and min(r-l, b-t) >= 42):
        d.bitmap((x-24, y-24), _key_icon(name), fill=c[ink])
    elif name == "IME":
        if mode in ("practice", "manual"):
            _caption(d, "IME", x-9, y, 17, r-l-30, c["muted"])
            d.arc((x+17, y-9, x+25, y+2), 180, 360, fill=c["muted"], width=2)
            d.rounded_rectangle((x+15, y-3, x+27, y+7), 2, fill=c["muted"])
        else:
            badge = ime_badge if ime_badge != "IME" else _label(theme, name)
            _caption(d, badge, x, y, 29 if len(badge) == 1 else 22, r-l-12, c["text"])
    elif name in theme.labels:
        _caption(d, _label(theme, name), x, y, s["label"], r-l-12,
                 c["muted"] if name == "SPACE" else c[ink])
    elif name in PAIRS:
        _caption(d, "   ".join(name.upper()), x, y, s["letter"], r-l-16, c[ink])
    else:
        value = character(name, caps, shift)
        size = s["letter"]
        if name.isdigit():
            size -= 6
            ink = "muted" if not shift else "text"
        _caption(d, value, x, y, size, r-l-10, c[ink])
        if name in ("f", "j"):
            d.rounded_rectangle((x-7, b-9, x+7, b-7), 1, c["muted"])


def panel(uppercase, *, shift=False, layout="qwerty", ime_badge="IME",
          follow_windows=False, mode="desktop", theme=DEFAULT):
    image = Image.new("RGBA", SIZE)
    d = ImageDraw.Draw(image)
    _shell(d, (0, PANEL_TOP, SIZE[0]-1, SIZE[1]-1), theme.colors)
    for key in theme.layouts[layout].keys.values():
        _key(d, theme, key, uppercase, shift, ime_badge, follow_windows, mode)
    return image


def _side_key(key, origin=SIDE_X):
    l, t, r, b = key.rect
    return Key(key.token, (l-origin, t-PANEL_TOP, r-origin, b-PANEL_TOP))


_SETTING_TITLES = {
    "HISTORY": ("拼写记忆", "Learn words"),
    "LAYOUT": ("键盘布局", "Layout"),
    "MODE_ACTION": ("发送方式", "Chat mode"),
    "BIND_MOVE": ("移动", "Move"),
    "BIND_CLICK": ("点击", "Click"),
    "BIND_PAD_RIGHT": ("鼠标右键", "Right click"),
    "BIND_SWIPE": ("摇杆轻触翻页", "Touch scroll"),
    "BIND_WHEEL": ("摇杆滚轮", "Stick wheel"),
    "BIND_DIRECTION": ("滑动方向", "Swipe direction"),
    "BIND_INERTIA": ("松手惯性", "Release inertia"),
    "BIND_SHOW": ("短按唤出", "Tap to show"),
    "BIND_HIDE": ("短按收起", "Tap to hide"),
    "BIND_CHAT": ("唤出 Chatbox", "Hold for chat"),
    "BIND_FOCUS": ("输入 / 游戏", "Input / game"),
}
_BIND_TAB_LABELS = {
    "BIND_KEYS": ("按键", "Keys"),
    "BIND_SCROLL": ("滚动", "Scroll"),
    "BIND_SHORTCUTS": ("快捷键", "Shortcuts"),
}


def _setting_title(theme, token):
    if token in _SETTING_TITLES:
        return _SETTING_TITLES[token][0 if CHINESE else 1]
    return _label(theme, token)


def _setting_row(d, theme, key, value, menu):
    c = theme.colors
    row = _side_key(key)
    l, _, r, _ = row.rect
    y = row.center[1]
    active = menu is not None and menu.row == key.token
    d.rounded_rectangle(row.rect, theme.style["radius"], c["active" if active else "field"],
                        c["accent" if active else "line"])
    _caption(d, _setting_title(theme, key.token), l+12, y, 17, 108, c["text"], anchor="lm")
    _caption(d, value, r-34, y, 17, r-l-159, c["text" if active else "accent"], anchor="rm")
    _chevron(d, r-18, y, c["text" if active else "muted"], "right")


def option_panel(theme, menu):
    image = Image.new("RGBA", MENU_SIZE)
    d = ImageDraw.Draw(image)
    c = theme.colors
    _, t, _, b = menu.rect
    _shell(d, (0, t-PANEL_TOP, image.width-1, b-PANEL_TOP), c, radius=22)
    close = _side_key(menu.keys[-1], MENU_X)
    x, y = close.center
    _caption(d, _setting_title(theme, menu.row), 18, y, 18, image.width-78, c["text"], anchor="lm")
    d.rounded_rectangle(close.rect, 13, c["field"], c["line"])
    for sign in (-1, 1):
        d.line((x-6, y-6*sign, x+6, y+6*sign), c["muted"], 2)
    for key, (_, label, selected) in zip(menu.keys, menu.choices):
        row = _side_key(key, MENU_X)
        l, _, r, _ = row.rect
        y = row.center[1]
        d.rounded_rectangle(row.rect, theme.style["radius"], c["active" if selected else "field"],
                            c["accent" if selected else "line"])
        if "→" in label:
            title, _, changes = label.partition(" · ")
            _caption(d, title, l+15, y-9, 17, r-l-26, c["text"], anchor="lm")
            _caption(d, changes, l+15, y+10, 14, r-l-26, c["accent"], anchor="lm")
        else:
            _caption(d, label, l+15, y, 18, r-l-(52 if selected else 24), c["text"], anchor="lm")
        if selected:
            d.line((r-31, y, r-25, y+6, r-15, y-6), c["text"], 3, joint="curve")
    return image


def _binding_page(d, theme, model, page, keys, menu):
    c = theme.colors
    for side, token in zip(BIND_PAGES, BIND_PAGE_TABS, strict=True):
        relative = _side_key(keys[token])
        active = side == page
        d.rounded_rectangle(relative.rect, theme.style["radius"],
                            c["active" if active else "field"], c["accent" if active else "line"])
        _caption(d, _BIND_TAB_LABELS[token][0 if CHINESE else 1], *relative.center,
                 17, relative.rect[2]-relative.rect[0]-8, c["text"])
    for token in BIND_PAGE_ROWS[page]:
        value = model.prefs.bindings.label(token, chinese=CHINESE)
        _setting_row(d, theme, keys[token], value, menu)
    hint = {"bind_keys": ("键盘和触控板共用移动与点击", "Shared by keyboard and mouse"),
            "bind_scroll": ("轻触后上下转腕，再触即停", "Touch and tilt. Retouch to stop."),
            "bind_shortcuts": ("指向窗口单击，空白处按所选次数退出", "Click a panel. Tap space to exit.")}[page]
    _caption(d, hint[0 if CHINESE else 1], (SIDE_INSET + SIDE_SIZE[0])//2, 374, 15,
             SIDE_SIZE[0]-SIDE_INSET-26, c["muted"])
    if page == "bind_keys":
        binding = model.prefs.bindings
        center = (SIDE_INSET + SIDE_SIZE[0])//2
        button = "Grab" if binding.ray_button == "grip" else ("扳机" if CHINESE else "Trigger")
        _caption(d, "点击用于打字和鼠标左键" if CHINESE else "Click to type or left-click",
                 center, 282, 16, SIDE_SIZE[0]-SIDE_INSET-26, c["text"])
        _caption(d, ("白色射线用 " if CHINESE else "White ray uses ") + button,
                 center, 314, 16, SIDE_SIZE[0]-SIDE_INSET-26, c["accent"])
    for token, label in (("BIND_BACK", ("返回设置", "Back to settings")),
                         ("BIND_RESET", ("恢复默认", "Restore defaults"))):
        relative = _side_key(keys[token])
        d.rounded_rectangle(relative.rect, theme.style["radius"], c["field"], c["line"])
        _caption(d, label[0 if CHINESE else 1], *relative.center, 16,
                 relative.rect[2]-relative.rect[0]-10, c["text"])


def extension(theme, model, motion, mode="desktop", desktop_switch=None, *, side=None, menu=None):
    image = Image.new("RGBA", SIDE_SIZE)
    d = ImageDraw.Draw(image)
    c = theme.colors
    tab = _side_key(EXTRA_KEYS)
    d.rounded_rectangle(tab.rect, 20, c["active" if side == "keys" else "key"], outline=c["border"])
    _chevron(d, *tab.center, c["accent"], "left" if side == "keys" else "right")
    if side is None:
        return image

    _shell(d, (SIDE_INSET, 0, image.width-1, image.height-1), c)
    keys = theme.layouts[model.prefs.layout].side_keys(side, mode)
    if side == "keys":
        d.line((SIDE_INSET+22, 286, image.width-22, 286), c["line"], 1)
        for key in keys.values():
            _key(d, theme, _side_key(key), model.caps, model.shift,
                 model.ime_badge, model.follow_windows, mode)
        return image
    if side in BIND_PAGES:
        _binding_page(d, theme, model, side, keys, menu)
        return image

    span = "跨度" if CHINESE else "Span"
    _caption(d, _label(theme, "MORE"), SIDE_INSET+23, 28, 21, 118, c["text"], anchor="lm")
    _caption(d, f"{span}  {motion.degrees:g}°", image.width-23, 28, 17, 116, c["muted"], anchor="rm")
    for token, key in keys.items():
        relative = _side_key(key)
        l, t, r, b = relative.rect
        x, y = relative.center
        if token in SETTING_ROWS or (token == "MODE_ACTION" and mode == "vrchat"):
            if token == "SENSITIVITY":
                d.rounded_rectangle(relative.rect, theme.style["radius"], c["field"], c["line"])
                _caption(d, "灵敏度" if CHINESE else "Span", l+12, y, 17, 68, c["text"], anchor="lm")
                start, stop = sensitivity_track(relative)
                knob = start + (stop - start) * (motion.degrees - MIN_SPAN) / (MAX_SPAN - MIN_SPAN)
                d.line((start, y, stop, y), c["line"], 3)
                d.line((start, y, knob, y), c["accent"], 3)
                d.ellipse((knob-7, y-7, knob+7, y+7), fill=c["accent"])
                _caption(d, f"{motion.degrees:g}°", r-10, y, 16, 43, c["text"], anchor="rm")
                continue
            if token == "FILTER":
                d.rounded_rectangle(relative.rect, theme.style["radius"], c["field"], c["line"])
                _caption(d, _setting_title(theme, token), l+12, y, 17, 62, c["text"], anchor="lm")
                ticks = filter_ticks(relative)
                d.line((ticks[0], y, ticks[-1], y), c["line"], 3)
                d.line((ticks[0], y, ticks[motion.filter_level], y), c["accent"], 3)
                for level, tick_x in enumerate(ticks):
                    radius = 7 if level == motion.filter_level else 3
                    color = c["accent"] if level <= motion.filter_level else c["muted"]
                    d.ellipse((tick_x-radius, y-radius, tick_x+radius, y+radius), fill=color)
                _caption(d, str(motion.filter_level), r-10, y, 17, 18, c["text"], anchor="rm")
                continue
            options = setting_choices(token, theme, model.prefs, motion)
            value = next(label for _, label, selected in options if selected)
            _setting_row(d, theme, key, value, menu)
            continue
        if token == "BIND_OPEN":
            d.rounded_rectangle(relative.rect, theme.style["radius"], c["active"], c["accent"])
            label = ("键位设置", "Key bindings")[0 if CHINESE else 1]
            _caption(d, label, x, y, 18, r-l-24, c["text"])
            _chevron(d, r-24, y, c["accent"], "right")
            continue
        if token == "MODE_ACTION":
            title = {None: ("切换到桌面", "Switch to desktop"),
                     "waiting": ("请指向 XSO 或 OVR 窗口", "Aim at XSO or OVR Toolkit"),
                     "ready": ("确认开启桌面输入", "Enable desktop input")}[desktop_switch][0 if CHINESE else 1]
            d.rounded_rectangle(relative.rect, theme.style["radius"], c["active"], c["line"])
            _caption(d, title, x, y, 19, r-l-20, c["text"])
    return image


def outline_shape(key, theme):
    l, t, r, b = key.rect
    radius = (b-t+1)//2 if t < TOOL_HEIGHT else (20 if key == EXTRA_KEYS else theme.style["radius"])
    return r-l+5, b-t+5, radius


@lru_cache(maxsize=2)
def outline_sheet(theme):
    """All key outlines in one immutable texture, including dynamic IME widths."""
    groups = [ime_strip(n) for n in range(1, 10)]
    groups.append({"EXTRA_KEYS": EXTRA_KEYS})
    groups.append({n: option_keys(PANEL_TOP, n)[0] for n in range(1, MAX_OPTIONS+1)})
    groups.append({"OPTION_CLOSE": close_key(PANEL_TOP)})
    for layout in theme.layouts.values():
        groups.extend((layout.keys, layout.toolbar, layout.strip,
                       layout.side_keys("settings", "desktop"),
                       layout.side_keys("settings", "practice"),
                       layout.side_keys("keys", "desktop")))
        groups.extend(layout.side_keys(page) for page in BIND_PAGES)
    shapes = sorted({outline_shape(key, theme) for group in groups for key in group.values()})
    # Square UV cells keep the same aspect ratio before and after cropping.
    n = ceil(sqrt(len(shapes)))
    tile = (192, 96)
    sheet = Image.new("RGBA", (tile[0]*n, tile[1]*n))
    bounds = {}
    for i, shape in enumerate(shapes):
        w, h, radius = shape
        mask = Image.new("L", (w*2, h*2))
        d = ImageDraw.Draw(mask)
        d.rounded_rectangle((0, 0, w*2-1, h*2-1), (radius+2)*2, fill=18, outline=68, width=12)
        d.rounded_rectangle((4, 4, w*2-5, h*2-5), radius*2, outline=255, width=6)
        sprite = Image.new("RGBA", tile, "white")
        sprite.putalpha(mask.resize(tile, Image.Resampling.LANCZOS))
        row, col = divmod(i, n)
        sheet.paste(sprite, (col*tile[0], row*tile[1]))
        bounds[shape] = col/n, row/n, (col+1)/n, (row+1)/n
    return sheet, bounds


def reticle(hand):
    image = Image.new("RGBA", (64, 64))
    d = ImageDraw.Draw(image)
    for radius in ((25,) if hand == "left" else (25, 19)):
        d.ellipse((31-radius, 31-radius, 33+radius, 33+radius), outline="black", width=5)
        d.ellipse((32-radius, 32-radius, 32+radius, 32+radius), outline="white", width=3)
    return image


def ray_dot():
    image = Image.new("RGBA", (32, 32))
    ImageDraw.Draw(image).ellipse((3, 3, 28, 28), fill="white", outline="black", width=4)
    return image
