"""Small local text draft model for token-based keyboard input."""

from __future__ import annotations


_DIRECTIONS = {"LEFT", "RIGHT", "UP", "DOWN"}


class DraftEditor:
    def __init__(self) -> None:
        self._text = ""
        self._caret = 0
        self._anchor: int | None = None

    @property
    def text(self) -> str:
        return self._text

    @property
    def caret(self) -> int:
        return self._caret

    @property
    def selection(self) -> tuple[int, int]:
        if self._anchor is None:
            return self._caret, self._caret
        return min(self._anchor, self._caret), max(self._anchor, self._caret)

    def apply(self, token: str, limit: int | None = 512) -> bool:
        if not isinstance(token, str) or not token:
            return False
        if token in _DIRECTIONS or token in {f"SHIFT+{d}" for d in _DIRECTIONS}:
            self._move(token.removeprefix("SHIFT+"), token.startswith("SHIFT+"))
            return True
        if token == "BACKSPACE":
            start, end = self.selection
            if start == end and start:
                start -= 1
            self._replace(start, end, "")
            return True
        if token in {"ENTER", "SHIFT+ENTER"}:
            replacement = "\n"
        elif len(token) == 1:
            replacement = token
        else:
            return False

        return self.insert(replacement, limit)

    def insert(self, replacement: str, limit: int | None = 512) -> bool:
        """Insert a complete run. Practice (limit=None) keeps its last 512 characters."""
        start, end = self.selection
        candidate = self._text[:start] + replacement + self._text[end:]
        if limit is not None and _utf16_units(candidate) > limit:
            return False
        trim = max(0, len(candidate) - 512) if limit is None else 0
        self._text = candidate[trim:]
        self._caret = max(0, start + len(replacement) - trim)
        self._anchor = None
        return True

    def clear(self) -> None:
        self._text = ""
        self._caret = 0
        self._anchor = None

    def sync(self, text, caret=None, selection=None, *, before_edit=None):
        """Resync a preview. A text-only update can confirm our predicted edit."""
        if caret is None:
            if text == self._text:
                return
            # A desktop click may have moved the insertion point without
            # changing Value. Locate the next edit against the pre-key value.
            if before_edit is None:
                before_edit = self._text
                expected = self.selection[1] + len(text) - len(self._text)
            else:
                expected = self._caret
            caret = _edit_end(before_edit, text, expected)
        self._text = text
        self._caret = caret
        self._anchor = None
        if selection and selection[0] != selection[1]:
            self._anchor = selection[1] if caret == selection[0] else selection[0]

    def trim(self, limit):
        if len(self._text) > limit:
            start = max(0, min(self._caret - limit // 2, len(self._text) - limit))
            self._text = self._text[start:start + limit]
            self._caret -= start
            if self._anchor is not None:
                self._anchor = min(limit, max(0, self._anchor - start))

    def _replace(self, start: int, end: int, value: str) -> None:
        self._text = self._text[:start] + value + self._text[end:]
        self._caret = start + len(value)
        self._anchor = None

    def _move(self, direction: str, selecting: bool) -> None:
        if selecting and self._anchor is None:
            self._anchor = self._caret
        elif not selecting:
            start, end = self.selection
            if start != end and direction in ("LEFT", "RIGHT"):
                if direction == "LEFT":
                    self._caret = start
                elif direction == "RIGHT":
                    self._caret = end
                self._anchor = None
                return

        if direction == "LEFT":
            self._caret = max(0, self._caret - 1)
        elif direction == "RIGHT":
            self._caret = min(len(self._text), self._caret + 1)
        else:
            self._move_vertical(-1 if direction == "UP" else 1)
        if not selecting:
            self._anchor = None

    def _move_vertical(self, delta: int) -> None:
        line_start = self._text.rfind("\n", 0, self._caret) + 1
        column = self._caret - line_start
        if delta < 0:
            if line_start == 0:
                return
            prev_end = line_start - 1
            prev_start = self._text.rfind("\n", 0, prev_end) + 1
            self._caret = min(prev_start + column, prev_end)
        else:
            line_end = self._text.find("\n", self._caret)
            if line_end < 0:
                return
            next_start = line_end + 1
            next_end = self._text.find("\n", next_start)
            if next_end < 0:
                next_end = len(self._text)
            self._caret = min(next_start + column, next_end)


def _edit_end(before, after, expected):
    """Locate a contiguous edit, keeping the prediction when repeated characters tie."""
    limit = min(len(before), len(after))
    left = right = 0
    while left < limit and before[left] == after[left]:
        left += 1
    while right < limit and before[-1 - right] == after[-1 - right]:
        right += 1
    earliest = len(after) - right
    latest = left + max(0, len(after) - len(before))
    return max(earliest, min(expected, latest))


def _utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


__all__ = ["DraftEditor"]
