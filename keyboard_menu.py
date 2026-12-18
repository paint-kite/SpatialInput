"""A snapshot of the options visible beside one keyboard setting."""

from dataclasses import dataclass

from keyboard_layout import LAYOUTS, MENU_SIZE, MENU_X, close_key, option_keys
from panel_fonts import CHINESE


def setting_choices(row, theme, prefs, motion):
    """Return (value, label, selected) triples for the current configuration."""
    lang = 0 if CHINESE else 1
    if row == "HISTORY":
        return ((False, ("关", "Off")[lang], not prefs.history),
                (True, ("开", "On")[lang], prefs.history),
                ("clear", ("清除拼写记忆", "Clear history")[lang], False))
    if row == "BIND_FOCUS":
        binding = prefs.bindings
        clicks = binding.label("game_clicks", chinese=CHINESE)
        title = ("回游戏点击：", "Game exit: ")[lang]
        return (*binding.choices(row, chinese=CHINESE),
                ("game_clicks", title + clicks, False))
    if row.startswith("BIND_"):
        return prefs.bindings.choices(row, chinese=CHINESE)
    if row in ("INVERT_Y", "PREDICT"):
        current = motion.invert_y if row == "INVERT_Y" else prefs.prediction
        return ((False, ("关", "Off")[lang], not current), (True, ("开", "On")[lang], current))
    if row == "MODE_ACTION":
        return (("send", ("直接发送", "Send")[lang], prefs.vrchat_mode == "send"),
                ("draft", ("草稿模式", "Draft")[lang], prefs.vrchat_mode == "draft"))
    if row == "LAYOUT":
        values, current = LAYOUTS, prefs.layout
    elif row == "SCROLL":
        values, current = ("vertical", "circular"), prefs.scroll
    else:
        return ()
    return tuple((v, theme.labels[v][lang], v == current) for v in values)


@dataclass(frozen=True)
class OptionMenu:
    row: str
    choices: tuple
    keys: tuple
    rect: tuple

    @classmethod
    def open(cls, row, theme, prefs, motion):
        choices = setting_choices(row, theme, prefs, motion)
        if not choices:
            raise ValueError(f"Unknown keyboard option: {row}")
        y = theme.layouts[prefs.layout].center(row)[1]
        keys = option_keys(y, len(choices), row)
        top, bottom = keys[0].rect[1] - 54, keys[-1].rect[3] + 13
        return cls(row, choices, keys + (close_key(top),), (MENU_X, top, MENU_X + MENU_SIZE[0] - 1, bottom))

    def choice(self, token):
        return next((item for key, item in zip(self.keys, self.choices) if key.token == token), None)
