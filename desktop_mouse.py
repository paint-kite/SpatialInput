"""Explicit desktop mouse mode with fresh edges at each handoff."""

from math import dist, hypot
from time import monotonic

from controller_bindings import Bindings
from cursor_motion import Cursor
from motion_profile import MotionProfile
from stick_scroll import StickScroll, VerticalStickScroll
from wrist_scroll import WristScroll


# Touchpad level 3 matches the former level 5 (48 ms). Level 0 bypasses smoothing.
_TOUCHPAD_EXTRA_SMOOTHING_S = .028
_TOUCHPAD_SLOW_GAIN = .52


class DesktopMouse:
    """One Windows pointer. The first gripped hand owns its movement."""

    BUTTONS = (("right", "trigger", "left"), ("left", "trigger", "left"),
               ("right", "b", "right"), ("left", "b", "right"))

    def __init__(self, driver, *, scroll_mode="vertical",
                 steps_per_turn=24, invert_scroll=False, motion=MotionProfile(), bindings=Bindings()):
        self.driver = driver
        self.motion = motion
        self.cursor = None
        self.pressed = set()
        self._button_owners = {}
        self._anchor = None
        self._warn_after = 0.
        self.previous = {}
        if scroll_mode not in ("vertical", "circular"):
            raise ValueError("scroll_mode must be 'vertical' or 'circular'")
        self.scroll_mode = scroll_mode
        self.vertical_scroll = VerticalStickScroll()
        self.circular_scroll = StickScroll(steps_per_turn, invert_scroll)
        self.bindings = bindings
        self.swipe = WristScroll()
        self.last_time = None

    def set_bindings(self, bindings):
        if self.bindings != bindings:
            self.release()
            self.bindings = bindings

    def set_scroll_mode(self, mode):
        if mode not in ("vertical", "circular"):
            raise ValueError("scroll_mode must be 'vertical' or 'circular'")
        self.scroll_mode = mode
        self.swipe.reset()
        self.vertical_scroll.reset()
        self.circular_scroll.reset()

    def set_motion(self, profile):
        if self.motion.invert_y != profile.invert_y:
            self.release()
        elif self.cursor is not None:
            self.cursor.set_motion(profile)
        self.motion = profile

    def report_error(self, error):
        now = monotonic()
        if now >= self._warn_after:
            print(f"Mouse input unavailable: {error}. Check window permissions. "
                  "Touchpad mode retained.", flush=True)
            self._warn_after = now + 3

    def _up(self, name):
        first = self._button_owners.pop(name, None) is not None
        try:
            self.driver.button(name, False)
        except OSError as error:
            self.report_error(error)
            # Retry a rejected up once on the next frame. A permanently
            # blocked target must not freeze motion or queue a future click.
            if first:
                return
        self.pressed.discard(name)

    def release(self):
        self.swipe.reset()
        self.cursor = None
        self._anchor = None
        self.previous.clear()
        self.vertical_scroll.reset()
        self.circular_scroll.reset()
        self.last_time = None
        for name in tuple(self.pressed):
            self._up(name)

    def _scroll(self, t, stick, device):
        if self.scroll_mode == "vertical":
            steps = self.vertical_scroll.update(t, stick)
        else:
            steps = self.circular_scroll.update(t, stick, device)
        for direction in steps:
            self.driver.scroll(direction)

    def _scroll_inputs(self, t, hands):
        wheel = hands.get(self.bindings.wheel, {})
        swipe = hands.get(self.bindings.swipe, {})
        axis = wheel.get("stick")
        # A physical deflection always wins until the thumb lifts. Observe the
        # centred wheel even while touching so its first real step stays armed.
        busy = (self.pressed or any(s.get("grip") or s.get("trigger") or s.get("b")
                                    or s.get("shortcut_down") for s in hands.values())
                or any(hypot(*v) >= StickScroll.CENTER_RADIUS
                       for v in (axis, swipe.get("stick")) if v is not None))
        if busy or swipe.get("stick_touch") is None:
            self.swipe.reset()
        else:
            steps = self.swipe.update(
                t, swipe.get("pose"), swipe["stick_touch"], swipe["device"],
                invert=self.motion.invert_y ^ (self.bindings.direction == "reverse"),
                inertia=self.bindings.inertia == "on")
            for direction in steps:
                self.driver.scroll(direction)
        self._scroll(t, axis, wheel.get("device"))

    def update(self, t, heading, hands):
        if heading is None or not hands:
            self.release()
            return
        hands = self.bindings.motion(hands, pad=True)
        if self.last_time is not None and not 0 < t - self.last_time < 0.15:
            self.release()
        for name in self.pressed - self._button_owners.keys():
            self._up(name)
        self.last_time = t
        if self.cursor is None:
            bounds = self.driver.bounds()
            # Match the keyboard's wrist span across a single display, even on multi-monitor PCs.
            self.cursor = Cursor(bounds=bounds, motion=self.motion, primary_width=self.driver.primary_width(),
                                 extra_smoothing_s=_TOUCHPAD_EXTRA_SMOOTHING_S,
                                 slow_gain=_TOUCHPAD_SLOW_GAIN)
        cursor = self.cursor
        if cursor.owner is not None and (cursor.owner not in hands or
                cursor.devices[cursor.owner] != hands[cursor.owner]["device"]):
            self.release()
            return
        drag = self._button_owners.get("left")
        if drag:
            # The trigger owns the drag even while the wrist is repositioned.
            hand, control, device = drag
            sample = hands.get(hand)
            if (not sample or sample["device"] != device or sample.get("pose") is None
                    or sample.get("grip") is None or sample.get(control) is None):
                self.release()
                return
        actual = self.driver.position()
        if self._anchor is not None and self._anchor != actual:
            # An external pointer moved. Never warp it back to our press.
            self._anchor = None
        if not cursor.owner or (self._anchor is None and (round(cursor.x), round(cursor.y)) != actual):
            cursor.x, cursor.y = actual
        # Keep stick gestures separate from the practice panel's tuning controls.
        movement = {hand: dict(sample, stick=None) for hand, sample in hands.items()
                    if not drag or hand == drag[0] or not sample["grip"]}
        cursor.update(t, heading, movement, stabilize_trigger=not self.pressed or drag is not None)
        if cursor.status == "Tracking lost":
            self.release()
            return
        presses = []
        for hand, control, name in self.BUTTONS:
            if control == "b" and not self.bindings.pad_right.startswith(hand + "_"):
                continue
            sample = hands.get(hand)
            state = sample.get(control) if sample else None
            device = sample["device"] if sample else None
            old_device, old_state = self.previous.get((hand, control), (None, None))
            if (state and old_state is False and old_device == device and sample["grip"]
                    and (not drag or hand == drag[0])):
                presses.append((name, hand, control, device))
            self.previous[hand, control] = device, state
        releases = []
        for name, (hand, control, device) in self._button_owners.items():
            sample = hands.get(hand)
            if (not sample or sample["device"] != device or not sample.get(control)
                    or (control != "trigger" and not sample["grip"])):
                releases.append(name)

        # Keep sub-threshold motion in the virtual cursor, so even a slow,
        # deliberate drag can leave the press point. Ignore release-frame recoil.
        desired = round(cursor.x), round(cursor.y)
        slop = max(4, min(12, round(cursor.motion_width * .0035)))
        starting = presses and not self.pressed
        # A corrected press must reach the selected pixel before sending down,
        # even when the correction is smaller than the normal drag threshold.
        if self._anchor is not None or (starting and not cursor.click_corrected):
            if releases or dist(desired, actual) <= slop:
                desired = actual
                if releases:
                    cursor.x, cursor.y = actual
            else:
                self._anchor = None
        if cursor.owner and desired != actual:
            self.driver.move(*desired)
        for name in releases:
            self._up(name)
        if not self._button_owners:
            self._anchor = None
        if len(presses) > 1:
            presses.sort(key=lambda item: item[1] != cursor.owner)
        for name, hand, control, device in presses:
            if name in self.pressed:
                continue
            try:
                self.driver.button(name, True)
            except OSError as error:
                self.report_error(error)
                break
            if not self.pressed:
                self._anchor = desired
            if name == "left" and cursor.owner is not None and cursor.owner != hand:
                # Both hands were gripped. Never carry the other wrist's basis into a drag.
                cursor.begin_grip(hand)
            self.pressed.add(name)
            self._button_owners[name] = hand, control, device
        self._scroll_inputs(t, hands)

