"""Per-hand hit testing and motion, separate from key semantics and drawing."""

from dataclasses import dataclass, replace

from cursor_motion import Cursor
from keyboard_feedback import KeyFeedback, available
from keyboard_layout import (BIND_PAGES, DEFAULT, EXTRA_KEYS, FIELD_RECT, MENU_X, PANEL_TOP, SCALE,
                             SETTING_ROWS, SIDE_RECT, SIDE_X, SIZE, SLIDER_FIELDS, STRIP, WIDTH, slider_value)
from keyboard_menu import OptionMenu
from keyboard_model import IME_NUMBERS, KeyboardModel
from keyboard_position import Placement
from key_repeat import KeyRepeat
from space_caret import SpaceCaret
from spatial_input import InputFrame, motion_samples


def _area(left, top, right, bottom):
    return ((left - SIZE[0]/2)*SCALE, (SIZE[1]/2 - bottom)*SCALE,
            (right - SIZE[0]/2)*SCALE, (SIZE[1]/2 - top)*SCALE)


def _strip_token(token):
    return token in STRIP or (isinstance(token, str) and token.startswith("PICK") and token[4:].isdigit()
                              and 0 <= int(token[4:]) <= 8)


@dataclass
class FilterDrag:
    token: str
    hand: str
    device: int | str
    ray: bool
    last: float


class DualInput:
    def __init__(self, settings, preferences=None, theme=DEFAULT):
        self.model = KeyboardModel(preferences)
        self.theme = theme
        self.settings = settings
        self.placement = Placement(WIDTH, SIZE[1] * SCALE)
        self.space = SpaceCaret()
        self._stream = None
        self.cursors = {}
        self.feedback = KeyFeedback()
        self.key_repeat = KeyRepeat()
        self._hand_prediction = {}
        self._repeat_context = None
        self._ray_buttons = {}
        self.filter_drag = self._slider_preview = None
        self.desktop_switch = None
        self.side = None
        self.menu = None
        self.change_layout()

    def change_layout(self):
        self.layout = self.theme.layouts[self.model.prefs.layout]
        self.feedback.clear()
        self.predicted = ()
        self._hand_prediction.clear()
        self.displayed = self.model.compose
        for hand, home in self.layout.home.items():
            if hand not in self.cursors:
                cursor = Cursor(bounds=self.layout.bounds, motion=self.settings.motion)
                cursor.x, cursor.y = self.layout.center(home)
                self.cursors[hand] = cursor
        self.set_side(self.side)

    def cancel_gestures(self):
        """Discard deferred taps without releasing a held grip or rearming triggers."""
        self.filter_drag = self._slider_preview = None
        self.space.cancel()
        self.placement.cancel()
        self.key_repeat.cancel()

    def update_prediction(self, mode, draft):
        letters = () if self.space.active else self.model.prediction_letters(mode, draft)
        self.predicted = self.layout.prediction_keys(letters) if letters else ()

    def _sync_prediction(self, hand, cursor):
        if self._hand_prediction.get(hand, ()) == self.predicted:
            return
        self._hand_prediction[hand] = self.predicted
        # Compare haptics against the same target map at the previous wrist position.
        previous = self.feedback.hovered.get(hand)
        if previous and previous.letter:
            key = self.layout.hit_key(cursor.x, cursor.y, predicted=self.predicted)
            if key is not None:
                self.feedback.hovered[hand] = key

    def set_side(self, side):
        if side not in (None, "settings", "keys", *BIND_PAGES):
            raise ValueError("Unknown keyboard side panel")
        self.side = side
        self.desktop_switch = None
        self.set_menu(None)

    def set_menu(self, row):
        self.cancel_gestures()
        previous = self.menu
        self.menu = (OptionMenu.open(row, self.theme, self.model.prefs, self.settings.motion)
                     if row else None)
        for hand, key in tuple(self.feedback.hovered.items()):
            if key.rect[0] >= SIDE_RECT[0]:
                del self.feedback.hovered[hand]
        areas = [_area(*FIELD_RECT), _area(*EXTRA_KEYS.rect)]
        left, top, _, bottom = self.layout.bounds
        right = EXTRA_KEYS.rect[2] - 4
        if self.side:
            areas.append(_area(*SIDE_RECT))
            right = SIDE_RECT[2] - 20
            bottom = max(bottom, SIZE[1] - 21)
        if self.menu:
            areas.append(_area(*self.menu.rect))
            right = self.menu.rect[2] - 18
        self.placement.extra_areas = tuple(areas)
        for cursor in self.cursors.values():
            cursor.clear_click_history()
            # Only extend reach. Changing motion_width would also change the gain.
            cursor.bounds = left, top, right, bottom
            if not self.side and cursor.x >= SIDE_RECT[0]:
                cursor.x = self.layout.bounds[2]
            elif previous and cursor.x >= MENU_X:
                cursor.x, cursor.y = self.layout.center(previous.row)
            cursor.x = min(right, max(left, cursor.x))
            cursor.y = min(bottom, max(top, cursor.y))
            self._limit_side(cursor)

    def _limit_side(self, cursor):
        if self.side:
            if cursor.x >= SIDE_X:
                cursor.y = max(PANEL_TOP + 18, cursor.y)
        elif not EXTRA_KEYS.rect[1] <= cursor.y <= EXTRA_KEYS.rect[3]:
            cursor.x = min(self.layout.bounds[2], cursor.x)

    def set_motion(self, profile):
        # Keep the two reticles, editor, modifiers and world anchor in place.
        self.cancel_gestures()
        if self.settings.motion.invert_y != profile.invert_y:
            self.feedback.clear()
        self.settings.set_motion(profile)
        for cursor in self.cursors.values():
            cursor.set_motion(profile)

    @property
    def panel_motion(self):
        """Preview the setting without changing wrist response or saving mid-drag."""
        motion = self.settings.motion
        if self._slider_preview is None:
            return motion
        token, value = self._slider_preview
        return replace(motion, **{SLIDER_FIELDS[token]: value})

    def _slide_filter(self, t, heading, hands, controller):
        drag = self.filter_drag
        sample = hands.get(drag.hand)
        cursor = self.cursors[drag.hand]
        key = self.layout.settings[drag.token]
        down = None
        if (heading is not None and 0 < t - drag.last < .15 and sample is not None
                and sample["device"] == drag.device and self.side == "settings"):
            if drag.ray:
                # Retain capture beyond the endpoints, including past the panel edge.
                hit = self.placement.hit(sample, clip=False)
                if hit:
                    down = sample.get("ray_trigger", sample["trigger"])
                    x = SIZE[0]/2 + hit[0]/SCALE
            elif cursor.owner == drag.hand or (sample["trigger"] is False and sample["grip"] is False):
                down, x = sample["trigger"], cursor.x
        if down is None:
            self.filter_drag = self._slider_preview = None
            self.feedback.clear()
            return []
        self.feedback.update(t, {drag.hand: key}, set(), controller=controller)
        if not down:
            # Use the last held point, ignoring any release-frame recoil.
            self.filter_drag = None
            return [drag.token]
        drag.last = t
        self._slider_preview = key.token, slider_value(key, x)
        return []

    def pause_input(self):
        """Cancel pending gestures without changing the panel or editor."""
        self.cancel_gestures()
        self._hand_prediction.clear()
        self._ray_buttons.clear()
        self.feedback.clear()
        for cursor in self.cursors.values():
            cursor.reset()

    def reset(self):
        self.pause_input()
        self.model.reset()
        self.predicted = ()
        self.displayed = self.model.compose
        for hand, cursor in self.cursors.items():
            if cursor.x >= SIDE_X or self.layout.tool_at(cursor.x, cursor.y, self.side):
                cursor.x, cursor.y = self.layout.center(self.layout.home[hand])
        if self.side:
            self.set_side(None)

    def consume(self, frame: InputFrame, board, *, controller_samples=None, mode="desktop"):
        """Consume exactly one selected interaction method per keyboard frame."""
        methods = {h.method for h in frame.hands}
        if frame.head is None or len(methods) != 1:
            self.pause_input()
            return []
        method = next(iter(methods))
        stream = frame.epoch, method
        if stream != self._stream:
            self.pause_input()
            if self._stream is not None and self._stream[0] != frame.epoch:
                board.anchor = None
            self._stream = stream
        samples = controller_samples if method == "controller" and controller_samples is not None else motion_samples(frame)
        return self.frame(frame.t, frame.head, samples, board, mode=mode)

    def frame(self, t, head, hands, board, *, mode="desktop"):
        if board.anchor is None:
            self.placement.pin(head)
        if self.displayed != self.model.compose:
            # A ray tap is resolved on release. Never select a replacement page.
            ime_changed = self.displayed.system != self.model.compose.system
            for hold in self.placement.holds.values():
                if _strip_token(hold.token) or (ime_changed and (
                        hold.token in IME_NUMBERS or hold.token in ("SPACE", "ENTER"))):
                    hold.token = None
            self.displayed = self.model.compose
        dragging = self.placement.drag is not None
        # The free ray and reticle can use different physical buttons.
        rays = {hand: dict(h, trigger=h["ray_trigger"]) if "ray_trigger" in h else h
                for hand, h in hands.items()}
        taps = self.placement.update(t, head, rays)
        if self.placement.pose != board.anchor:
            board.pin(self.placement.pose)
        if dragging or self.placement.drag:
            self.key_repeat.cancel()
            self.space.cancel()
            self.feedback.clear()
            for cursor in self.cursors.values():
                cursor.reset()
            return []
        return self.sample(t, board.heading, hands, taps, mode=mode)

    def sample(self, t, heading, hands, taps, *, mode="desktop"):
        if heading is None or not hands:
            self.key_repeat.cancel()
        if not self.filter_drag:
            self._slider_preview = None
        start_filter = None
        selected, hovered = {}, {}
        pressed = set()
        held_keys = {}
        choices = self.model.compose
        system = choices.system
        repeat_context = mode, self.model.prefs.layout
        if self._repeat_context is not None and repeat_context != self._repeat_context:
            self.key_repeat.cancel()
        self._repeat_context = repeat_context
        system_count = len(choices.visible) if system is not None else None
        composing = system is not None or bool(choices.pairs)
        owner = self.space.hand
        captured = self.space.active
        if composing:
            self.space.cancel()
        moves = self.space.update(t, hands, heading) if self.space.hand else []
        controller = self._stream is None or self._stream[1] == "controller"
        for hand, cursor in self.cursors.items():
            cursor.set_motion(self.settings.motion)
            sample = {hand: hands[hand]} if hand in hands else {}
            previous_ray = self._ray_buttons.pop(hand, None)
            if sample and "ray_trigger" in hands[hand]:
                self._ray_buttons[hand] = hands[hand]["device"], hands[hand]["ray_trigger"], t
            # A spelling change must not interrupt this hand's held edge press.
            if sample and (hand not in self.key_repeat.holds or not hands[hand]["trigger"]):
                self._sync_prediction(hand, cursor)
            if owner == hand and sample:
                # Keep tracking edges and wrist reference without moving the reticle
                # or tuning the keyboard while the stick controls the caret.
                position = cursor.x, cursor.y
                cursor.update(t, heading, {hand: dict(sample[hand], stick=None)})
                cursor.x, cursor.y = position
                if not self.space.hand:
                    cursor.wrist.reset()
                elif not self.space.active:
                    hovered[hand] = self.layout.keys["SPACE"]
                continue
            clicked = cursor.update(t, heading, sample, stabilize_trigger=controller)
            if captured or self.space.active:
                continue
            self._limit_side(cursor)
            self.settings.motion = cursor.motion
            if self.filter_drag:
                continue
            token = taps.get(hand)
            key = None
            if sample and not hands[hand]["grip"] and self.placement.pose is not None:
                # A free trigger can drag the surface or tap a ray control.
                # The parked reticle never supplies a key for this gesture.
                hit = self.placement.hit(hands[hand])
                if hit:
                    x, y = SIZE[0]/2 + hit[0]/SCALE, SIZE[1]/2 - hit[1]/SCALE
                    key = self.layout.hit_key(x, y, self.side, system_count, mode, tools_only=True, menu=self.menu)
                    ray_press = clicked
                    if hand in self._ray_buttons:
                        device, down, _ = self._ray_buttons[hand]
                        ray_press = (down and previous_ray is not None and previous_ray[:2] == (device, False)
                                     and 0 < t - previous_ray[2] < .15)
                    if ray_press:
                        if key and key.token in SLIDER_FIELDS:
                            start_filter = key.token, hand, True, x
                        else:
                            self.placement.press(hand, hands[hand], t, key.token if key else None)
            elif sample and hands[hand]["grip"] and (cursor.owner == hand or clicked):
                key = self.layout.hit_key(cursor.x, cursor.y, self.side, system_count, mode,
                                          predicted=self._hand_prediction.get(hand, ()), menu=self.menu)
            if key and available(key.token, choices, mode, self.settings.motion):
                hovered[hand] = key
                if (hands[hand]["grip"] and hands[hand]["trigger"] and key.token != "SPACE"):
                    held_keys[hand] = (hands[hand]["device"], key.token, clicked)
            if clicked and hands[hand]["grip"] and key:
                if key.token in SLIDER_FIELDS:
                    start_filter = key.token, hand, False, cursor.x
                elif key.token == "SPACE" and not composing:
                    if not self.space.hand:
                        self.space.begin(hand, t, hands[hand])
                        pressed.add(hand)
                else:
                    token = key.token
            if token is not None:
                selected[hand] = token
        if self.filter_drag:
            return self._slide_filter(t, heading, hands, controller)
        if start_filter:
            token, hand, ray, x = start_filter
            self.set_menu(None)
            key = self.layout.settings[token]
            self.filter_drag = FilterDrag(token, hand, hands[hand]["device"], ray, t)
            self._slider_preview = key.token, slider_value(key, x)
            self.feedback.update(t, {hand: key}, {hand}, controller=controller)
            return []
        if captured or self.space.active:
            self.key_repeat.cancel()
            self.feedback.clear()
            return moves
        if selected and self.space.hand:
            # Rolling a quick space into the next letter must preserve typing order.
            self.space.cancel()
            moves = ["SPACE"]
        repeats = self.key_repeat.update(t, held_keys, system_active=system is not None)
        tokens = self._resolve(moves + list(selected.values()) + [token for _, token in repeats])
        pressed.update(h for h, key in selected.items() if key in tokens
                       and available(key, choices, mode, self.settings.motion))
        self.feedback.update(t, hovered, pressed, controller=controller)
        return tokens

    def _resolve(self, selected):
        if not selected:
            return []
        for button in ("HIDE", "MORE", "EXTRA_KEYS"):
            if button in selected:
                return [button]
        for button in selected:
            if button.startswith(("BIND_", "OPTION_")) or button in (*SETTING_ROWS, "MODE_ACTION"):
                return [button]
        choices = self.model.compose
        system = choices.system
        if selected.count("ENTER") > 1:
            selected = [key for key in selected if key != "ENTER"] + ["ENTER"]
        # Resolve at most one choice from the page visible at trigger time.
        for token in selected:
            if _strip_token(token) and available(token, choices, None):
                if "IME" not in selected:
                    return [t for t in selected if t in ("SHIFT", "CASE")] + [token]
        selected = [token for token in selected if not _strip_token(token)]
        if len(selected) >= 2 and (system is not None or choices.pairs):
            # Two confirmations must not turn the second trigger into a chat Enter.
            confirm = ("SPACE", "ENTER")
            if not self.model.shift:
                confirm += tuple(IME_NUMBERS)
            confirmations = [token for token in selected if token in confirm]
            if len(confirmations) > 1:
                priority = {"SPACE": 1, "ENTER": 2}
                selected = [key for key in selected if key not in confirm]
                selected.append(min(confirmations, key=lambda token: priority.get(token, 0)))
        # A simultaneous case change applies to the other hand's letter.
        # Submit comes last so the final letter enters the same draft.
        selected.sort(key=lambda token: {"CASE": -1, "SHIFT": -1, "ENTER": 1}.get(token, 0))
        return selected


