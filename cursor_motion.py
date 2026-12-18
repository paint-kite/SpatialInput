"""Grip-gated M2 wrist rotation. Screen coordinates are in pixels."""

from collections import deque
from math import dist, hypot, radians

from motion_profile import MotionProfile
from wrist_motion import TRIGGER_RADIUS, WristMotion


_HISTORY = .100
_KICK_WINDOW = .040
_MAX_AIM_GAP = .065
_MAX_HISTORY = 4 * _MAX_AIM_GAP
_MIN_DWELL = .030
_STILL_RADIUS = radians(.10)
_MIN_KICK = radians(.20)
_KICK_SPEED = radians(12.)


def _stable_point(history, t, angle, gain):
    """Choose a previously displayed position only after a quiet aim and a short kick."""
    if not history:
        return None
    # At 20–30 Hz the last pre-press sample may already contain the kick.
    # Include at least three real samples before it, never synthetic poses.
    settled = [s for s in history if s[0] <= t - _KICK_WINDOW and s[0] < history[-1][0]]
    recent = [s for s in settled if s[0] >= t - _HISTORY]
    settled = recent if len(recent) >= 3 else settled[-3:]
    if len(settled) < 3 or settled[-1][0] - settled[0][0] < _MIN_DWELL:
        return None
    when, origin, point = settled[-1]
    if any(dist(a, origin) > _STILL_RADIUS or dist(p, point) > gain * _STILL_RADIUS
           for _, a, p in settled):
        return None
    if dist(angle, origin) > TRIGGER_RADIUS:
        return None

    # A slow correction or a sweep across the target is not a trigger kick.
    peak = speed = 0.
    previous = origin
    for stamp, a, p in history:
        if stamp <= when:
            continue
        peak = max(peak, dist(a, origin))
        if peak > TRIGGER_RADIUS or dist(p, point) > gain * TRIGGER_RADIUS:
            return None
        speed = max(speed, dist(a, previous) / (stamp - when))
        when, previous = stamp, a
    return point if peak >= _MIN_KICK and speed >= _KICK_SPEED else None


class Cursor:
    def __init__(self, *, bounds=(40, 90, 760, 410),
                 motion=MotionProfile(), primary_width=None, extra_smoothing_s=0.0,
                 slow_gain=None):
        self.motion = motion
        wrist_options = {"extra_smoothing_s": extra_smoothing_s}
        if slow_gain is not None:
            wrist_options["slow_gain"] = slow_gain
        self.wrist = WristMotion(**wrist_options)
        self.bounds = bounds
        left, top, right, bottom = bounds
        self.motion_width = primary_width or right - left
        self.x, self.y = (left + right) / 2, (top + bottom) / 2
        self.previous_time = None
        self._aim = deque(maxlen=32)
        self.reset()

    def reset(self):
        self.clear_click_history()
        self.wrist.reset()
        self.owner = None
        self.previous = None
        self.devices = {}
        self.buttons = {}
        self.stick_ready = set()
        self.status = "Tracking lost"

    def clear_click_history(self):
        self._aim.clear()
        self.click_corrected = False

    def set_motion(self, profile):
        if self.motion.invert_y != profile.invert_y:
            self.reset()
        elif self.motion != profile:
            self.clear_click_history()
        self.motion = profile

    def begin_grip(self, hand):
        self.clear_click_history()
        self.owner = hand
        self.previous = None
        self.wrist.reset()

    def tune(self, hand, stick):
        if stick is None:
            self.stick_ready.discard(hand)
            return
        x, y = stick
        if hypot(x, y) < 0.32:
            self.stick_ready.add(hand)
        elif hand in self.stick_ready and max(abs(x), abs(y)) > 0.7:
            self.stick_ready.remove(hand)
            if abs(x) > abs(y):
                direction = 1 if x > 0 else -1
                self.set_motion(self.motion.tune(direction))

    def update(self, t, heading, hands, *, stabilize_trigger=False):
        """Return a trigger edge. Missing hands and inactive actions disarm grip."""
        if heading is None or not hands:
            self.reset()
            return False
        dt = None if self.previous_time is None else t - self.previous_time
        if dt is not None and not 0 < dt < 0.15:
            self.reset()
        self.previous_time = t
        self.click_corrected = False
        if self._aim and (not stabilize_trigger or t - self._aim[-1][0] > _MAX_AIM_GAP
                          or self._aim[-1][2] != (self.x, self.y)):
            # Do not pull an externally moved pointer back to an old target.
            self.clear_click_history()

        if self.owner and (self.owner not in hands or
                           hands[self.owner]["device"] != self.devices[self.owner]):
            self.reset()
        clicks = set()
        trigger_edge = None
        devices = {}
        buttons = {}
        for hand, sample in hands.items():
            device = sample["device"]
            devices[hand] = device
            grip, trigger = sample["grip"], sample["trigger"]
            buttons[hand] = grip, trigger
            if self.devices.get(hand) != device:
                self.stick_ready.discard(hand)
                continue
            old_grip, old_trigger = self.buttons[hand]
            if grip and not old_grip and self.owner is None:
                self.begin_grip(hand)
            if trigger and old_trigger is False:
                clicks.add(hand)
            if (stabilize_trigger and hand == self.owner and trigger is not None
                    and old_trigger is not None and old_trigger != trigger):
                trigger_edge = trigger
            self.tune(hand, sample["stick"])
        self.devices, self.buttons = devices, buttons

        if self.owner and not hands[self.owner]["grip"]:
            self.clear_click_history()
            self.owner = None
            self.previous = None
            self.wrist.reset()
        if self.owner is None:
            self.status = "Release grip" if any(g for g, _ in buttons.values()) else "Ready"
            return bool(clicks)

        self.status = self.owner.title()
        hand = hands[self.owner]
        position = hand["position"]
        if self.previous is not None and dist(position, self.previous) > 0.14:
            self.reset()
            return False
        step = self.wrist.update(hand.get("pose"), dt=dt, filter_level=self.motion.filter_level,
                                 trigger_edge=trigger_edge)
        if step is None:
            self.reset()
            return False
        self.previous = position
        dx, dy = step
        # Apply the display convention once, after the shared two-axis filter.
        if self.motion.invert_y:
            dy = -dy
        gain = self.motion_width / radians(self.motion.degrees)
        left, top, edge, bottom = self.bounds
        self.x = min(edge, max(left, self.x + gain * dx))
        self.y = min(bottom, max(top, self.y + gain * dy))
        if stabilize_trigger:
            while self._aim and t - self._aim[0][0] > _MAX_HISTORY:
                self._aim.popleft()
            angle = self.wrist.vector[:2]
            if trigger_edge is True and self.wrist.trigger_guard_active:
                point = _stable_point(self._aim, t, angle, gain)
                if point is not None:
                    self.x, self.y = point
                    self.click_corrected = True
            if hand["trigger"] is False:
                self._aim.append((t, angle, (self.x, self.y)))
            else:
                self._aim.clear()
        return self.owner in clicks
