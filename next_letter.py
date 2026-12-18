"""Offline next-letter suggestions backed by the bundled word lists."""

from collections import defaultdict
import re

import keyboard_words
import pinyin_lexicon


def _pinyin_words():
    # The full syllable inventory gives coverage while ranked syllables and
    # familiar compounds provide stronger signals for common prefixes.
    ranked = sorted(pinyin_lexicon.SYLLABLE_RANK, key=pinyin_lexicon.SYLLABLE_RANK.__getitem__)
    return tuple(dict.fromkeys(ranked + pinyin_lexicon.COMMON_PINYIN + pinyin_lexicon.SYLLABLES))


def _build_index(words):
    matches = defaultdict(list)
    for word in words:
        normalized = word.lower()
        if not normalized.isascii() or not normalized.isalpha():
            continue
        for end in range(1, min(len(normalized), 16)):
            matches[normalized[:end]].append(normalized[end])

    index = {}
    for prefix, next_letters in matches.items():
        letters = defaultdict(float)
        # Prefer common entries without letting the first one decide every tie.
        for position, letter in enumerate(next_letters):
            letters[letter] += (position + 1) ** -1.35
        total = sum(letters.values())
        ordered = sorted(letters, key=lambda letter: (-letters[letter], letter))
        if not ordered or letters[ordered[0]] / total < 0.34:
            continue
        selected = [ordered[0]]
        if len(ordered) > 1 and letters[ordered[1]] / total >= 0.20:
            selected.append(ordered[1])
        index[prefix] = tuple(selected)
    return index


_ENGLISH_INDEX = _build_index(keyboard_words._EN)
_PINYIN_INDEX = _build_index(_pinyin_words())
_PINYIN_SYLLABLE_SET = frozenset(pinyin_lexicon.SYLLABLES)
_MAX_PINYIN_SYLLABLE_LENGTH = max(map(len, _PINYIN_SYLLABLE_SET))
_WORD = re.compile(r"(?<![A-Za-z])([A-Za-z]{1,16})\Z")


def _is_complete_pinyin(text):
    """Check segmentation into complete syllables with a bounded DP."""
    reachable = [False] * (len(text) + 1)
    reachable[0] = True
    for start in range(len(text)):
        if not reachable[start]:
            continue
        stop = min(len(text), start + _MAX_PINYIN_SYLLABLE_LENGTH)
        for end in range(start + 1, stop + 1):
            if text[start:end] in _PINYIN_SYLLABLE_SET:
                reachable[end] = True
    return reachable[-1]


def _pinyin_partial_syllable(prefix):
    """Use a partial syllable only after at least one valid full syllable."""
    for start in range(max(1, len(prefix) - _MAX_PINYIN_SYLLABLE_LENGTH + 1), len(prefix) - 1):
        partial = prefix[start:]
        if (partial not in _PINYIN_SYLLABLE_SET
                and _PINYIN_INDEX.get(partial)
                and _is_complete_pinyin(prefix[:start])):
            return _PINYIN_INDEX[partial]
    return ()


def predict_letters(prefix: str, language: str = "auto") -> tuple[str, ...]:
    """Return up to two likely next letters for an ASCII alphabetic prefix."""
    if (not isinstance(prefix, str) or not prefix or len(prefix) > 16
            or not prefix.isascii() or not prefix.isalpha()):
        return ()
    prefix = prefix.lower()
    english = _ENGLISH_INDEX.get(prefix, ())
    pinyin = _PINYIN_INDEX.get(prefix, ())
    if not pinyin and language in ("pinyin", "auto"):
        pinyin = _pinyin_partial_syllable(prefix)
    if language == "english":
        return english
    if language == "pinyin":
        return pinyin
    if language != "auto":
        return ()
    if english and pinyin and english[0] != pinyin[0]:
        return english[0], pinyin[0]
    return english or pinyin


def at_caret(text, caret, selection, language):
    """Use just the current spelling. Never complete across an active edit."""
    if (caret is None or selection != (caret, caret) or not 0 < caret <= len(text)
            or text[caret:caret+1].isascii() and text[caret:caret+1].isalpha()):
        return ()
    match = _WORD.search(text[max(0, caret-17):caret])
    return predict_letters(match[1], language) if match else ()
