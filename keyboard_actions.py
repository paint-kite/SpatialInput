"""Route a frame of semantic actions to exactly one editor."""

from dataclasses import replace
from time import monotonic

from chat_editor import Reading
from controller_bindings import Bindings
from draft_editor import DraftEditor
from keyboard_layout import BIND_PAGES, BIND_PAGE_TABS, SETTING_ROWS, SLIDER_FIELDS
from keyboard_model import DIRECTIONS, IME_NUMBERS, inline_reading
from paired_keys import PAIRS
from typing_session import VRCHAT_SCENE_APP
from vrchat_input import CHATBOX_LIMIT, VrchatTyping

_PAGES = {"BIND_OPEN": "bind_keys", "BIND_BACK": "settings", **dict(zip(BIND_PAGE_TABS, BIND_PAGES))}


class KeyboardActions:
    def __init__(self, controls, saved, mouse, desktop, chat, scene_app_key):
        self.controls = controls
        self.model = controls.model
        self.saved = saved
        self.mouse = mouse
        self.desktop = desktop
        self.chat = chat
        self.scene_app_key = scene_app_key
        self.draft = DraftEditor()
        self.manual_draft = DraftEditor()
        self.typing = VrchatTyping(chat)
        self.editor = None
        self.chat_focus = None
        self._chat_open = False
        self._chat_composing = False
        self._pending_enter = None
        self._focus_deadline = 0.0
        self._reading_until = 0.0
        self._chat_sample = None
        self._manual_active = False

    def _open_editor(self):
        create = getattr(self.desktop, "create_chat_editor", None)
        if create:
            self.editor = create(self.draft)
            self._focus_deadline = monotonic() + 1.75
            self.model.ime_badge = "…"
            self.model.chat_status = "connecting"

    def _end_editor(self, reason=None):
        if self.editor is not None:
            self.desktop.discard_pending()
            self.editor.close()
            if self.chat_focus and not self.editor.composing:
                self.draft.sync(*self.editor.preview)
            self.editor = None
            self.chat_focus = None
            self._chat_sample = None
            self.model.chat_reading = None
            self.model.chat_status = reason
            self.model.shift = False
            self.model.ime_badge = "IME"
            self.model.observe_ime(False, None)
            if reason:
                print(f"Chatbox IME: {reason}. Local typing available.", flush=True)

    def pause(self):
        self.typing.stop()
        self._chat_composing = False
        self._pending_enter = None
        self.model.chat_reading = None
        self.model.shift = False

    def close(self):
        self.pause()
        self._end_editor()
        self._chat_open = False

    def watch(self, target, *, blocked=False):
        """Return the sole ticket the UIA worker may observe for this session."""
        manual = target is not None and target.kind == "manual"
        if manual != self._manual_active:
            self.pause()
            self.model.clear_text()
            self._manual_active = manual
            if manual:
                self.model.follow_windows = False
                self.model.ime_badge = "IME"
        if target is None or target.kind != "vrchat":
            if self._chat_open:
                self.close()
            return target.focus if target and target.kind == "desktop" else None
        if blocked:
            self.pause()
        elif not self._chat_open:
            self._chat_open = True
            self._open_editor()
        if not self.editor:
            return None
        if self.editor.done:
            self.pause()
            self._end_editor(self.editor.reason)
            return None
        ticket = self.desktop.focus()
        if not self.editor.accepts(ticket):
            if self.chat_focus is not None:
                self.pause()
                self.desktop.discard_pending()
                self.chat_focus = None
                self.model.observe_ime(False, None)
                self.model.ime_badge = "…"
                self.model.chat_status = "reconnecting"
                self._focus_deadline = monotonic() + 1.0
            elif monotonic() >= self._focus_deadline:
                self.pause()
                self._end_editor("editor_unverified")
            return None
        self.chat_focus = ticket
        self.model.chat_status = None
        return ticket

    def observe(self, target):
        focus = target.focus if target.kind == "desktop" else self.chat_focus
        if focus is not None:
            self._observe_editor(target, focus)
        if self.model.prefs.prediction:
            # Use the same bounded pending-edit echo for both native editors.
            draft = self.model.snapshot if focus is not None else self.preview(target.kind)
            self.controls.update_prediction(target.kind, self.model.mirror.text if draft is None else draft)

    def _observe_editor(self, target, focus):
        chinese, page = self.desktop.ime_status(focus)
        badge = getattr(self.desktop, "ime_badge", None)
        if badge:
            self.model.ime_badge = badge(focus)
        # A stale Windows sample reports (False, None) with an unknown badge.
        # Keep the current paired candidate page until the language is known.
        if not (self.model.compose.pairs and badge and self.model.ime_badge == "IME"
                and not chinese and page is None):
            self.model.observe_ime(chinese, page)
        if target.kind == "desktop":
            sample, watch, pending = self.desktop.preview_state(focus)
            self.model.observe(sample, watch=watch, pending=pending)
        elif self.editor:
            sample = self.editor.preview
            self._chat_sample = sample
            composing = self.editor.composing
            # Cancelling the first syllable can leave the committed text empty
            # throughout. Use live IME state, not the retained candidate strip.
            had_input = bool(self.draft.text or self._chat_composing)
            self._chat_composing = composing or page is not None
            reading = self.editor.reading if composing else None
            if reading and reading.text:
                # Some IMEs put the preedit into the EDIT value themselves.
                inline = inline_reading(sample, self.draft.text, self.draft.selection, reading.text)
                self.model.chat_reading = None if inline else reading
            elif sample.text != self.draft.text or (
                    not self._chat_composing and monotonic() >= self._reading_until):
                self.model.chat_reading = None
            if self._chat_composing:
                self._reading_until = monotonic() + 0.25
            if not composing:
                self.draft.sync(*sample)
                if had_input and not (sample.text or self._chat_composing or self.model.compose.pairs):
                    self.typing.stop()
            self.model.observe(sample)

    def _echo_chat_key(self, command):
        # Only echo accepted keys. A few IMEs expose a candidate page but
        # no IMM spelling. Never copy this display-only fallback to the draft.
        current = self.model.chat_reading or Reading("", 0)
        text, at = current
        if command.isascii() and command.isalpha() and command.islower():
            text = text[:at] + command + text[at:]
            at += len(command)
        elif command == "BACKSPACE":
            if at:
                text = text[:at-1] + text[at:]
                at -= 1
        elif self.model.native_popup and command in DIRECTIONS:
            if command in ("LEFT", "RIGHT"):
                at = max(0, min(len(text), at + (1 if command == "RIGHT" else -1)))
        else:
            text = ""
        self.model.chat_reading = Reading(text, at) if 0 < len(text) <= CHATBOX_LIMIT else None
        # The first third-party popup can be slow to initialize. A committed
        # EDIT value still replaces this provisional spelling immediately.
        opening = self.model.follow_windows and not self._chat_composing
        self._reading_until = monotonic() + (0.6 if opening else 0.25)

    def _activity(self):
        if self.scene_app_key() == VRCHAT_SCENE_APP:
            self.typing.activity()
        else:
            self.typing.stop()

    def _submit(self):
        if not self.draft.text.strip() or self.scene_app_key() != VRCHAT_SCENE_APP:
            return
        try:
            if self.model.prefs.vrchat_mode == "draft":
                self.chat.write_draft(self.draft.text)
            else:
                self.chat.send_message(self.draft.text)
        except (OSError, ValueError) as exc:
            print(f"VRChat OSC failed ({type(exc).__name__}). Draft kept.", flush=True)
            return
        # A successful packet ends this message, not the editing session.
        self.typing.stop()
        if self.editor:
            self.editor.clear_sent(self.draft.text)
        self._chat_sample = None
        self._chat_composing = False
        self._reading_until = 0.0
        self.draft.clear()
        self.model.clear_text()
        self.controls.predicted = ()
        self.controls.cancel_gestures()

    def _confirm_chat(self, focus):
        # Letters and candidate Invoke travel through the UIA queue. Wait for a
        # post-edit sample, never send the previous draft on a rapid Enter.
        if not self.editor.accepts(focus):
            self._pending_enter = None
            return False
        if not self.desktop.editor_settled(focus, self.editor.sampled_at):
            if self._pending_enter is None:
                self._pending_enter = (focus, monotonic() + 0.55)
            return False
        self._pending_enter = None
        if self.model.compose.system or self.editor.composing:
            if self.model.compose.system:
                if self.desktop.commit_ime_spelling(focus):
                    self.model.picked_ime(self.model.compose.system, suppress_gap=True, keep_spelling=True)
            else:
                self.desktop.write(focus, "ENTER")
            self._activity()
            return False
        sample = self.editor.preview
        # The candidate window can disappear before the editor acknowledges
        # a key. Never submit an older draft underneath a visible spelling.
        if self.model.chat_reading and sample.text == self.draft.text:
            return False
        self.draft.sync(*sample)
        self._submit()
        return False

    def preview(self, mode):
        if mode == "desktop":
            return self.model.desktop_preview()
        if mode == "manual":
            draft = self.manual_draft
            return draft.text, draft.caret, draft.selection
        if mode == "vrchat" and self.chat_focus:
            return self._chat_sample or self.editor.preview
        return self.draft.text, self.draft.caret, self.draft.selection

    def _switch(self, token, value):
        before = self.model.prefs
        self.model.select_setting(token, value)
        after = self.model.prefs
        if before.layout != after.layout:
            self.controls.change_layout()
        else:
            self.controls.cancel_gestures()
        if before.scroll != after.scroll:
            self.mouse.set_scroll_mode(after.scroll)
        if before.prediction != after.prediction:
            self.controls.predicted = ()
        changes = {key: getattr(after, key) for key in ("layout", "scroll", "prediction", "history")
                   if getattr(before, key) != getattr(after, key)}
        if changes:
            self.saved = replace(self.saved, **changes)
            self.saved.save()

    def _bind(self, after):
        before = self.model.prefs.bindings
        if before == after:
            return
        if before.move != after.move:
            self.controls.pause_input()
        elif before.click != after.click:
            # A newly bound button must first be released. Keep the wrist basis.
            for cursor in self.controls.cursors.values():
                cursor.buttons = {side: (grip, None) for side, (grip, _) in cursor.buttons.items()}
                cursor.clear_click_history()
        self.model.prefs = replace(self.model.prefs, bindings=after)
        self.saved = replace(self.saved, bindings=after)
        self.saved.save()

    def _select_option(self, token, target, focus):
        menu = self.controls.menu
        if menu is None or token not in {key.token for key in menu.keys}:
            return
        self.controls.set_menu(None)
        choice = menu.choice(token)
        if not choice or choice[2]:
            return
        value, _, _ = choice
        row = menu.row
        if row.startswith("BIND_"):
            binding = self.model.prefs.bindings
            self._bind(binding.choose("game_clicks", 3 - binding.game_clicks)
                       if row == "BIND_FOCUS" and value == "game_clicks" else
                       binding.choose(row, value))
        elif row == "INVERT_Y":
            self.controls.set_motion(replace(self.controls.settings.motion, invert_y=value))
        elif row == "MODE_ACTION":
            if target.kind == "vrchat":
                self.model.prefs = replace(self.model.prefs, vrchat_mode=value)
                self.saved = replace(self.saved, vrchat_mode=value)
                self.saved.save()
        else:
            if row == "LAYOUT" and self.model.shift and focus is not None:
                self.desktop.set_shift(focus, False)
            self._switch(row, value)

    def process(self, tokens, target):
        """True requests closing this target. Toolbar actions own the frame."""
        chat = target.kind == "vrchat"
        draft = self.manual_draft if target.kind == "manual" else self.draft
        focus = target.focus if target.kind == "desktop" else self.chat_focus if chat else None
        if chat:
            self.typing.tick()
        if self._pending_enter:
            pending, expires = self._pending_enter
            if chat and pending == focus:
                if monotonic() >= expires:
                    # A rejected edit must not block every future Enter. Discard
                    # its generation and require a new, explicit confirmation.
                    self.desktop.discard_pending(keep_preview=True)
                elif not tokens:
                    return self._confirm_chat(focus)
            self._pending_enter = None
        if not tokens:
            return False
        if "HIDE" in tokens:
            self.close()
            return True
        if "MORE" in tokens or "EXTRA_KEYS" in tokens:
            side = "settings" if "MORE" in tokens else "keys"
            in_bindings = (self.controls.side or "").startswith("bind_")
            self.controls.set_side(None if self.controls.side == side or (in_bindings and side == "settings") else side)
            return False
        setting = next((t for t in tokens if t.startswith(("OPTION_", "BIND_"))
                        or t in (*SETTING_ROWS, "MODE_ACTION")), None)
        if setting:
            if setting.startswith("OPTION_"):
                self._select_option(setting, target, focus)
            elif setting in self.controls.layout.side_keys(self.controls.side, target.kind):
                if setting in _PAGES:
                    self.controls.set_side(_PAGES[setting])
                elif setting in SLIDER_FIELDS:
                    # The slider previews while held and emits one action on release.
                    profile = self.controls.panel_motion
                    if self.controls.menu:
                        self.controls.set_menu(None)
                    if profile != self.controls.settings.motion:
                        self.controls.set_motion(profile)
                elif setting == "BIND_RESET":
                    self.controls.set_menu(None)
                    self._bind(Bindings())
                elif setting != "MODE_ACTION" or chat:
                    menu = self.controls.menu
                    self.controls.set_menu(None if menu and menu.row == setting else setting)
            return False
        if "IME" in tokens:
            if (target.kind in ("practice", "manual") or self.model.compose.system or self.model.compose.pairs
                    or (self.editor and self.editor.composing)):
                return False
            self.controls.cancel_gestures()
            if focus is not None:
                if self.model.shift:
                    self.desktop.set_shift(focus, False)
                    self.model.shift = False
                if self.desktop.switch_ime(focus):
                    self.model.clear_ime_display()
                    self.model.chat_reading = None
            elif chat and self.editor is None:
                self._open_editor()
            return False
        if chat and self.editor and (focus is None or not self.editor.accepts(focus)):
            return False
        if self.model.prefs.layout == "paired" and any(token in PAIRS for token in tokens):
            # Candidates change on a pair press. A simultaneous confirmation
            # must not select from the new, unseen candidate list.
            tokens = [token for token in tokens if token in PAIRS or token in ("SHIFT", "CASE")]
        elif self.model.compose.pairs:
            modifiers = [token for token in tokens if token in ("SHIFT", "CASE")]
            action = next((token for token in tokens if token not in ("SHIFT", "CASE")), None)
            tokens = modifiers + ([action] if action else [])
        for token in tokens:
            before = self.model.compose
            if token == "SHIFT":
                if focus is None or self.desktop.set_shift(focus, not self.model.shift):
                    self.model.press(token)
                continue
            if focus is not None and before.system:
                if token == "ENTER":
                    # The IME already owns the letters. Only confirm them once.
                    if self.desktop.commit_ime_spelling(focus):
                        self.model.picked_ime(before.system, suppress_gap=True, keep_spelling=True)
                        if chat:
                            self._activity()
                    return False
                action = token
                if not self.model.shift:
                    action = IME_NUMBERS.get(action, action)
                if action.startswith("PICK") or action in ("NEXT", "PREV"):
                    # Validate the page the user saw. A newer page might assign
                    # the same number to a different word. Never replay a failed
                    # confirmation as Enter or a digit in the application.
                    if not self.desktop.choose_ime(focus, before.system, action):
                        self.model.clear_ime_display()
                    elif action in ("NEXT", "PREV"):
                        self.model.refresh_ime(before)
                    else:
                        self.model.picked_ime(before.system)
                        if chat:
                            self.model.chat_reading = None
                            self._activity()
                    return False
                if token == "CLEAR":
                    return False
            command = self.model.press(token)
            if command is None:
                if chat and self.model.compose.pairs != before.pairs:
                    if self.model.compose.pairs or self.draft.text or self._chat_composing:
                        self._activity()
                    else:
                        self.typing.stop()
                continue
            completion = command.startswith("COMPLETE:")
            paired = command.startswith("PAIRED:")
            literal = completion or paired
            if literal:
                command = command.split(":", 1)[1]
            if chat and command == "ENTER":
                if focus is not None:
                    return self._confirm_chat(focus)
                self._submit()
                return False
            if focus is not None:
                if paired:
                    write = self.desktop.write_letters
                else:
                    write = self.desktop.write_pinyin if completion else self.desktop.write
                if not write(focus, command):
                    self.model.compose = before
                    continue
                if before.system and (command == "BACKSPACE" or command in DIRECTIONS or
                                      (len(command) == 1 and command.isalpha())):
                    self.model.refresh_ime(before)
                if chat:
                    self._echo_chat_key(command)
                if chat and (literal or len(command) == 1 or command == "SHIFT+ENTER"
                             or (command == "BACKSPACE" and (self.draft.text or before.system
                                                             or self.editor.composing))):
                    self._activity()
                if before.system and command == " ":
                    self.model.picked_ime(before.system, suppress_gap=True)
                    # This space confirms a candidate, not a literal echo.
                    continue
                prefix = self.model.track_key(command, literal=literal)
            else:
                old_text = draft.text
                limit = CHATBOX_LIMIT if target.kind == "vrchat" else None
                edit = draft.insert if literal else draft.apply
                if not edit(command, limit):
                    self.model.compose = before
                    continue
                if chat and old_text != draft.text:
                    if draft.text:
                        self._activity()
                    else:
                        self.typing.stop()
                prefix = draft.text[:draft.caret]
                if draft.text[draft.caret:draft.caret + 1].isalpha():
                    prefix = ""
            if paired:
                if token.startswith("PICK"):
                    self.model.remember_choice(before.pairs, command)
                # Exactly one explicit confirmation. A second same-frame
                # action must not send the Chatbox or edit the native preedit.
                return False
            if not completion and (len(command) == 1 or command == "BACKSPACE"):
                self.model.suggest(prefix)
        return False

