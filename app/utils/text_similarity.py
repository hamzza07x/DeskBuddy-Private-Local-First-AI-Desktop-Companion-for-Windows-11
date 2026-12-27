"""Small, dependency-free text similarity helpers used for session grouping."""

from __future__ import annotations

import re
from difflib import SequenceMatcher

_TOKEN_RE = re.compile(r"[a-z0-9_+#.-]{2,}")
_STOPWORDS = frozenset(
    """
    a an the and or but if then than that this these those to of in on at for with from by
    is are was were be been being am do does did doing have has had having i me my we our you
    your he she it its they them their as about into over after before while during again
    further once here there when where why how all any both each few more most other some such
    no nor not only own same so too very can will just should now working work works worked
    using use used user users app application screen screenshot visible appears appear currently
    current task activity something look looks like likely probably maybe just still also
    """.split()
)
_SUFFIXES = ("ing", "tion", "ment", "ness", "ers", "er", "ed", "es", "s")


def tokenize(text: str) -> set[str]:
    """Return normalized content tokens (light stemming, stopword removal)."""
    tokens: set[str] = set()
    for raw in _TOKEN_RE.findall((text or "").lower()):
        token = raw.strip("._-")
        if len(token) < 2 or token in _STOPWORDS:
            continue
        for suffix in _SUFFIXES:
            if len(token) > len(suffix) + 3 and token.endswith(suffix):
                token = token[: -len(suffix)]
                break
        if token not in _STOPWORDS and len(token) >= 2:
            tokens.add(token)
    return tokens


def jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def task_similarity(left: str, right: str) -> float:
    """Blend token Jaccard and sequence similarity for short task descriptions."""
    a = tokenize(left)
    b = tokenize(right)
    if not a or not b:
        return 0.0
    jac = jaccard(a, b)
    seq = SequenceMatcher(None, " ".join(sorted(a)), " ".join(sorted(b))).ratio()
    return round(0.7 * jac + 0.3 * seq, 4)


def shared_keywords(left: str, right: str) -> list[str]:
    return sorted(tokenize(left) & tokenize(right))
