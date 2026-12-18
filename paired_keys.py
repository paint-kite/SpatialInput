"""Suggest spellings from presses on paired QWERTY keys."""

from collections import defaultdict
from functools import lru_cache
from hashlib import blake2s
from itertools import islice, product
import json

from keyboard_words import _EN
from pinyin_ngram import shared_scores
from pinyin_lexicon import (CHAT_PINYIN, COMMON_PINYIN, COMMON_TRANSITIONS,
                            SYLLABLE_RANK, SYLLABLES)


PAIRS = ("qw", "er", "ty", "ui", "op", "as", "df", "gh", "jk", "zx", "cv", "bn", "ml")
LETTER_PAIR = {letter: pair for pair in PAIRS for letter in pair}
MAX_PRESSES = 16
_LIMIT = 24
_PHRASES = """
nihao wozaiganma womenyiqiwan zhongguo xiexie zaijian buzhidao wojuede
nihaoma women jintian mingtian meiguanxi duibuqi pengyou nihaoya
shenme zenme xihuan keyi bukeyi kaishi wanan zaoan shijian
shangban xiaban chifan shuijiao xizao dengwo yixia yihuir yitian zenmeyang
weishenme ganshenme zuoshenme zaiganma zaina nayige nage zhege
haoba haoya haole haojiu haojiubujian zaishuo shuohua liaotian tingjian
tingdejian tingbujian kanjian kanbujian tingqingchu mingbai dongle zhidaole
shibushi youmeiyou nengbuneng xianzai youkong meikong mangma
xuyao bangzhu bangmang haishi haimei haixing buxing bushui
diandeng denghui dengyihui guolai huilai chuqu jinlai quna naer
xiatian tianqi wanfan zhongwu xiawu zuotian houtian yijing zhunbei
huanle fangzhu difang yige yiqilai lianjie diaoxian wangluo kaimai guanmai
maike shengyin xiaosheng dasheng dajiahao tianjia haoyou yaoqing
chuansongmen jiahaoyou youxili shijian
""".split()


def _index(words):
    index = defaultdict(list)
    for word in words:
        index[tuple(LETTER_PAIR[letter] for letter in word)].append(word)
    return dict(index)


_ENGLISH = _index(_EN)
_WORDS = tuple(dict.fromkeys((*_PHRASES, *COMMON_PINYIN, *CHAT_PINYIN)))
_CHINESE = _index(_WORDS)
_ENDINGS = defaultdict(list)
for word in _WORDS:
    if len(word) >= 4:
        _ENDINGS[word[-2:]].append(word)
_ENDINGS = {k: tuple(v) for k, v in _ENDINGS.items()}
_SYLLABLES = _index(SYLLABLES)
_LONGEST_SYLLABLE = max(map(len, SYLLABLES))
_PARTIAL = _index(sorted({s[:i] for s in SYLLABLES for i in range(1, len(s))}))
_SCORES = shared_scores()


@lru_cache(maxsize=256)
def _paths(presses, partial=False):
    """Reuse previous key prefixes. Only the final syllable may be unfinished."""
    if not presses:
        return ((0, "", "", ""),)
    best = {}
    index = _PARTIAL if partial else _SYLLABLES
    for start in range(max(0, len(presses) - _LONGEST_SYLLABLE), len(presses)):
        for syllable in index.get(presses[start:], ()):
            cost = 85 + SYLLABLE_RANK.get(syllable, 50) // 2
            if len(syllable) == 1 or syllable == "ng":
                cost += 35
            for score, prefix, previous, older in _paths(presses[:start]):
                word = prefix + syllable
                total = score + cost
                if (previous, syllable) in COMMON_TRANSITIONS:
                    total -= 32
                if word.endswith(_ENDINGS.get(word[-2:], ())):
                    total -= 42
                if previous and not partial and _SCORES:
                    total -= _SCORES.bonus(older, previous, syllable)
                if word not in best or total < best[word][0]:
                    best[word] = total, word, syllable, previous
    return tuple(sorted(best.values())[:_LIMIT])


@lru_cache(maxsize=128)
def candidates(presses, chinese):
    if not 1 <= len(presses) <= MAX_PRESSES or any(pair not in PAIRS for pair in presses):
        return ()
    english = _ENGLISH.get(presses, ())
    common_pinyin = _CHINESE.get(presses, ())
    if chinese:
        paths = _paths(presses)
        if len(paths) < 4:
            paths += _paths(presses, True)
        ranked = (*common_pinyin, *(row[1] for row in paths))
        if ranked and len(presses) > 2:
            return tuple(dict.fromkeys(ranked))[:_LIMIT]
    else:
        ranked = (*english, *common_pinyin)
    raw = ("".join(letters) for letters in islice(product(*presses), _LIMIT))
    return tuple(dict.fromkeys((*ranked, *raw)))[:_LIMIT]


class SpellingHistory:
    """Bounded local counts, grouped by language and the exact paired keys."""

    def __init__(self, path):
        self.path = path
        try:
            data = json.loads(path.read_text(encoding="utf8"))
            self.counts = dict(list(data.items())[-256:]) if isinstance(data, dict) else {}
        except (ValueError, OSError):
            self.counts = {}

    @staticmethod
    def _key(presses, chinese):
        return blake2s((str(chinese) + "".join(presses)).encode(), digest_size=12).hexdigest()

    def rank(self, presses, chinese, options):
        counts = self.counts.get(self._key(presses, chinese))
        if not isinstance(counts, dict):
            return options
        learned = {}
        for bits, count in counts.items():
            if (len(bits) == len(presses) and not set(bits) - {"0", "1"}
                    and type(count) is int and count > 0):
                learned["".join(pair[int(i)] for pair, i in zip(presses, bits))] = count
        return tuple(dict.fromkeys((*sorted(learned, key=learned.get, reverse=True), *options)))[:_LIMIT]

    def remember(self, presses, chinese, word):
        key = self._key(presses, chinese)
        bits = "".join(str(pair.index(c)) for pair, c in zip(presses, word.lower(), strict=True))
        counts = self.counts.pop(key, {})
        if not isinstance(counts, dict):
            counts = {}
        old = counts.pop(bits, 0)
        counts[bits] = min(255, old + 1) if type(old) is int else 1
        self.counts[key] = dict(list(counts.items())[-8:])
        if len(self.counts) > 256:
            del self.counts[next(iter(self.counts))]
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self.counts), encoding="utf8")
            tmp.replace(self.path)
        except OSError:
            print("Could not save paired spelling history.", flush=True)

    def clear(self):
        self.counts.clear()
        for path in (self.path, self.path.with_suffix(".tmp")):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                print("Could not remove paired spelling history.", flush=True)
