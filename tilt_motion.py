"""Timestamp-aware wrist tilt recognition with motion-sensitive hysteresis.

Angles are in degrees.  The public direction convention matches the wheel
groups: forward is negative pitch and left is positive roll.
"""

from dataclasses import dataclass, field


_DIRECTIONS = {
    "forward": ("pitch", -1.0),
    "back": ("pitch", 1.0),
    "left": ("roll", 1.0),
    "right": ("roll", -1.0),
}

# Anatomical upward wrist extension/radial deviation ("back") has a smaller
# comfortable range than downward pitch or forearm pronation/supination roll.
_THRESHOLD_SCALE = {
    "forward": 1.0,
    "back": 0.85,
    "left": 1.0,
    "right": 1.0,
}


@dataclass
class MotionTilt:
    """Recognize four wrist tilts from ``update(timestamp, pitch, roll)``.

    Fast purposeful motion along a clear cardinal sector may enter at
    ``entry_fraction`` of that direction's threshold; oblique/slow motion
    waits for the full threshold with cross-axis margin.  A held tilt releases
    early after a clear retreat while moving inward.
    """

    threshold_deg: float
    velocity_filter_s: float = 0.05
    entry_fraction: float = 0.68
    release_fraction: float = 0.84
    retreat_fraction: float = 0.16
    current: str = field(default="neutral", init=False)

    def __post_init__(self):
        if self.threshold_deg <= 0:
            raise ValueError("threshold_deg must be positive")
        self._last_t = None
        self._last_pitch = None
        self._last_roll = None
        self._vp = 0.0
        self._vr = 0.0
        self._peak = 0.0
        self._inward_at = None

    def _component(self, direction, pitch, roll):
        axis, sign = _DIRECTIONS[direction]
        return (pitch if axis == "pitch" else roll) * sign

    def update(self, timestamp: float, pitch: float, roll: float) -> str:
        """Consume one sample and return neutral/forward/back/left/right."""
        now = float(timestamp)
        pitch, roll = float(pitch), float(roll)
        if self._last_t is None:
            self._vp = self._vr = 0.0
            self._inward_at = None
            self._last_t, self._last_pitch, self._last_roll = now, pitch, roll
        else:
            dt = now - self._last_t
            if dt < 0.0 or dt > 0.25:
                # Clock reset or tracking gap: never infer a velocity spike.
                self._vp = self._vr = 0.0
                self._inward_at = None
                self._last_t, self._last_pitch, self._last_roll = now, pitch, roll
            elif dt > 1e-5:
                raw_p = ((pitch - self._last_pitch + 180.0) % 360.0 - 180.0) / dt
                raw_r = ((roll - self._last_roll + 180.0) % 360.0 - 180.0) / dt
                alpha = dt / (self.velocity_filter_s + dt)
                self._vp += alpha * (raw_p - self._vp)
                self._vr += alpha * (raw_r - self._vr)
                self._last_t, self._last_pitch, self._last_roll = now, pitch, roll
            # When 0 <= dt <= 1e-5 (quantized duplicate tick), preserve filtered
            # velocity and reference sample so the next tick integrates true delta.

        thresholds = {
            name: self.threshold_deg * _THRESHOLD_SCALE[name] for name in _DIRECTIONS
        }
        norm = {
            name: self._component(name, pitch, roll) / thresholds[name]
            for name in _DIRECTIONS
        }
        v_norm = {
            name: self._component(name, self._vp, self._vr) / thresholds[name]
            for name in _DIRECTIONS
        }

        if self.current != "neutral":
            held = norm[self.current]
            self._peak = max(self._peak, held)
            fast_inward = max(1.8, 12.0 / thresholds[self.current])
            if v_norm[self.current] < -fast_inward:
                self._inward_at = now
            elif v_norm[self.current] > 0.15:
                self._inward_at = None

            intent = self._inward_at is not None and now - self._inward_at <= 0.18
            retreated = self._peak - held >= self.retreat_fraction
            near_neutral = max(norm.values()) <= self.release_fraction
            if held <= 0.52 or (intent and retreated and near_neutral):
                self.current = "neutral"
                self._peak = 0.0
                self._inward_at = None

        ranked = sorted(_DIRECTIONS, key=norm.__getitem__, reverse=True)
        dominant, runner_up = ranked[0], ranked[1]
        extent = norm[dominant]
        cross = max(0.0, norm[runner_up])
        fast_rate = max(1.8, 12.0 / thresholds[dominant])
        fast = v_norm[dominant] >= fast_rate

        if self.current == "neutral":
            cardinal_fast = (
                fast
                and extent >= self.entry_fraction
                and extent >= cross * 1.32
                and v_norm[dominant] >= max(0.0, v_norm[runner_up]) * 1.15
            )
            cardinal_full = extent >= 1.0 and (
                extent >= cross + 0.12 or (extent >= 1.35 and extent >= cross * 1.08)
            )
            if cardinal_full or cardinal_fast:
                self.current = dominant
                self._peak = extent
                self._inward_at = None
        elif dominant != self.current:
            held = norm[self.current]
            retreating_current = v_norm[self.current] < -0.5
            lead_margin = 0.08 if (fast and retreating_current) else 0.14
            clear_lead = extent >= held + lead_margin and extent >= cross * 1.08
            if clear_lead and (extent >= 1.0 or (fast and extent >= self.entry_fraction)):
                self.current = dominant
                self._peak = extent
                self._inward_at = None
        return self.current


