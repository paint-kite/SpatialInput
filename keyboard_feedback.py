"""Feedback for active keyboard targets, independent of SteamVR and audio drivers."""

HOVER_PULSE = (.009, 135., .12)
PRESS_PULSE = (.018, 165., .28)
HOVER_INTERVAL = .045


def available(token, choices, mode, motion=None):
    if token == "CODE":
        return bool(choices.pairs)
    if token is None:
        return False
    system = choices.system
    if token == "IME":
        return mode not in ("practice", "manual") and system is None and not choices.pairs
    if token.startswith("PICK"):
        return token[4:].isdigit() and int(token[4:]) < len(choices.visible)
    if token == "PREV":
        return system.previous if system is not None else choices.pages > 1
    if token == "NEXT":
        return system.next if system is not None else choices.pages > 1
    if token == "CLEAR":
        return system is None and bool(choices.options or choices.prefix)
    return True


class KeyFeedback:
    def __init__(self, pulse=None, click=None):
        self.pulse = pulse
        self.click = click
        self.hovered = {}
        self.pressed_until = {}
        self._last_pulse = {}

    def clear(self):
        self.hovered.clear()
        self.pressed_until.clear()

    def update(self, t, hovered, pressed, *, controller=True):
        for hand in pressed:
            self.pressed_until[hand] = t + .13
        if self.pulse and controller:
            for hand in hovered.keys() | pressed:
                if hand in pressed:
                    pulse = PRESS_PULSE
                elif (hovered[hand] != self.hovered.get(hand)
                      and t - self._last_pulse.get(hand, -1.) >= HOVER_INTERVAL):
                    pulse = HOVER_PULSE
                else:
                    continue
                self.pulse(hand, *pulse)
                self._last_pulse[hand] = t
        self.hovered = hovered
        if pressed and self.click:
            self.click()
