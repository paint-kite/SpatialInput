"""Compact, read-only word-internal pinyin bigram and trigram evidence."""
from array import array
from bisect import bisect_left
from functools import lru_cache
from pathlib import Path
import sys
from zlib import crc32

from pinyin_lexicon import SYLLABLES

_IDS = {s: i for i, s in enumerate(SYLLABLES, 1)}
_HEADER = b"PNG1" + crc32(" ".join(SYLLABLES).encode()).to_bytes(4, "little")


def encode(scores):
    # Three 9-bit syllable IDs and a 5-bit log frequency per entry.
    values = []
    for text, score in scores.items():
        key = 0
        for s in text.split():
            key = (key << 9) | _IDS[s]
        values.append((key << 5) | min(31, score))
    data = array("I", sorted(values))
    if sys.byteorder != "little":
        data.byteswap()
    raw = data.tobytes()
    return _HEADER + crc32(raw).to_bytes(4, "little") + raw


class Scores:
    def __init__(self, raw):
        self.data = array("I", raw)
        if sys.byteorder != "little":
            self.data.byteswap()

    def _get(self, key):
        pos = bisect_left(self.data, key << 5)
        if pos < len(self.data) and self.data[pos] >> 5 == key:
            return self.data[pos] & 31
        return 0

    @lru_cache(maxsize=2048)
    def bonus(self, older, previous, current):
        pair = (_IDS[previous] << 9) | _IDS[current]
        bi = self._get(pair)
        tri = self._get((_IDS[older] << 18) | pair) if older else 0
        # Weak dictionary matches often cross a word boundary in conversation.
        # Use only the stronger order so the same ending is not counted twice.
        return 2 * max(0, bi - 9, 2 * tri - 9)


def load_scores():
    try:
        blob = Path(__file__).with_name("pinyin_ngram.bin").read_bytes()
    except OSError:
        return None
    raw = blob[12:]
    if (not blob.startswith(_HEADER) or not raw or len(raw) % 4
            or crc32(raw) != int.from_bytes(blob[8:12], "little")):
        return None
    return Scores(raw)


@lru_cache(maxsize=1)
def shared_scores():
    return load_scores()
