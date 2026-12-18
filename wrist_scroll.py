"""Turn fingertip-free wrist touch motion into discrete scroll steps."""

from math import exp, isfinite, radians

from wrist_motion import WristMotion, _basis


_DEAD_ZONE = radians(0.5)
_STEP_ANGLE = radians(2.0)
_MAX_GAP = 0.15
_INERTIA_TAU = 0.12
_MAX_INERTIA_TIME = 0.28
_MAX_INERTIA_STEPS = 4
_MIN_INERTIA_SPEED = radians(7.0)


class WristScroll:
    """Map wrist rotation to signed wheel steps with optional release inertia.

    Positive WristMotion vertical displacement returns +1, meaning wheel-up.
    """

    def __init__(self):
        self._motion = WristMotion()
        self.reset()

    def reset(self):
        self._motion.reset()
        self._armed = False
        self._touching = False
        self._time = None
        self._device = None
        self._anchor_set = False
        self._offset = 0.0
        self._remainder = 0.0
        self._velocity = 0.0
        self._inertia_time = 0.0
        self._inertia_steps = 0
        self._active = False

    @property
    def active(self):
        return self._active

    def update(self, t, pose, touching, device, *, invert=False, inertia=True):
        """Return signed scroll steps. Invalid input clears state and emits none."""
        if (type(touching) is not bool or device is None or pose is None
                or type(invert) is not bool or type(inertia) is not bool):
            self.reset()
            return []
        try:
            if not isfinite(t):
                self.reset()
                return []
        except (TypeError, ValueError, OverflowError):
            self.reset()
            return []

        if self._time is not None:
            dt = t - self._time
            try:
                valid_dt = isfinite(dt) and 0.0 < dt < _MAX_GAP
            except (TypeError, ValueError, OverflowError):
                valid_dt = False
            if not valid_dt:
                self.reset()
                return []
            if device != self._device:
                self.reset()
                return []
        else:
            dt = None
            self._device = device
        self._time = t

        if not touching:
            if _basis(pose) is None:
                self.reset()
                return []
            if self._touching:
                self._touching = False
                self._start_inertia(inertia)
                self._active = self._inertia_time > 0.0
                return []
            self._armed = True
            if self._inertia_time <= 0.0:
                self._active = False
                return []
            return self._advance_inertia(dt)

        # A held sensor at startup is ambiguous. Wait until a release is seen.
        if not self._armed:
            self._active = False
            self._motion.reset()
            return []

        if not self._touching:
            self._touching = True
            self._active = True
            self._motion.reset()
            if self._motion.update(pose) is None:
                self.reset()
                return []
            self._anchor_set = False
            self._offset = self._remainder = self._velocity = 0.0
            self._inertia_time = 0.0
            self._inertia_steps = 0
            return []

        delta = self._motion.update(pose)
        if delta is None:
            self.reset()
            return []
        dy = delta[1]
        if invert:
            dy = -dy
        if dt is None:
            return []
        speed = dy / dt
        # Ignore tiny opposite-sign jitter when deciding to reverse direction.
        if abs(dy) > radians(.045) and speed * self._velocity < 0.0:
            self._remainder = self._offset = self._velocity = 0.0
            self._anchor_set = False
        # A stationary wrist must also contribute to the release velocity.
        alpha = 1.0 - exp(-dt / 0.040)
        self._velocity += alpha * (speed - self._velocity)

        if not self._anchor_set:
            self._offset += dy
            if abs(self._offset) <= _DEAD_ZONE:
                return []
            self._anchor_set = True
            dy = self._offset - (1 if self._offset > 0 else -1) * _DEAD_ZONE
            self._offset = 0.0

        self._remainder += dy
        steps = int(abs(self._remainder) / _STEP_ANGLE)
        if steps:
            direction = 1 if self._remainder > 0 else -1
            self._remainder -= direction * steps * _STEP_ANGLE
            return [direction] * steps
        return []

    def _start_inertia(self, enabled):
        self._motion.reset()
        self._offset = self._remainder = 0.0
        if not enabled or not self._anchor_set or abs(self._velocity) < _MIN_INERTIA_SPEED:
            self._velocity = 0.0
            self._inertia_time = 0.0
        else:
            self._inertia_time = _MAX_INERTIA_TIME
            self._inertia_steps = 0

    def _advance_inertia(self, dt):
        if dt is None:
            self._active = False
            self._inertia_time = 0.0
            return []
        elapsed = min(dt, self._inertia_time)
        decay = exp(-elapsed / _INERTIA_TAU)
        distance = self._velocity * _INERTIA_TAU * (1.0 - decay)
        self._velocity *= decay
        self._inertia_time -= elapsed
        self._remainder += distance
        steps = int(abs(self._remainder) / _STEP_ANGLE)
        remaining_budget = _MAX_INERTIA_STEPS - self._inertia_steps
        steps = min(steps, remaining_budget)
        result = []
        if steps:
            direction = 1 if self._remainder > 0 else -1
            result = [direction] * steps
            self._remainder -= (1 if self._remainder > 0 else -1) * steps * _STEP_ANGLE
            self._inertia_steps += steps
        if (self._inertia_time <= 0.0 or self._inertia_steps >= _MAX_INERTIA_STEPS
                or abs(self._velocity) < _MIN_INERTIA_SPEED):
            self._inertia_time = 0.0
            self._velocity = 0.0
            self._active = False
        else:
            self._active = True
        return result
