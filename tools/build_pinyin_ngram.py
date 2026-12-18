"""Build offline syllable counts with jieba==0.42.1 and pypinyin==0.55.0."""
from collections import Counter
from importlib.util import find_spec
from math import log2
from pathlib import Path
import sys

from pypinyin import lazy_pinyin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pinyin_lexicon import SYLLABLES
from pinyin_ngram import encode


def build():
    valid = set(SYLLABLES)
    counts = Counter()
    source = Path(find_spec("jieba").origin).with_name("dict.txt")
    used = 0
    for line in source.read_text(encoding="utf8").splitlines():
        word, freq, tag = line.split()
        if not 2 <= len(word) <= 8 or tag in ("nr", "ns", "nt", "nz") or not word.isalpha():
            continue
        parts = lazy_pinyin(word)
        if not valid.issuperset(parts):
            continue
        used += 1
        for n in (2, 3):
            for i in range(len(parts) - n + 1):
                counts[" ".join(parts[i:i+n])] += int(freq)
    # Quantize frequency evidence. Rare sequences fall back to the existing rules.
    scores = {k: round(log2(1 + count)) for k, count in sorted(counts.items())
              if round(log2(1 + count)) >= (10 if k.count(" ") == 1 else 5)}
    (ROOT / "pinyin_ngram.bin").write_bytes(encode(scores))
    print(used, "words,", sum(k.count(" ") == 1 for k in scores), "bigrams,",
          sum(k.count(" ") == 2 for k in scores), "trigrams")


if __name__ == "__main__":
    build()
