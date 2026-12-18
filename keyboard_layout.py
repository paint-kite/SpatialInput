"""Declarative panel geometry shared between the renderer and controller hit tests."""

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
from math import isfinite
from string import ascii_lowercase
from PIL import ImageColor
from motion_profile import MIN_SPAN, MAX_SPAN

SIZE = (1100, 520)
WIDTH = 0.78
SCALE = WIDTH / SIZE[0]
HEADER = 84
TOOL_HEIGHT = 64
PANEL_TOP = 76
FIELD_RECT = (111, -HEADER, 989, -13)
SIDE_X = SIZE[0] + 16
SIDE_INSET = 56
SIDE_WIDTH = SIDE_INSET + 284
SIDE_SIZE = SIDE_WIDTH, SIZE[1] - PANEL_TOP
SIDE_RECT = (SIDE_X + SIDE_INSET, PANEL_TOP, SIDE_X + SIDE_WIDTH - 1, SIZE[1] - 1)
MENU_X = SIDE_X + SIDE_WIDTH + 12
MENU_SIZE = 238, SIDE_SIZE[1]
MAX_OPTIONS = 11
LAYOUTS = ("qwerty", "paired")
HANDS = ("left", "right")
STRIP = ("CODE", "PREV", "PICK0", "PICK1", "PICK2", "PICK3", "NEXT", "CLEAR")
STRIP_END = 736
SETTING_ROWS = ("LAYOUT", "INVERT_Y", "SCROLL", "SENSITIVITY", "FILTER", "PREDICT", "HISTORY")
SLIDER_FIELDS = {"FILTER": "filter_level", "SENSITIVITY": "degrees"}
BIND_PAGES = ("bind_keys", "bind_scroll", "bind_shortcuts")
BIND_PAGE_TABS = ("BIND_KEYS", "BIND_SCROLL", "BIND_SHORTCUTS")
BIND_PAGE_ROWS = {
    "bind_keys": ("BIND_MOVE", "BIND_CLICK", "BIND_PAD_RIGHT"),
    "bind_scroll": ("BIND_SWIPE", "BIND_WHEEL", "BIND_DIRECTION", "BIND_INERTIA"),
    "bind_shortcuts": ("BIND_SHOW", "BIND_HIDE", "BIND_CHAT", "BIND_FOCUS"),
}
DEFAULT_THEME = Path(__file__).parent / "themes" / "default" / "keyboard.json"


@dataclass(frozen=True)
class Key:
    token: str
    rect: tuple

    @property
    def center(self):
        x, y, r, b = self.rect
        return (x + r) // 2, (y + b) // 2

    def contains(self, x, y, pad=0):
        l, t, r, b = self.rect
        return l - pad <= x <= r + pad and t - pad <= y <= b + pad

    @property
    def letter(self):
        return len(self.token) == 1 and self.token in ascii_lowercase


_mid = (PANEL_TOP + SIZE[1]) // 2
EXTRA_KEYS = Key("EXTRA_KEYS", (SIDE_X, _mid - 46, SIDE_X + 44, _mid + 46))


def option_keys(anchor_y, count, row=""):
    """Fit a list beside its parent row without extending past the keyboard."""
    if not 1 <= count <= MAX_OPTIONS:
        raise ValueError("Invalid option count")
    pitch = min(53, (MENU_SIZE[1] - 62) // count)
    height = 62 + count * pitch
    top = max(PANEL_TOP, min(SIZE[1] - height, anchor_y - height // 2))
    keys = []
    for i in range(count):
        y = top + 54 + i * pitch
        keys.append(Key(f"OPTION_{row}_{i}", (MENU_X + 12, y, MENU_X + MENU_SIZE[0] - 13, y + pitch - 6)))
    return tuple(keys)


def close_key(top):
    x = MENU_X + MENU_SIZE[0] - 50
    return Key("OPTION_CLOSE", (x, top + 8, x + 39, top + 46))


def filter_ticks(key):
    """Return the six filter slider positions in the key's panel coordinates."""
    left, _, right, _ = key.rect
    start, stop = left + 68, right - 32
    return tuple(round(start + (stop - start) * level / 5) for level in range(6))


def filter_level_at(key, x):
    """Map a panel x coordinate to the nearest clamped filter level."""
    ticks = filter_ticks(key)
    return min(range(6), key=lambda level: abs(x - ticks[level]))


def sensitivity_track(key):
    left, _, right, _ = key.rect
    return left + 84, right - 55


def sensitivity_at(key, x):
    start, stop = sensitivity_track(key)
    fraction = min(1., max(0., (x - start) / (stop - start)))
    return round(MIN_SPAN + fraction * (MAX_SPAN - MIN_SPAN), 1)


def slider_value(key, x):
    return filter_level_at(key, x) if key.token == "FILTER" else sensitivity_at(key, x)


def _candidate_keys(count, *, system):
    # Both page arrows live at the right so the first choice stays by the marker.
    keys = {"CODE": Key("CODE", (16, 7, 52, 56))}
    if system:
        keys["PREV"] = Key("PREV", (627, 7, 672, 56))
        keys["NEXT"] = Key("NEXT", (675, 7, 727, 56))
    else:
        keys["PREV"] = Key("PREV", (579, 7, 624, 56))
        keys["NEXT"] = Key("NEXT", (627, 7, 672, 56))
        keys["CLEAR"] = Key("CLEAR", (675, 7, 727, 56))
    if count:
        left = 55
        width = min(129, (keys["PREV"].rect[0] - left) / count)
        for index in range(count):
            keys[f"PICK{index}"] = Key(f"PICK{index}",
                                      (round(left + index * width), 7,
                                       round(left + (index + 1) * width) - 3, 56))
    return keys


@lru_cache(maxsize=10)
def ime_strip(count):
    """Return the shared geometry for a Windows IME candidate page."""
    return _candidate_keys(max(0, min(9, int(count))), system=True)


def check_rect(rect, start, stop):
    l, t, r, b = rect
    if (not all(type(v) is int for v in rect) or not (0 <= l < r <= SIZE[0] and start <= t < b <= stop)
            or min(r - l, b - t) < 24):
        raise ValueError(f"Invalid key bounds {rect}")
    return tuple(rect)


class Layout:
    def __init__(self, spec, toolbar, gap, extension):
        self.toolbar = toolbar
        self.pad = gap / 2
        self.keys = {}
        for x, y, right, bottom, items in spec["rows"]:
            items = [(item, 1) if isinstance(item, str) else item for item in items]
            # Older themes supplied their own candidate row.
            if tuple(name for name, _ in items) == STRIP:
                continue
            if not items or any(type(weight) not in (int, float) or not isfinite(weight)
                                or weight <= 0 for _, weight in items):
                raise ValueError("Expected positive key widths")
            step = (right - x - gap * (len(items) - 1)) / sum(w for _, w in items)
            for token, weight in items:
                end = x + weight * step
                bounds = check_rect((round(x), y, round(end), bottom), PANEL_TOP, SIZE[1])
                if (not isinstance(token, str) or token.startswith(("BIND_", "OPTION_"))
                        or token in self.keys or token in STRIP or token in self.toolbar
                        or token in (*SETTING_ROWS, "MODE_ACTION", "EXTRA_KEYS", "TOUCHPAD",
                                     "FILTER_LESS", "FILTER_MORE")):
                    raise ValueError(f"Duplicate or invalid key {token}")
                self.keys[token] = Key(token, bounds)
                x = end + gap
        self.home = dict(zip(HANDS, spec["home"], strict=True))
        if any(token not in self.keys or token in STRIP for token in self.home.values()):
            raise ValueError("Home positions must be ordinary keys")
        self.strip = _candidate_keys(4, system=False)
        self.extra = {}
        left = SIDE_RECT[0] + 17
        right = SIDE_RECT[2] - 16
        symbols = [name for row in extension for name in row if name not in self.keys]
        # A complete legacy QWERTY layout may already include the symbols.
        if len(symbols) > 12:
            raise ValueError("Too many extension keys")
        for index, name in enumerate(symbols):
            row, col = divmod(index, 3)
            x, y = left + col * 86, PANEL_TOP + 16 + row * 66
            self.extra[name] = Key(name, (x, y, x + 78, y + 58))
        # Direction keys have distinct lookup names while dispatching the usual actions.
        nav = (("NAV_UP", "UP"), ("NAV_LEFT", "LEFT"), ("NAV_DOWN", "DOWN"), ("NAV_RIGHT", "RIGHT"))
        nav_positions = ((1, 0), (0, 1), (1, 1), (2, 1))
        for (lookup, action), (col, row) in zip(nav, nav_positions, strict=True):
            x, y = left + col * 86, PANEL_TOP + 300 + row * 68
            self.extra[lookup] = Key(action, (x, y, x + 78, y + 60))
        if "IME" not in self.keys:
            # Legacy themes can fill every symbol slot. Use the space beside Up.
            x, y = left + 172, PANEL_TOP + 300
            self.extra["IME"] = Key("IME", (x, y, x + 78, y + 60))
        self.settings = {}
        unused = "HISTORY" if any(k.letter for k in self.keys.values()) else "PREDICT"
        for name in SETTING_ROWS:
            if name == unused:
                continue
            y = PANEL_TOP + 49 + len(self.settings) * 45
            self.settings[name] = Key(name, (left, y, right, y + 40))
        self.settings["BIND_OPEN"] = Key("BIND_OPEN", (left, PANEL_TOP + 322, right, PANEL_TOP + 366))
        self._mode_settings = dict(self.settings)
        self._mode_settings["MODE_ACTION"] = Key("MODE_ACTION", (left, PANEL_TOP + 374, right, PANEL_TOP + 428))
        self.binding_pages = {}
        tab_left, tab_top = left, PANEL_TOP + 16
        tab_width, tab_gap = 80, 4
        for page in BIND_PAGES:
            page_keys = self.binding_pages.setdefault(page, {})
            for page_index, token in enumerate(BIND_PAGE_TABS):
                x = tab_left + page_index * (tab_width + tab_gap)
                page_keys[token] = Key(token, (x, tab_top, x + tab_width, tab_top + 42))
        row_left, row_top, row_width, row_height, row_gap = left, PANEL_TOP + 80, right-left, 48, 8
        for page in BIND_PAGES:
            page_keys = self.binding_pages[page]
            for index, token in enumerate(BIND_PAGE_ROWS[page]):
                y = row_top + index * (row_height + row_gap)
                page_keys[token] = Key(token, (row_left, y, row_left + row_width, y + row_height))
            page_keys["BIND_BACK"] = Key("BIND_BACK", (left, PANEL_TOP + 398, left + 122, PANEL_TOP + 438))
            page_keys["BIND_RESET"] = Key("BIND_RESET", (right - 122, PANEL_TOP + 398, right, PANEL_TOP + 438))
        for group in (self.keys, self.toolbar):
            for key in group.values():
                l, t, r, b = key.rect
                for other in group.values():
                    x, y, x1, y1 = other.rect
                    if key != other and l < x1 and t < y1 and r > x and b > y:
                        raise ValueError(f"Overlapping keys: {key.token} and {other.token}")
        self.bounds = (21, 30, 1079, max(k.rect[3] for k in self.keys.values()) - 1)
        for key in (*self.keys.values(), *self.toolbar.values(), *self.strip.values()):
            x, y = key.center
            if not (21 <= x <= 1079 and 30 <= y <= self.bounds[3]) or self.key_at(x, y) != key.token:
                raise ValueError(f"Unreachable key: {key.token}")

    def side_keys(self, side, mode="desktop"):
        if side == "keys":
            return self.extra
        if side == "settings":
            return self._mode_settings if mode in ("practice", "vrchat") else self.settings
        if side in self.binding_pages:
            return self.binding_pages[side]
        return {}

    def center(self, token):
        if token == "EXTRA_KEYS":
            return EXTRA_KEYS.center
        page_key = next((keys[token] for keys in self.binding_pages.values() if token in keys), None)
        return (self.toolbar.get(token) or self.strip.get(token) or page_key or self._mode_settings.get(token)
                or self.extra.get(token) or self.keys[token]).center

    def prediction_keys(self, letters):
        """Only ordinary letters can claim a gap. Use the original keys for feedback."""
        return tuple(self.keys[name] for name in letters[:2]
                     if name in self.keys and self.keys[name].letter)

    def hit_key(self, x, y, side=None, system_count=None, mode="desktop", *, tools_only=False,
                predicted=(), menu=None):
        """Return the exact visible key, including distinct copies of navigation keys."""
        if 0 <= y < TOOL_HEIGHT:
            group = ime_strip(system_count) if x <= STRIP_END and system_count is not None else (
                self.strip if x <= STRIP_END else self.toolbar)
        elif x >= SIDE_X:
            if x >= MENU_X:
                if menu and menu.row in self.side_keys(side, mode):
                    return next((key for key in menu.keys if key.contains(x, y)), None)
                return None
            if EXTRA_KEYS.contains(x, y):
                return EXTRA_KEYS
            group = self.side_keys(side, mode)
        elif not tools_only and y >= PANEL_TOP and x <= SIZE[0]:
            # Exact hits take precedence even when a custom layout has narrow gaps.
            direct = next((k for k in self.keys.values() if k.contains(x, y)), None)
            if direct is not None:
                return direct
            base = next((k for k in self.keys.values() if k.contains(x, y, self.pad)), None)
            if predicted and base is not None and base.letter:
                # Bias only empty space. In a shared gap the higher-ranked letter wins.
                margin = self.pad + min(self.pad, 6)
                for key in predicted:
                    if key.contains(x, y, margin):
                        return key
            return base
        else:
            return None
        return next((k for k in group.values() if k.contains(x, y)), None)

    def tool_at(self, x, y, side=None, system_count=None, mode="desktop"):
        key = self.hit_key(x, y, side, system_count, mode, tools_only=True)
        return key.token if key else None

    def key_at(self, x, y, side=None, system_count=None, mode="desktop"):
        key = self.hit_key(x, y, side, system_count, mode)
        return key.token if key else None


class Theme:
    def __init__(self, spec):
        if spec["version"] != 1:
            raise ValueError("Unsupported theme format")
        self.colors = {k: ImageColor.getcolor(color, "RGBA") for k, color in spec["colors"].items()}
        self.style = spec["style"]
        if (any(type(v) is not int or not 0 <= v <= 64 for v in self.style.values())
                or self.style["gap"] > 24
                or any(not 13 <= self.style[name] <= 36 for name in ("title", "letter", "label"))):
            raise ValueError("Invalid theme sizes")
        self.labels = spec["labels"]
        if any(not isinstance(v, list) or len(v) != 2 or
               any(not isinstance(s, str) or not s.isprintable() or not 1 <= len(s) <= 32
                   for s in v) for v in self.labels.values()):
            raise ValueError("Expected pairs of short text labels")
        toolbar = {name: Key(name, check_rect(rect, 0, 64)) for name, rect in spec["toolbar"].items()}
        for key in toolbar.values():
            l, t, r, b = key.rect
            if l < STRIP_END + 12 or r - l < 90 or not t <= 30 <= b:
                raise ValueError(f"Invalid toolbar placement: {key.token}")
        extension = spec["extension"]
        if len(extension) != 4 or any(len(row) != 3 for row in extension) or len(
                {key for row in extension for key in row}) != 12:
            raise ValueError("Expected four rows of three distinct symbols")
        self.layouts = {k: Layout(v, toolbar, self.style["gap"], extension)
                        for k, v in spec["layouts"].items()}


def load_theme(path=None):
    try:
        return _load_theme(path)
    except (AttributeError, TypeError, KeyError, IndexError, OverflowError, RecursionError) as exc:
        raise ValueError(f"Malformed keyboard theme: {exc}") from exc


def _load_theme(path):
    spec = json.loads(DEFAULT_THEME.read_text(encoding="utf-8-sig"))
    if path:
        override = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(override, dict) or override.get("version") != 1:
            raise ValueError("Expected keyboard theme version 1")
        if override.keys() - spec.keys():
            raise ValueError("Unknown keyboard theme section")
        if "extension" in override:
            if sorted(sum(override["extension"], [])) != sorted(sum(spec["extension"], [])):
                raise ValueError("Theme must preserve all extension symbols")
            spec["extension"] = override["extension"]
        if ("SCROLL" in override.get("toolbar", {})
                and set(override["toolbar"]) <= {"SCROLL", "LAYOUT", "HIDE"}):
            # v1 put SCROLL where MORE now lives. Use the new strip geometry.
            override.pop("toolbar")
        if "LAYOUT" in override.get("toolbar", {}):
            # Earlier v1 themes put the layout toggle next to More.
            override["toolbar"].pop("LAYOUT")
            if override.get("labels", {}).get("MORE") == ["更多", "More"]:
                override["labels"].pop("MORE")
        for part in ("colors", "style", "labels", "layouts", "toolbar"):
            for name, value in override.get(part, {}).items():
                if part == "labels" and name in ("LOCAL", "MOTION", "TOUCHPAD", "nine", "PINYIN", "ABC", "NUM"):
                    # Ignore retired controls in older themes.
                    continue
                if part == "layouts" and name == "nine":
                    continue
                if name not in spec[part]:
                    raise ValueError(f"Unknown {part} entry: {name}")
                spec[part][name] = value
        for name in override.get("layouts", {}):
            if name == "nine":
                continue
            layout = spec["layouts"][name]
            for row in layout.get("rows", []):
                for index, item in enumerate(row[-1]):
                    if item == "LOCAL":
                        row[-1][index] = "IME"
                    elif isinstance(item, list) and item and item[0] == "LOCAL":
                        item[0] = "IME"
    theme = Theme(spec)
    if path:
        def actions(layout):
            return set(layout.keys) | {key.token for key in layout.extra.values()}
        for name, original in DEFAULT.layouts.items():
            changed = theme.layouts[name]
            if actions(original) != actions(changed):
                raise ValueError(f"Theme must preserve all actions in {name}")
    return theme


DEFAULT = load_theme()
HIDE_RECT = DEFAULT.layouts["qwerty"].toolbar["HIDE"].rect
