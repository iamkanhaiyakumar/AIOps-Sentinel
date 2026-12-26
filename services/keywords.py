"""Finds passages by their words (BM25). Works without Qdrant and without a model."""

import math
import re
from collections import Counter

WORD = re.compile(r"\w+")
# Words that say nothing about the subject of a question.
COMMON = frozenset(
    """a about after all also am an and any are as at be because been before but by can could did do
    does for from get had has have how i if in into is it its just let many may me more my no not
    now of on only or our out over see shall she should so some than that the their them then there
    these they this those to too up us was we were what when where which while who why will with
    would you your""".split()
)
QUESTION_WORDS = 32
LONGEST = 64


def terms(text: str) -> list[str]:
    """Lower case words in a simple base form, so that "queries" and "query" agree."""
    found = []
    for word in WORD.findall(text.lower()):
        if word in COMMON or len(word) > LONGEST:
            continue
        found.append(base(word))
        if "_" in word:
            found += [base(part) for part in word.split("_") if part and part not in COMMON]
    return found


def base(word: str) -> str:
    if "_" in word:
        return word
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def rank(
    found: list[tuple[str, str, int, int]], passages: int, average: float, limit: int
) -> list[str]:
    """BM25 with the usual constants. `found` has the part, term, count and length of the part."""
    seen = Counter(term for _, term, _, _ in found)
    scores: dict[str, float] = {}
    for part, term, count, length in found:
        rarity = math.log(1 + (passages - seen[term] + 0.5) / (seen[term] + 0.5))
        weight = count * 2.5 / (count + 1.5 * (0.25 + 0.75 * length / average))
        scores[part] = scores.get(part, 0) + rarity * weight
    return sorted(scores, key=lambda part: (-scores[part], part))[:limit]
