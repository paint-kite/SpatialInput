"""Explicit game/desktop focus and SteamVR input ownership."""

from math import hypot, isfinite

from controller_bindings import Bindings
from focus_gesture import BlankDoubleClick
from typing_session import CHAT_HOLD_SECONDS, TypingSessions, VRCHAT_SCENE_APP


ACTIVE_PRIORITY = 0x01000000


class StickHandoff:
    """Leave axes visible to the game through the end of any movement it saw."""

    CENTER = .12
    SETTLE = .060

    def __init__(self):
        self.pending = {}
        self.last_sample = None

    def ready(self, t, hands, *, captured):
        if captured:
            # Once exclusive, stick motion belongs to the keyboard or scroll wheel.
            self.pending.clear()
            return True
        continuous = self.last_sample is not None and 0 < t - self.last_sample < .15
        self.last_sample = t
        for side in self.pending.keys() | hands.keys():
            hand = hands.get(side)
            device, since, last_valid = self.pending.get(side, (None, None, None))
            if hand and hand["device"] != device:
                self.pending.pop(side, None)
                device, since, last_valid = hand["device"], None, None
            stick = hand.get("stick") if hand else None
            radius = hypot(*stick) if stick is not None else None
            if radius is None or not isfinite(radius):
                # A short gap breaks the neutral streak. Retire unavailable axes
                # separately from grip tracking as stick bindings are optional.
                if last_valid is not None:
                    if t - last_valid >= .3:
                        del self.pending[side]
                    else:
                        self.pending[side] = device, None, last_valid
            elif radius > self.CENTER:
                self.pending[side] = device, None, t
            elif last_valid is not None:
                if since is None or not continuous:
                    since = t
                if t - since >= self.SETTLE:
                    del self.pending[side]
                else:
                    self.pending[side] = device, since, t
        return not self.pending


def set_priority(source, *, keyboard, shortcuts, touchpad=False, commit=False):
    source.action_sets[0].nPriority = ACTIVE_PRIORITY if keyboard else 0
    source.action_sets[1].nPriority = ACTIVE_PRIORITY if shortcuts else 0
    if getattr(source, "touchpad_enabled", False):
        source.touchpad_active = touchpad
        source.action_sets[2].nPriority = ACTIVE_PRIORITY if touchpad and keyboard else 0
    if commit:
        source.update_actions()


class _ShortcutTap:
    """Only a solo, uninterrupted short press can show or hide the keyboard."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.ready = {}
        self.press = None

    def update(self, t, states, hands, taps, limit):
        down = [key for key, state in states.items() if state]
        if len(down) > 1:
            self.reset()
            return False
        tapped = False
        if self.press:
            key, device, start = self.press
            sample = hands.get(key.partition("_")[0])
            if (not sample or sample.get("device") != device or states.get(key) is None
                    or key not in taps or t - start >= limit or (down and key not in down)):
                self.reset()
            elif not down:
                self.press = None
                tapped = t > start
        elif down:
            key = down[0]
            device = hands[key.partition("_")[0]].get("device")
            if key in taps and key in self.ready and self.ready[key] == device:
                self.press = key, device, t
            self.ready.clear()
        if not down:
            self.ready = {key: hands[key.partition("_")[0]].get("device")
                          for key, state in states.items() if state is False}
        return tapped


class InputRouter:
    """Coordinate focus, shortcut edges and exclusive keyboard/mouse ownership."""

    def __init__(self, mode, hands, desktop, mouse, bindings=Bindings()):
        self.sessions = TypingSessions(mode, hands)
        self.desktop = desktop
        self.mouse = mouse
        self.bindings = bindings
        self.shortcut = _ShortcutTap()
        self.owner = None
        self.practice_hidden = False
        self.was_unavailable = False
        self.has_focus = False
        self._ray_triggers = {}
        self._sample_at = None
        self.double_click = BlankDoubleClick(bindings.game_clicks)
        self.last_error = None
        self.disarm()

    def disarm(self):
        self.armed = False
        self.shortcut.reset()

    def set_bindings(self, bindings):
        if self.bindings != bindings:
            self.bindings = bindings
            self.disarm()
            self.double_click.clicks = bindings.game_clicks
            self.reset_rays()

    @property
    def mouse_enabled(self):
        return self.owner is not None

    def reset_rays(self):
        self.double_click.reset()
        self._ray_triggers.clear()
        self._sample_at = None

    def stop_mouse(self):
        self.mouse.release()
        self.owner = None
        self.sessions.close_desktop()
        if self.desktop:
            self.desktop.discard_pending(cancel_click=True, reset_pointer=True)
        self.reset_rays()
        self.disarm()

    def enter_mouse(self, owner=None):
        self.mouse.release()
        self.double_click.reset()
        self.desktop.discard_pending(cancel_click=True)
        self.sessions.close_desktop()
        self.owner = owner or self.owner or "independent"
        self.disarm()

    def ray_action(self, t, hands, *, native, panels, unavailable, busy):
        """Only a new press on a live hit may acquire focus, never hover alone."""
        if unavailable:
            self.reset_rays()
            return None
        if self._sample_at is None or not 0 < t - self._sample_at < BlankDoubleClick.FRAME_GAP:
            self.reset_rays()
        self._sample_at = t
        triggers = {(hand, sample["device"]): sample.get("trigger")
                    for hand, sample in hands.items() if sample.get("device") is not None}
        pressed = [hand for (hand, device), down in triggers.items()
                   if down is True and self._ray_triggers.get((hand, device)) is False]
        self._ray_triggers = triggers
        busy = busy or bool(self.mouse.pressed)
        if not busy and not self.sessions.chat_open:
            for hand in pressed:
                source = native.source_for(hand)
                if source:
                    self.double_click.reset()
                    return source
                if hand in panels and panels[hand].key is not None:
                    self.double_click.reset()
                    return "panel"
        if self.mouse_enabled or self.sessions.chat_open:
            if self.double_click.update(t, hands, occupied=panels, blocked=busy or native.paused):
                return "game"
        return None

    def close(self, target):
        self.double_click.reset()
        if target.kind == "desktop":
            self.desktop.discard_pending(cancel_click=True)
            self.sessions.close_desktop()
        elif target.kind == "manual":
            self.sessions.close_desktop()
        elif target.kind == "vrchat":
            self.sessions.close_chat()
        else:
            self.practice_hidden = True
        self.disarm()

    def _focus(self, unavailable, ray_press):
        desktop = self.desktop
        if desktop is None:
            return None, None, False
        focus = desktop.focus()
        if unavailable:
            if not self.was_unavailable:
                desktop.discard_pending(cancel_click=True, reset_pointer=True)
            click, away = None, False
        else:
            click, away = desktop.pointer_click(focus, ray_press=ray_press)
        self.was_unavailable = unavailable
        if desktop.error != self.last_error:
            self.last_error = desktop.error
            if self.last_error:
                print(self.last_error, flush=True)
        if away:
            desktop.discard_pending()
        return focus, click, away

    def update(self, t, target, scene, buttons, hands, unavailable, blocked, *,
               desktop_available=True, ray_press=False, desktop_source=None):
        sessions, mouse = self.sessions, self.mouse
        bindings = self.bindings
        states = bindings.shortcuts(hands, buttons)
        manual_shortcut = desktop_source is not None and not unavailable and target is None
        if blocked and not manual_shortcut:
            self.disarm()
            self.mouse.release()
        elif bindings.chat != "stick" and states.get("left_stick") and states.get("right_stick"):
            # A two-stick chord must not turn into a solo hold as one hand releases.
            self.disarm()
        elif not any(states.values()):
            self.armed = True
        chat_hands = bindings.chat_hands
        chord = ({side: states.get(side + "_stick") for side in chat_hands}
                 if self.armed and not (blocked and manual_shortcut) else {})
        tapped = False
        if self.armed and (desktop_available or sessions.chat_open or manual_shortcut):
            if not target:
                taps = {bindings.show}
            elif bindings.hide != "default":
                taps = {bindings.hide}
            else:
                taps = {"right_stick"}
                if (target.kind == "desktop" and not all(hands.get(s, {}).get("grip") for s in sessions.hands)):
                    taps.add("left_stick")
            chat_available = scene == VRCHAT_SCENE_APP and sessions.mode in ("auto", "vrchat")
            limit = CHAT_HOLD_SECONDS if chat_available else .7
            tapped = self.shortcut.update(t, states, hands, taps, limit)
        else:
            self.shortcut.reset()
        if desktop_available or (tapped and manual_shortcut):
            focus, click, away = self._focus(unavailable, ray_press)
        else:
            focus, click, away = None, None, False
            self.was_unavailable = False
        self.has_focus = focus is not None
        was_chat_open = sessions.chat_open
        active = sessions.update(t, focus=focus, desktop_click=click, desktop_blur=away,
                                 scene_key=scene, buttons=chord, enabled=not unavailable, solo_close=False,
                                 chat_hands=chat_hands)
        if sessions.chat_open != was_chat_open:
            # The hold owns the button through release, even if it shares a tap binding.
            self.disarm()
            tapped = False
        if sessions.mode == "practice":
            if tapped:
                self.practice_hidden = not self.practice_hidden
            if self.practice_hidden:
                active = None
        elif sessions.chat_open and tapped and target and target.kind == "vrchat":
            self.close(target)
            active = None
        elif tapped and target is None and not mouse.pressed and not active and not away:
            if desktop_source is not None:
                active = sessions.open_manual(focus)
                if self.owner is None:
                    self.owner = desktop_source
            else:
                active = sessions.reopen_desktop(focus)
        elif tapped and target and target.kind == "desktop" and active == target:
            self.close(target)
            active = None
        elif tapped and target and target.kind == "manual" and active == target:
            self.close(target)
            active = None
        if active and active.kind == "desktop" and self.owner is None:
            self.owner = "independent"
        # A mouse press can focus an editor before the trigger comes up.
        if mouse.pressed and active and active.kind == "desktop":
            active = None
        use_mouse = (desktop_available and self.mouse_enabled and not blocked and active is None
                     and (bool(mouse.pressed) or not sessions.desktop_open()))
        if not use_mouse and (mouse.cursor is not None or mouse.pressed):
            mouse.release()
        return active, use_mouse

