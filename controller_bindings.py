"""Physical controller choices shared by the keyboard, desktop and shortcut router."""

from dataclasses import dataclass, replace
from functools import lru_cache


SIDES = ("left", "right")
_SOLO = ("right_stick", "left_stick", "right_a", "left_a", "right_b", "left_b")
_OPTIONS = {
    "move": ("grip", "a_touch", "b_touch", "trigger", "trigger_touch"),
    "click": ("trigger", "trigger_touch", "a_touch", "b_touch"),
    "pad_right": ("right_b", "right_a", "left_b", "left_a", "right_trigger", "left_trigger",
                  "right_b_touch", "right_a_touch", "left_b_touch", "left_a_touch", "off"),
    "swipe": ("right", "left", "off"),
    "wheel": ("right", "left", "off"),
    "direction": ("natural", "reverse"),
    "inertia": ("on", "off"),
    "show": _SOLO,
    "hide": ("default",) + _SOLO,
    "chat": ("stick", "left_stick", "right_stick"),
    "game_clicks": (1, 2),
    "focus": ("trigger", "a", "b"),
}
_LABELS = {
    "grip": ("Grab", "Grab"), "trigger": ("扳机", "Trigger"), "stick": ("摇杆", "Stick"),
    "a": ("A / X", "A / X"), "b": ("B / Y", "B / Y"),
    "left": ("左手", "Left"), "right": ("右手", "Right"),
    "natural": ("自然", "Natural"), "reverse": ("反向", "Reverse"),
    "on": ("开", "On"), "off": ("关", "Off"), "default": ("默认 · 右摇杆", "R stick +"),
}


def _name(token):
    return token.removeprefix("BIND_").lower()


def _base(control):
    return control.removesuffix("_touch")


def _can_click(move, control):
    # A touch can arm motion before a full press. The reverse can't produce a fresh click.
    return move not in (control, _base(control))


def _value(sample, name):
    if name in ("grip", "trigger"):
        return sample.get(name)
    return sample.get("controls", {}).get(name, sample.get(name))


@dataclass(frozen=True, slots=True)
class Bindings:
    move: str = "grip"
    click: str = "trigger"
    pad_right: str = "right_b"
    swipe: str = "right"
    wheel: str = "right"
    direction: str = "natural"
    inertia: str = "on"
    show: str = "right_stick"
    hide: str = "default"
    chat: str = "stick"
    game_clicks: int = 2
    focus: str = "trigger"

    def __post_init__(self):
        if any(getattr(self, name) not in values for name, values in _OPTIONS.items()):
            raise ValueError("Unknown controller binding")
        move = _base(self.move)
        right = self.pad_right.partition("_")[2]
        if (not _can_click(self.move, self.click) or not _can_click(self.move, right)
                or _base(self.click) == _base(right)):
            raise ValueError("Each click must have a separate edge after movement starts")
        # A press also activates that button's capacitive sensor.
        shortcuts = {key.partition("_")[2] for key in self.solo_keys()}
        if self.focus in shortcuts or move in shortcuts or (move == self.focus and move != "trigger"):
            raise ValueError("A shortcut would also start another gesture")

    @property
    def ray_button(self):
        return "grip" if _base(self.move) == "trigger" else "trigger"

    @property
    def focus_button(self):
        return self.ray_button if self.focus == "trigger" else self.focus

    @property
    def chat_hands(self):
        return SIDES if self.chat == "stick" else (self.chat.partition("_")[0],)

    @classmethod
    def load(cls, values):
        if not isinstance(values, dict):
            return cls()
        valid = {k: v for k, v in values.items() if k in _OPTIONS and v in _OPTIONS[k]}
        # Prefer a compatible custom keyboard binding, then its desktop equivalent.
        # Never reinterpret a retired full face-button press as a capacitive touch.
        def candidates(name, default, old_keys):
            if name in valid:
                return (valid.pop(name), default)
            return (*(values[k] for k in old_keys if values.get(k) in _OPTIONS[name]
                      and values[k] != default), default)

        moves = candidates("move", "grip", ("key_grip", "pad_grip"))
        clicks = candidates("click", "trigger", ("key_select", "pad_select"))
        for move in moves:
            for click in clicks:
                try:
                    return cls(move=move, click=click, **valid)
                except ValueError:
                    continue
        # A legacy right trigger may need a different left click after migration.
        for click in _OPTIONS["click"]:
            try:
                return cls(click=click, **valid)
            except ValueError:
                continue
        return cls()

    def choices(self, token, *, chinese=True):
        """List valid values for one binding, marking the current value."""
        name = _name(token)
        if name not in _OPTIONS:
            return ()
        current = getattr(self, name)
        result = []
        for value in _OPTIONS[name]:
            candidate = self.choose(name, value)
            if getattr(candidate, name) != value:
                continue
            label = candidate.label(name, chinese=chinese)
            # Show any automatic conflict resolution before the user selects it.
            for other, title in (("move", ("移动", "Move")), ("click", ("点击", "Click")),
                                 ("pad_right", ("右键", "Right"))):
                if other != name and getattr(candidate, other) != getattr(self, other):
                    label += " · " + title[0 if chinese else 1] + "→" + candidate.label(other, chinese=chinese)
            if candidate.ray_button != self.ray_button:
                label += (" · 射线→" if chinese else " · Ray→") + _LABELS[candidate.ray_button][0 if chinese else 1]
            result.append((value, label, value == current))
        return tuple(result)

    def choose(self, token, value):
        """Return a valid binding selection, leaving this instance unchanged otherwise."""
        name = _name(token)
        if name not in _OPTIONS or value not in _OPTIONS[name] or value == getattr(self, name, None):
            return self
        if name not in ("move", "click"):
            try:
                return replace(self, **{name: value})
            except ValueError:
                return self
        move = value if name == "move" else self.move
        click = value if name == "click" else self.click
        if name == "click" and not _can_click(move, click):
            move = "grip"
        if name == "move" and not _can_click(move, click):
            click = next(c for c in _OPTIONS["click"] if _can_click(move, c)
                         and _base(c) != _base(self.pad_right.partition("_")[2]))
        # Keep the right button if possible. A full press must not also send a left click.
        side, _, right = self.pad_right.partition("_")
        pad_right = self.pad_right
        if not _can_click(move, right) or _base(right) == _base(click):
            button = next(b for b in ("b", "a", "trigger") if _can_click(move, b) and b != _base(click))
            pad_right = side + "_" + button
        try:
            return replace(self, move=move, click=click, pad_right=pad_right)
        except ValueError:
            return self

    def label(self, token, *, chinese=True):
        name = _name(token)
        value = getattr(self, name)
        lang = 0 if chinese else 1
        if name == "game_clicks":
            return (("单击", "Single click") if self.game_clicks == 1 else
                    ("双击", "Double click"))[lang]
        if name == "focus":
            value = self.focus_button
        if name in ("move", "click") and value == "trigger":
            return ("扣下扳机", "Press trigger")[lang]
        if name == "chat":
            return {"stick": ("长按双摇杆", "Both sticks"),
                    "left_stick": ("长按左摇杆", "Left stick"),
                    "right_stick": ("长按右摇杆", "Right stick")}[value][lang]
        if value in _LABELS:
            return _LABELS[value][lang]
        prefix = ""
        if value.endswith("_touch"):
            prefix = "轻触" if chinese else "Touch "
            value = _base(value)
        if "_" not in value:
            return prefix + _LABELS[value][lang]
        side, control = value.split("_", 1)
        prefix += (("右", "R ") if side == "right" else ("左", "L "))[lang]
        if control in ("a", "b"):
            return prefix + (control.upper() if side == "right" else {"a": "X", "b": "Y"}[control])
        return prefix + _LABELS[control][lang]

    def solo_keys(self):
        hide = "right_stick" if self.hide == "default" else self.hide
        return {self.show, hide}

    @lru_cache(maxsize=16)
    def requested(self, pad, keyboard):
        """Ask the provider only for optional controls used by this context."""
        requests = {tuple(key.split("_", 1)) for key in self.solo_keys()}
        for side in SIDES:
            names = [self.focus]
            if keyboard or pad:
                names.extend((self.move, self.click))
            if pad and side == self.swipe:
                names.append("stick_touch")
            requests.update((side, name) for name in names)
        if pad and self.pad_right != "off":
            requests.add(tuple(self.pad_right.split("_", 1)))
        return frozenset((side, key) for side, key in requests
                         if key not in ("trigger", "grip", "stick", "off"))

    def motion(self, hands, *, pad):
        right_side, _, right = self.pad_right.partition("_")
        result = {}
        for side, raw in hands.items():
            sample = dict(raw, grip=_value(raw, self.move), trigger=_value(raw, self.click))
            if pad:
                sample["b"] = _value(raw, right) if side == right_side else None
                sample["stick_touch"] = _value(raw, "stick_touch")
                sample["shortcut_down"] = (raw.get("stick_click") or raw.get("trigger")
                                           or _value(raw, "a") or _value(raw, "b"))
            else:
                sample["ray_trigger"] = raw.get(self.ray_button)
            result[side] = sample
        return result

    def rays(self, hands):
        return {side: dict(raw, trigger=_value(raw, self.focus_button),
                           grip=(raw.get("grip") if self.ray_button == "trigger" else False)
                           or _value(raw, self.move) is True)
                for side, raw in hands.items()}

    def shortcuts(self, hands, sticks):
        """Keep face presses used with the cursor out of the solo/chord recognizers."""
        result = {}
        # Both stick states also disambiguate solo taps from a two-stick hold.
        keys = self.solo_keys() | {"left_stick", "right_stick"}
        for name in keys:
            side, key = name.split("_", 1)
            if side in hands:
                sample = hands[side]
                result[name] = (sticks.get(side) if key == "stick" else
                                None if _value(sample, self.move) else _value(sample, key))
        return result
