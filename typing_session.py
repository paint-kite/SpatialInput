"""Choose a typing target without carrying input or consent across editors."""

from collections.abc import Hashable
from dataclasses import dataclass


VRCHAT_SCENE_APP = "steam.app.438100"
CHAT_HOLD_SECONDS = 0.55
_FOCUS_LOSS_SECONDS = 0.25


@dataclass(frozen=True)
class TypingTarget:
    kind: str
    focus: Hashable | None = None


class TypingSessions:
    def __init__(self, mode, hands):
        self.mode = mode
        self.hands = hands
        self.chat_open = False
        self._hold_seconds = CHAT_HOLD_SECONDS if len(hands) == 2 else 0.85
        self._pressed_at = None
        self._ready = False
        self._desktop_focus = None
        self._desktop_lost_at = None
        self._desktop_open = False
        self._manual_open = False
        self._reopen_focus = None
        self._right_close_armed = False
        self._right_close_started = None

    def update(self, timestamp, *, focus=None, desktop_click=None, desktop_blur=False,
               scene_key=None, buttons=None, enabled=True, solo_close=True, chat_hands=None):
        vrchat = self.mode in ("auto", "vrchat") and scene_key == VRCHAT_SCENE_APP
        if not vrchat:
            self.chat_open = False
        if vrchat and enabled:
            self._update_shortcut(timestamp, buttons or {}, chat_hands or self.hands)
            if solo_close:
                self._update_right_close(timestamp, buttons or {})
            else:
                self._reset_right_close()
        else:
            self._pressed_at = None
            self._ready = False
            self._reset_right_close()

        if self.mode in ("auto", "desktop"):
            self._update_desktop(timestamp, focus, desktop_click if enabled else None)
            if desktop_blur or self.chat_open:
                self.close_desktop()
        if not enabled:
            return None
        if self.mode == "practice":
            return TypingTarget("practice")
        if self.chat_open:
            return TypingTarget("vrchat")
        if focus is not None and self.desktop_open():
            return TypingTarget("desktop", focus)
        if self._manual_open:
            return TypingTarget("manual")
        return None

    def _update_desktop(self, timestamp, focus, clicked):
        if (self._desktop_lost_at is not None
                and timestamp - self._desktop_lost_at >= _FOCUS_LOSS_SECONDS):
            self._desktop_focus = None
            if not self._manual_open:
                self.close_desktop()
            self._desktop_lost_at = None
        if focus is None:
            if self._desktop_focus is not None and self._desktop_lost_at is None:
                self._desktop_lost_at = timestamp
            return
        self._desktop_lost_at = None
        if focus != self._desktop_focus:
            # A focus event identifies a possible target, never a request to type.
            if not self._manual_open:
                self.close_desktop()
            self._desktop_focus = focus
        if clicked == focus or self._reopen_focus == focus:
            self._reopen_focus = None
            self._desktop_open = True
            self._manual_open = False

    def desktop_open(self):
        return self._desktop_open

    def reopen_desktop(self, focus):
        # UIA can briefly lose the same editor during the mode change. Wait
        # for a positive confirmation within the existing focus-loss grace.
        if focus is None and not self.chat_open:
            self._reopen_focus = self._desktop_focus
        if focus is not None and focus == self._desktop_focus and not self.chat_open:
            self._desktop_open = True
            return TypingTarget("desktop", focus)
        return None

    def open_manual(self, focus):
        """An explicit shortcut may show the keyboard without an editor ticket."""
        if self.chat_open:
            return None
        if focus is not None:
            self._desktop_focus = focus
            self._desktop_lost_at = None
            self._desktop_open = True
            self._manual_open = False
            return TypingTarget("desktop", focus)
        self._desktop_open = False
        self._manual_open = True
        return TypingTarget("manual")

    def close_desktop(self):
        self._reopen_focus = None
        self._desktop_open = False
        self._manual_open = False

    def _update_shortcut(self, timestamp, buttons, chat_hands):
        states = tuple(buttons.get(hand) for hand in chat_hands)
        if None in states:
            self._pressed_at = None
            self._ready = False
        elif all(state is False for state in states):
            self._pressed_at = None
            self._ready = True
        elif not all(state is True for state in states):
            self._pressed_at = None
        elif self._ready:
            if self._pressed_at is None:
                self._pressed_at = timestamp
            elif timestamp - self._pressed_at >= self._hold_seconds:
                self.chat_open = not self.chat_open
                self._pressed_at = None
                self._ready = False

    def _reset_right_close(self):
        self._right_close_armed = False
        self._right_close_started = None

    def _update_right_close(self, timestamp, buttons):
        # Wait for release so either order of the two-stick chord wins.
        left, right = buttons.get("left"), buttons.get("right")
        if not self.chat_open or left is not False or right is None:
            self._reset_right_close()
        elif right is False:
            if (self._right_close_started is not None
                    and 0 < timestamp - self._right_close_started < self._hold_seconds):
                self.close_chat()
            self._right_close_armed = self.chat_open
            self._right_close_started = None
        elif self._right_close_armed:
            self._right_close_armed = False
            self._right_close_started = timestamp

    def close_chat(self):
        self.chat_open = False
