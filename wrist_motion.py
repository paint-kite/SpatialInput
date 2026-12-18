"""Relative wrist motion in the controller frame at grip-down. Angles are radians."""

from math import atan2, cos, exp, hypot, isfinite, radians

from pointer_motion import _dot, _extract_pose


# A large single-frame rotation usually signals a tracking discontinuity.
_MIN_STEP_COS = cos(radians(60))
# The start-relative rotation vector changes branch at half a turn.
_MIN_ANCHOR_COS = cos(radians(165))
_M2_SLOW_SPEED = radians(4.0)
_M2_FAST_SPEED = radians(44.0)
_M2_SPEED_TAU = 0.018
_M2_DECEL_THRESHOLD = radians(12.0)
_M2_DECEL_REDUCTION = 0.24
_M2_DECEL_TAU = 0.12
_M2_SLOW_TAUS = (0., .012, .016, .020, .024, .028)
_M2_BASE_SLOW_GAIN = 0.66
_M2_FINE_GAIN = _M2_BASE_SLOW_GAIN - _M2_DECEL_REDUCTION

# Limits are in wrist space, independent of screen size and pointer gain.
TRIGGER_RADIUS = radians(1.05)
_PRESS_WINDOW = .060
_RELEASE_WINDOW = .035
_FINE_STEP = radians(.35)


def _filter_fraction(dt, tau):
    # Trapezoidal low-pass, capped so a long frame cannot overshoot.
    return min(1.0, dt / (tau + 0.5 * dt))


def _log(rows, min_cos):
    """Principal rotation vector from a proper rotation away from the pi branch."""
    a, b, c = rows
    cosine = (a[0] + b[1] + c[2] - 1.0) * 0.5
    if cosine < min_cos:
        return None
    x, y, z = (c[1] - b[2]) * 0.5, (a[2] - c[0]) * 0.5, (b[0] - a[1]) * 0.5
    sine = hypot(x, y, z)
    scale = atan2(sine, cosine) / sine if sine > 1e-10 else 1.0
    return x * scale, y * scale, z * scale


def _basis(pose):
    # SteamVR supplies device-to-standing 3x4 matrices. Reject invalid tracking
    # before normalizing the basis with the same helper as the pointer probe.
    if pose is None:
        return None
    try:
        if len(pose) != 3 or any(len(row) != 4 or not all(isfinite(x) for x in row)
                                  or abs(hypot(*row[:3]) - 1) > 0.03 for row in pose):
            return None
        if any(abs(_dot(pose[i], pose[j])) > 0.03 for i, j in ((0, 1), (0, 2), (1, 2))):
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    basis = _extract_pose(pose)
    return basis[0] if basis is not None else None


_IDENTITY = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))


class WristMotion:
    """One grip, one local frame. Report motion only, never an absolute cursor."""

    def __init__(self, *, extra_smoothing_s=0.0, slow_gain=_M2_BASE_SLOW_GAIN):
        self._extra_smoothing_s = extra_smoothing_s
        self.slow_gain = slow_gain
        self.reset()

    def reset(self):
        self.start = None
        self.last = _IDENTITY
        self.vector = (0., 0., 0.)
        self.velocity = (0., 0.)
        self.carry = (0., 0.)
        self._guard = None
        self.decel_reduction = 0.0

    @property
    def trigger_guard_active(self):
        return self._guard is not None

    def _recoil(self, previous, raw, dt, edge):
        length = hypot(*raw)
        if edge is True and length:
            # A squeeze during a continuous sweep should not stop the pointer.
            vx, vy = self.velocity
            if hypot(vx * dt - raw[0], vy * dt - raw[1]) <= .30 * length:
                self._guard = None
                return False
        if edge is not None:
            origin, remaining, last = previous, _PRESS_WINDOW if edge else _RELEASE_WINDOW, (0., 0.)
        else:
            origin, remaining, last = self._guard
            remaining -= dt
        # Give control back early for a large turn or two consistent small steps.
        # A single twitch followed by a stop or reversal stays inside the guard.
        offset = hypot(origin[1] - self.vector[1], self.vector[0] - origin[0])
        steady = (0 < length <= _FINE_STEP
                  and hypot(last[0] - raw[0], last[1] - raw[1]) <= .4 * length)
        if remaining <= 0 or offset > TRIGGER_RADIUS or steady:
            self._guard = None
            return False
        self._guard = origin, remaining, raw
        return True

    def update(self, pose, dt=None, filter_level=2, *, trigger_edge=None):
        cols = _basis(pose)
        if cols is None:
            self.reset()
            return None
        if self.start is None:
            self.start = cols
            if trigger_edge is True:
                self._guard = self.vector, _PRESS_WINDOW, (0., 0.)
            return 0., 0.

        # L = R_start.T @ R_current. Both snapshots share the same local axes.
        local = tuple(tuple(_dot(axis, col) for col in cols) for axis in self.start)
        # The trace of R_current @ R_last.T is enough to reject jumps.
        trace = sum(_dot(row, prev) for row, prev in zip(local, self.last))
        vector = _log(local, _MIN_ANCHOR_COS)
        if (trace - 1.0) * 0.5 < _MIN_STEP_COS or vector is None:
            self.reset()
            return None
        self.last = local
        previous = self.vector
        raw = (previous[1] - vector[1], vector[0] - previous[0])
        self.vector = vector
        if dt is None:
            return raw
        if not isfinite(dt) or dt <= 0.0 or dt >= 0.15:
            self.reset()
            self.start = cols
            return 0.0, 0.0
        if ((trigger_edge is not None or self._guard)
                and self._recoil(previous, raw, dt, trigger_edge)):
            # Pose history already advanced. Never replay recoil as filter carry.
            self.velocity = self.carry = (0., 0.)
            return 0., 0.
        # Integrate a long sample at roughly the normal 90 Hz filter cadence.
        # Preserve the measured displacement. Button edges and pose validation
        # above still run exactly once per real sample.
        if dt > 1 / 60 + 1e-6:
            count = round(dt * 90)
            step = raw[0] / count, raw[1] / count
            dx = dy = 0.
            for _ in range(count):
                x, y = self._filter_m2(step, dt / count, filter_level)
                dx += x
                dy += y
            return dx, dy
        return self._filter_m2(raw, dt, filter_level)

    def _filter_m2(self, raw, dt, filter_level):
        # Average the two filtered velocity vectors before taking their length
        # so alternating tracking noise doesn't drive the sensitivity curve.
        previous = self.velocity
        previous_speed = hypot(*previous)
        instant_speed = hypot(*raw) / dt
        alpha = _filter_fraction(dt, _M2_SPEED_TAU)
        self.velocity = tuple(v + alpha * (delta / dt - v) for v, delta in zip(previous, raw))
        speed = 0.5 * hypot(previous[0] + self.velocity[0], previous[1] + self.velocity[1])

        # Only braking after a quick turn should enter fine control.
        if (previous_speed >= _M2_DECEL_THRESHOLD
                and instant_speed < previous_speed * 0.45
                and instant_speed < _M2_DECEL_THRESHOLD):
            self.decel_reduction = max(0.0, self.slow_gain - _M2_FINE_GAIN)
        elif self.decel_reduction:
            self.decel_reduction *= exp(-dt / _M2_DECEL_TAU)
            if self.decel_reduction < 1e-4:
                self.decel_reduction = 0.0

        # Fast reversals can cancel in the average. Limit the fallback on
        # unusually short frames so tiny pose changes don't become flicks.
        instant = hypot(*raw) / max(dt, 0.5 * _M2_SPEED_TAU)
        speed = max(speed, instant - _M2_FAST_SPEED)
        t = min(1.0, max(0.0, (speed - _M2_SLOW_SPEED) / (_M2_FAST_SPEED - _M2_SLOW_SPEED)))
        blend = t * t * (3.0 - 2.0 * t)
        gain = 1.0 - (1.0 - self.slow_gain + self.decel_reduction) * (1.0 - blend)

        if filter_level == 0:
            pending = self.carry
            self.carry = (0., 0.)
            return tuple(gain * delta + carry for delta, carry in zip(raw, pending))

        # Track unsent displacement in radians. At full speed the delay is
        # zero, so all pending motion is delivered in the current frame.
        delay = (_M2_SLOW_TAUS[filter_level] + self._extra_smoothing_s) * (1.0 - blend)
        release = _filter_fraction(dt, delay)
        retain = gain * release * delay / dt
        pending = self.carry
        self.carry = tuple((1.0 - release) * c + retain * d for c, d in zip(pending, raw))
        if raw == (0., 0.) and hypot(*self.carry) < 1e-7:
            self.carry = (0., 0.)
        return tuple(d * gain + c - left for d, c, left in zip(raw, pending, self.carry))

