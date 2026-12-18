"""Map right-stick motion to discrete desktop scroll steps."""

from math import atan2, hypot, pi


class StickScroll:
    """Accumulate signed angle while the stick is outside its dead zone."""

    CENTER_RADIUS = 0.30
    MAX_GAP = 0.15
    MAX_ANGULAR_SPEED = 32.0

    def __init__(self, steps_per_turn=24, invert=False):
        if steps_per_turn <= 0:
            raise ValueError("steps_per_turn must be positive")
        self.steps_per_turn = steps_per_turn
        self.invert = bool(invert)
        self.reset()

    def reset(self):
        self.angle = None
        self.time = None
        self.device = None
        self.remainder = 0.0

    def update(self, t, stick, device=None):
        if stick is None:
            self.reset()
            return []
        x, y = stick
        if hypot(x, y) < self.CENTER_RADIUS:
            self.reset()
            return []
        angle = atan2(y, x)
        if self.time is None or (device is not None and self.device != device):
            self._baseline(t, angle, device)
            return []

        dt = t - self.time
        if dt <= 0 or dt > self.MAX_GAP:
            self._baseline(t, angle, device)
            return []

        delta = (angle - self.angle + pi) % (2 * pi) - pi
        # Samples can arrive in bursts. Tolerate a small step even on short
        # frames, but never interpret a jump across the center as a half-turn.
        if abs(delta) > min(pi / 2, max(0.35, dt * self.MAX_ANGULAR_SPEED)):
            self._baseline(t, angle, device)
            return []

        self.angle, self.time, self.device = angle, t, device
        # Positive angle motion is counterclockwise and scrolls up.
        amount = delta * self.steps_per_turn / (2 * pi)
        if self.invert:
            amount = -amount
        self.remainder += amount
        steps = int(abs(self.remainder) + 1e-9)
        if steps:
            direction = 1 if self.remainder > 0 else -1
            self.remainder -= direction * steps
            return [direction] * steps
        return []

    def _baseline(self, t, angle, device):
        self.angle, self.time, self.device = angle, t, device
        self.remainder = 0.0


class VerticalStickScroll:
    """Preserve the existing stepped vertical-stick scroll behavior."""

    def __init__(self):
        self.direction = None
        self.next_scroll = 0

    def reset(self):
        self.direction = None
        self.next_scroll = 0

    def update(self, t, stick):
        if not stick:
            self.reset()
            return []
        x, y = stick
        if abs(y) < 0.32:
            self.direction = 0
            return []
        if self.direction is not None and abs(y) > max(0.65, abs(x)):
            direction = 1 if y > 0 else -1
            if direction != self.direction or t >= self.next_scroll:
                self.next_scroll = t + (0.36 if direction != self.direction else 0.095)
                self.direction = direction
                return [direction]
        return []
