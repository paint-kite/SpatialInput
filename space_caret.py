"""A short space tap or a captured, one-handed caret gesture."""

from math import dist, radians

from wrist_motion import WristMotion


class SpaceCaret:
    DELAY = 0.36
    STEP_RADIANS = radians(1.6)

    def __init__(self):
        self.wrist = WristMotion()
        self.cancel()

    def cancel(self):
        self.hand = None
        self.active = False
        self.wrist.reset()

    def begin(self, hand, t, sample):
        self.cancel()
        self.hand, self.device = hand, sample["device"]
        self.start = self.last = t
        self.position = None
        self.residual = 0.0
        self.stick_dir = 0
        self.stick_ready = False

    def update(self, t, hands, heading):
        sample = hands.get(self.hand)
        if (not sample or not sample["grip"] or sample["device"] != self.device or sample["trigger"] is None
                or not 0 < t - self.last < 0.15 or heading is None):
            self.cancel()
            return []
        self.last = t
        if not sample["trigger"]:
            tap = t - self.start < self.DELAY
            self.cancel()
            return ["SPACE"] if tap else []
        stick = sample.get("stick")
        if stick and abs(stick[0]) < 0.3:
            self.stick_ready = True
        if t - self.start < self.DELAY:
            return []
        self.active = True
        pos = sample["position"]
        if self.position is not None and dist(pos, self.position) > 0.14:
            self.cancel()
            return []
        # Unfiltered horizontal rotation moves the caret independently of Y inversion.
        motion = self.wrist.update(sample.get("pose"))
        if motion is None:
            self.cancel()
            return []
        step = motion[0] / self.STEP_RADIANS
        self.position = pos
        x = stick[0] if stick and self.stick_ready else 0
        if abs(x) >= 0.55:
            direction = 1 if x > 0 else -1
            first = direction != self.stick_dir
            self.residual = 0.0
            if first or t >= self.repeat_at:
                self.repeat_at = t + (0.34 if first else 0.12)
                self.stick_dir = direction
                return ["RIGHT" if direction > 0 else "LEFT"]
            return []
        self.stick_dir = 0
        self.residual += step
        if abs(self.residual) < 0.82:
            return []
        direction = 1 if self.residual > 0 else -1
        count = int(abs(self.residual) + 0.18)
        self.residual -= direction * count
        return ["RIGHT" if direction > 0 else "LEFT"] * min(count, 2)
