"""Pure state machine for the blank-space click exit gesture."""

from math import hypot, isfinite


def valid_tip_ray(sample):
    tip, aim = sample.get("tip"), sample.get("aim")
    try:
        return (tip is not None and aim is not None and len(tip) == len(aim) == 3
                and all(isfinite(v) for v in (*tip, *aim)) and hypot(*aim) > 1e-8)
    except (TypeError, ValueError, OverflowError):
        return False


class BlankDoubleClick:
    """Recognize one or two short, blank taps from one tracked controller."""

    MAX_TAP = 0.25
    MAX_GAP = 0.30
    FRAME_GAP = 0.15

    def __init__(self, clicks=2):
        if clicks not in (1, 2):
            raise ValueError("Expected one or two clicks")
        self.clicks = clicks
        self.reset()

    def reset(self):
        self._last_t = None
        self._previous = {}
        self._clear_gesture()

    def _clear_gesture(self):
        self._controller = None
        self._pressed_at = self._released_at = None

    def update(self, t, hands, *, occupied=(), blocked=False) -> bool:
        hands = hands or {}
        gap = self._last_t is None or not 0 < t - self._last_t < self.FRAME_GAP
        previous = self._previous
        self._previous = {(name, s["device"]): s.get("trigger") for name, s in hands.items()
                          if s and s.get("device") is not None}
        self._last_t = t
        # Remember blocked samples too, so a held trigger never becomes a new press.
        if gap or blocked:
            self._clear_gesture()
            return False

        if self._controller is not None:
            name, _ = self._controller
            down = self._previous.get(self._controller)
            if (type(down) is not bool or name in occupied
                    or hands[name].get("grip") is not False or not valid_tip_ray(hands[name])):
                self._clear_gesture()
            elif self._pressed_at is not None:
                if t - self._pressed_at > self.MAX_TAP:
                    self._clear_gesture()
                elif not down:
                    if self.clicks == 1:
                        self._clear_gesture()
                        return True
                    if self._released_at is not None:
                        self._clear_gesture()
                        return True
                    self._pressed_at = None
                    self._released_at = t
            elif t - self._released_at > self.MAX_GAP:
                self._clear_gesture()
            elif down:
                self._pressed_at = t

        if self._controller is None:
            for controller, down in self._previous.items():
                name, _ = controller
                if (down is True and previous.get(controller) is False and name not in occupied
                        and hands[name].get("grip") is False and valid_tip_ray(hands[name])):
                    self._controller = controller
                    self._pressed_at = t
                    break
        return False
