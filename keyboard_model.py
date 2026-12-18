"""Keyboard preferences and semantic key handling, independent of SteamVR and OS input."""

from dataclasses import dataclass, asdict, replace
import json
import re
from time import monotonic

from controller_bindings import Bindings
from draft_editor import DraftEditor
from keyboard_layout import LAYOUTS
from keyboard_words import english_words
from next_letter import at_caret, predict_letters
from paired_keys import MAX_PRESSES, PAIRS, SpellingHistory, candidates as paired_candidates
from settings_paths import settings_file

SETTINGS = settings_file("keyboard-settings.json")
SHIFTED = dict(zip("1234567890-=[];',./", "!@#$%^&*()_+{}:\"<>?", strict=True))
DIRECTIONS = {"LEFT", "RIGHT", "UP", "DOWN"}
IME_NUMBERS = {str(i+1): f"PICK{i}" for i in range(9)}
_IME_GAP_SECONDS = 0.45
_PICKED_PAGE_SECONDS = 0.18
_PREVIEW_GAP_SECONDS = 0.25


def _plain_pinyin(text):
    return re.sub(r"['’ ]", "", text).lower()


def inline_reading(sample, base, selection, spelling):
    """Only compare the edit at the original insertion point, never the entire document."""
    start, end = selection
    suffix = base[end:]
    if not sample.text.startswith(base[:start]) or not sample.text.endswith(suffix):
        return False
    inserted = sample.text[start:len(sample.text) - len(suffix)]
    return bool(inserted and sample.text != base and _plain_pinyin(inserted) == _plain_pinyin(spelling))


@dataclass(frozen=True)
class Preferences:
    layout: str = "qwerty"
    scroll: str = "vertical"
    steps_per_turn: int = 24
    invert_scroll: bool = False
    vrchat_mode: str = "send"
    prediction: bool = False
    bindings: Bindings = Bindings()
    history: bool = False

    def __post_init__(self):
        if (self.layout not in LAYOUTS or self.scroll not in ("vertical", "circular")
                or type(self.steps_per_turn) is not int or not 1 <= self.steps_per_turn <= 120
                or type(self.invert_scroll) is not bool or type(self.prediction) is not bool or type(self.history) is not bool
                or self.vrchat_mode not in ("send", "draft") or not isinstance(self.bindings, Bindings)):
            raise ValueError("Invalid keyboard preferences")

    @classmethod
    def load(cls, path=SETTINGS):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                return cls()
            if data.get("layout") in ("nine", "twelve"):
                data["layout"] = "paired"
            data.pop("keypad", None)
            data["bindings"] = Bindings.load(data.get("bindings"))
            return cls(**data)
        except (ValueError, TypeError, OSError):
            return cls()

    def save(self, path=SETTINGS):
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:
            print(f"Keyboard settings not saved: {exc}", flush=True)


@dataclass(frozen=True)
class Composition:
    options: tuple = ()
    page: int = 0
    prefix: str = ""
    system: object | None = None
    pairs: tuple[str, ...] = ()
    manual: str | None = None

    @property
    def visible(self):
        if self.manual is not None:
            return tuple(self.pairs[len(self.manual)])
        if self.system is not None:
            return self.options
        return self.options[self.page * 4:self.page * 4 + 4]

    @property
    def pages(self):
        if self.system is not None or self.manual is not None:
            return 1
        return max(1, (len(self.options) + 3) // 4)


def character(token, caps, shift):
    if token.isascii() and token.isalpha() and len(token) == 1:
        return token.upper() if caps ^ shift else token
    return SHIFTED.get(token, token) if shift else token


class KeyboardModel:
    def __init__(self, preferences=None):
        self.prefs = preferences or Preferences()
        self.history = None
        self.caps = False
        self.reset()

    def reset(self):
        self.shift = False
        self.ime_badge = "IME"
        self.chat_status = None
        self.follow_windows = False
        self.clear_text()

    def clear_text(self):
        self.chat_reading = None
        self.mirror = DraftEditor()
        self.snapshot = None
        self._preview_watch = None
        self._stale_snapshot = None
        self._echo_until = 0.0
        self._preview_missing_since = None
        self.clear_ime_display()

    def refresh_ime(self, before):
        # More keystrokes must not extend an existing gap indefinitely.
        self.compose = before

    def _reset_spelling(self):
        self._ime_spelling = ""
        self._ime_caret = 0
        self._ime_base = None
        self._late_reading = ""

    def picked_ime(self, page, *, suppress_gap=False, keep_spelling=False):
        self._reset_spelling()
        self.compose = Composition()
        self._picked_page = page
        self._picked_gap = suppress_gap
        self._ime_until = monotonic() + _PICKED_PAGE_SECONDS
        self._ime_gap_since = None
        # Keep the suffix after the caret as an anchor for the committed word.
        if not keep_spelling and self.snapshot is None:
            self.mirror.clear()

    def clear_ime_display(self):
        self._reset_spelling()
        self.compose = Composition()
        self._ime_gap_since = None
        self._picked_page = None
        self._picked_gap = False
        self._ime_until = 0.0

    def observe_ime(self, chinese, page):
        if chinese != self.follow_windows:
            self._reset_spelling()
            self.follow_windows = chinese
            if self.compose.pairs and self.compose.manual is None:
                # These presses still belong to the local keyboard. A delayed
                # language sample may change their ranking, never erase them.
                self._set_pairs(self.compose.pairs)
        if self.compose.pairs:
            return
        now = monotonic()
        if self._picked_page is not None:
            if now < self._ime_until:
                if chinese and ((page is None and self._picked_gap)
                                or page == self._picked_page):
                    return
            self._picked_page = None
            self._picked_gap = False
            self._ime_until = 0.0
        if page is not None:
            self._ime_gap_since = None
            if getattr(page, "provider", None) in ("sogou", "baidu"):
                if self._ime_base is None and self._stale_snapshot is not None:
                    # Windows may report Chinese mode only after our first
                    # optimistic echo. The echo is not committed editor text.
                    original = self._stale_snapshot
                    if original.caret is not None and self.snapshot is not None:
                        start, end = original.selection
                        stop = len(self.snapshot.text) - (len(original.text) - end)
                        echo = self.snapshot.text[start:stop]
                        if (echo.isascii() and echo.isalpha()
                                and self.snapshot.text == original.text[:start] + echo + original.text[end:]):
                            self._ime_base = original, original.caret, original.selection
                            if not self._ime_spelling:
                                self._ime_spelling, self._ime_caret = echo, len(echo)
                if self._ime_base is None and self.snapshot is not None:
                    self._ime_base = self.snapshot, self.mirror.caret, self.mirror.selection
                elif self._ime_base and self._stale_snapshot is not None and self.snapshot is not None:
                    # The first letters were echoed before the popup was visible.
                    # Restore both the text and the insertion point, even on Value-only controls.
                    self.snapshot, caret, selection = self._ime_base
                    self.mirror.sync(self.snapshot.text, caret, selection)
                    self._stale_snapshot = None
            if (self.compose.system != page or
                    getattr(self.compose.system, "spelling", None) != getattr(page, "spelling", None)):
                self.compose = Composition(options=tuple(word for _, word in page.items), system=page)
            return
        if chinese and self.compose.system:
            if self._ime_gap_since is None:
                self._ime_gap_since = now
            if now - self._ime_gap_since < _IME_GAP_SECONDS:
                return
        else:
            self._ime_gap_since = None
        if self.compose.system is not None or (chinese and self.compose.prefix):
            self._reset_spelling()
            self.compose = Composition()

    def desktop_preview(self):
        return self.mirror.text if self.snapshot is None else self.snapshot

    @property
    def native_popup(self):
        return getattr(self.compose.system, "provider", None) in ("sogou", "baidu")

    @property
    def popup_spelling(self):
        if not self.native_popup:
            return None
        if self._late_reading and self.snapshot is not None:
            # The first editor sample may already contain the preedit. There
            # was no pre-key snapshot to compare against in this case.
            at = self.snapshot.caret if self.snapshot.caret is not None else self.mirror.caret
            left = _plain_pinyin(self.snapshot.text[max(0, at-288):at])
            right = _plain_pinyin(self.snapshot.text[at:at+288])
            for reading in (self._late_reading, self._ime_spelling):
                if reading and (left.endswith(reading.lower()) or
                                (left.endswith(reading[:self._ime_caret].lower())
                                 and right.startswith(reading[self._ime_caret:].lower()))):
                    return None
        if self._ime_base:
            base, _, (start, end) = self._ime_base
            # Inline editors already display the preedit. Some remove only
            # the original selection while the popup still owns the reading.
            text = self.snapshot.text if self.snapshot is not None else self.mirror.text
            if text != base.text and text != base.text[:start] + base.text[end:]:
                return None
        return self.compose.system.spelling or self._ime_spelling or None

    @property
    def echo_contains_spelling(self):
        return self.snapshot is None and self._ime_base is None and bool(self.mirror.text)

    @property
    def spelling_caret(self):
        return self._ime_caret if self.native_popup and self._ime_spelling else None

    def _track_spelling(self, command, literal):
        spelling, at = self._ime_spelling, self._ime_caret
        if (len(command) == 1 or literal) and command.isascii() and command.isalpha():
            if self._ime_base is None and self.snapshot is not None:
                self._ime_base = self.snapshot, self.mirror.caret, self.mirror.selection
            if spelling is not None:
                spelling = spelling[:at] + command + spelling[at:]
                self._ime_spelling = spelling if len(spelling) <= 144 else None
                self._ime_caret = at + len(command)
                if self.snapshot is None and self._ime_base is None:
                    self._late_reading = self._ime_spelling
        elif command == "BACKSPACE":
            if spelling and at:
                self._ime_spelling = spelling[:at-1] + spelling[at:]
                self._ime_caret -= 1
        elif self.native_popup and command in DIRECTIONS:
            if spelling and command in ("LEFT", "RIGHT"):
                self._ime_caret = max(0, min(len(spelling), at + (1 if command == "RIGHT" else -1)))
        else:
            self._reset_spelling()
            return False
        return self.native_popup and (self.snapshot is not None or self._ime_base is not None)

    def track_key(self, command, literal=False):
        if self.follow_windows and self._track_spelling(command, literal):
            # A popup navigation key must not move the committed text's caret.
            return ""
        if command in ("ENTER", "SHIFT+ENTER"):
            self.mirror.clear()
            self._stale_snapshot = None
        else:
            edit = self.mirror.insert if literal else self.mirror.apply
            edit(command)
            self.mirror.trim(128 if self.snapshot else 64)
            if self.snapshot is not None:
                # The UIA thread may still be publishing the pre-edit sample.
                if self._stale_snapshot is None:
                    self._stale_snapshot = self.snapshot
                    self._echo_until = monotonic() + _PREVIEW_GAP_SECONDS
                self.snapshot = self.snapshot._replace(text=self.mirror.text, caret=None, selection=None)
        text, caret = self.mirror.text, self.mirror.caret
        return "" if text[caret:caret+1].isalpha() else text[:caret]

    def caret_hint(self):
        if self.snapshot is not None and self.snapshot.caret is not None:
            return None
        limit = len(self.snapshot.text if self.snapshot is not None else self.mirror.text)
        return (min(limit, self.mirror.caret),
                tuple(min(limit, index) for index in self.mirror.selection))

    def prediction_letters(self, mode, draft):
        if not self.prefs.prediction or self.prefs.layout != "qwerty":
            return ()
        if isinstance(draft, str):
            if draft != self.mirror.text or self._preview_missing_since is not None:
                return ()
            text, caret, selection = draft, self.mirror.caret, self.mirror.selection
        else:
            text, caret, selection = draft
            if caret is None and text == self.mirror.text and self._stale_snapshot is not None:
                caret, selection = self.mirror.caret, self.mirror.selection
        if self.follow_windows or self.compose.system is not None:
            # Committed Latin text beside the caret is not the current IME reading.
            if (self._picked_page is not None or not self._ime_spelling
                    or self._ime_caret != len(self._ime_spelling)
                    or (selection is not None and selection[0] != selection[1])
                    or (self.compose.system is None and self._stale_snapshot is None)):
                return ()
            return predict_letters(self._ime_spelling, "pinyin")
        language = "auto" if mode == "practice" else "english"
        return at_caret(text, caret, selection, language)

    def observe(self, snapshot, *, watch=None, pending=False):
        now = monotonic()
        stale = self._stale_snapshot
        repositioned = watch is not None and watch is not self._preview_watch
        if repositioned and self._preview_watch is not None:
            self._reset_spelling()
        if self.native_popup and self._ime_gap_since is not None and (
                repositioned or (snapshot is not None and self.snapshot is not None
                                 and snapshot.text != self.snapshot.text)):
            self.clear_ime_display()
        if stale is not None:
            if now >= self._echo_until:
                self._stale_snapshot = None
            elif snapshot is not None:
                # A fresh click can intentionally restore the pre-key caret.
                unchanged = snapshot == stale or (snapshot.caret is None and snapshot.text == stale.text)
                if pending or (unchanged and not repositioned):
                    return
        if snapshot is not None and watch is not None:
            self._preview_watch = watch
        if snapshot is None and self.snapshot is None:
            if (self._preview_missing_since is not None
                    and now - self._preview_missing_since >= _PREVIEW_GAP_SECONDS):
                self.mirror.clear()
                self._reset_spelling()
                self._preview_missing_since = None
            return
        if self.snapshot == snapshot and snapshot.text == self.mirror.text and not repositioned:
            self._stale_snapshot = None
            return
        predicted_end = (snapshot is not None and snapshot.text == self.mirror.text
                         and self.mirror.caret == len(snapshot.text))
        self.snapshot = snapshot
        if snapshot is None:
            self._preview_missing_since = now
        else:
            self._stale_snapshot = None
            self._preview_missing_since = None
            if (self._ime_base and snapshot.caret is None and snapshot.text == self._ime_base[0].text
                    and snapshot.text != self.mirror.text):
                self.mirror.sync(snapshot.text, *self._ime_base[1:])
            else:
                self.mirror.sync(*snapshot, before_edit=stale.text if stale is not None else None)
        if self.prefs.layout != "qwerty" or self.follow_windows or self.compose.system:
            return
        # Never append a completion based on an old cursor or selection.
        if snapshot is None:
            self.compose = Composition()
            return
        if snapshot.caret is None:
            # No reliable suffix can be appended after an external edit.
            if repositioned or not predicted_end or not snapshot.text.endswith(self.compose.prefix):
                self.compose = Composition()
            return
        text, caret, selection = snapshot
        prefix = text[:caret] if selection == (caret, caret) and not text[caret:caret+1].isalpha() else ""
        self.suggest(prefix)

    def suggest(self, before_caret):
        """Direct typing is already committed. Only the missing suffix can be added."""
        if self.prefs.layout != "qwerty" or self.follow_windows or self.compose.system:
            return
        match = re.search(r"(?<![A-Za-z])([A-Za-z][a-z]{0,15})\Z", before_caret[-17:])
        word = match[1] if match else ""
        options = tuple(word + w[len(word):] for w in english_words(word))
        self.compose = Composition(prefix=word, options=options) if options else Composition()

    def _change(self, **kwargs):
        self.prefs = replace(self.prefs, **kwargs)
        if not self.native_popup:
            self._reset_spelling()
        # Only local suggestions belong to the old layout. The focused editor,
        # its caret and any Windows candidate page still belong to this session.
        self.shift = False
        if self.compose.system is None:
            self.compose = Composition()

    def _pick(self, index):
        if index >= len(self.compose.visible):
            return None
        value = self.compose.visible[index]
        if self.compose.manual is not None:
            value = self.compose.manual + value
            if len(value) < len(self.compose.pairs):
                self.compose = replace(self.compose, manual=value)
                return None
        prefix = self.compose.prefix
        paired = bool(self.compose.pairs)
        self.compose = Composition()
        if paired:
            if not self.follow_windows and self.caps ^ self.shift:
                value = value.upper()
            return "PAIRED:" + value
        return "COMPLETE:" + value[len(prefix):]

    def _set_pairs(self, presses):
        options = paired_candidates(presses, self.follow_windows)
        if self.prefs.history and presses:
            options = self._history().rank(presses, self.follow_windows, options)
        self.compose = Composition(options=options, pairs=presses)

    def _history(self):
        if self.history is None:
            self.history = SpellingHistory(settings_file("paired-history.json"))
        return self.history

    def remember_choice(self, presses, word):
        if self.prefs.history:
            self._history().remember(presses, self.follow_windows, word)

    def _edit(self, token):
        shift = self.shift
        if token in DIRECTIONS or token == "ENTER":
            return ("SHIFT+" if shift else "") + token
        if token == "BACKSPACE":
            return token
        if token == "SPACE":
            return " "
        if len(token) == 1:
            return character(token, self.caps, shift)
        raise ValueError(f"Unknown keyboard action: {token}")

    def select_setting(self, token, value):
        if token == "LAYOUT":
            self._change(layout=value)
        elif token == "SCROLL":
            self.prefs = replace(self.prefs, scroll=value)
        elif token == "HISTORY":
            if value == "clear":
                self._history().clear()
            else:
                self.prefs = replace(self.prefs, history=value)
            if self.compose.pairs and self.compose.manual is None:
                self._set_pairs(self.compose.pairs)
        elif token == "PREDICT":
            if not self.native_popup:
                self._reset_spelling()
            self.prefs = replace(self.prefs, prediction=value)
        else:
            raise ValueError(f"Unknown keyboard setting: {token}")

    def press(self, token):
        """Return one editing command or None for a local UI operation."""
        if self.compose.system and (token.startswith("PICK") or token in ("PREV", "NEXT", "CLEAR")):
            # System choices are invoked on the original Windows candidate list.
            return None
        if token == "SHIFT":
            self.shift = not self.shift
        elif token == "CASE":
            self.caps = not self.caps
        elif token == "CLEAR":
            self.compose = Composition()
        elif token == "CODE":
            if self.compose.pairs:
                if self.compose.manual is None:
                    self.compose = replace(self.compose, manual="")
                else:
                    self._set_pairs(self.compose.pairs)
            return None
        elif token in ("NEXT", "PREV"):
            page = self.compose.page + (1 if token == "NEXT" else -1)
            self.compose = replace(self.compose, page=page % self.compose.pages)
        elif token.startswith("PICK"):
            return self._pick(int(token[-1]))
        elif self.compose.manual is not None:
            if token == "BACKSPACE":
                if self.compose.manual:
                    self.compose = replace(self.compose, manual=self.compose.manual[:-1])
                else:
                    self._set_pairs(self.compose.pairs)
        elif self.prefs.layout == "paired" and token in PAIRS:
            if len(self.compose.pairs) < MAX_PRESSES:
                self._set_pairs((*self.compose.pairs, token))
        elif self.compose.pairs:
            if token == "BACKSPACE":
                self._set_pairs(self.compose.pairs[:-1])
            elif token in ("SPACE", "ENTER"):
                return self._pick(0)
            # Finish or cancel the buffered spelling before editing the target.
        else:
            self.compose = Composition()
            return self._edit(token)
        return None
