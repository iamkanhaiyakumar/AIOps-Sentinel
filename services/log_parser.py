"""Group log messages into patterns such as "payment <num> failed after <num>ms".

A small version of the Drain idea: obvious values are masked first, then messages of the same
length that mostly agree share a pattern, and the words that differ become <*>.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

WILDCARD = "<*>"
MAX_TOKENS = 64
# Below this share of equal words, messages keep separate patterns. Merging "job started" with
# "job failed" would hide a symptom, so short messages must match exactly.
SIMILARITY = 0.7

# Order matters: later masks would break up the values matched by earlier ones.
MASKS = [
    (re.compile(pattern, re.IGNORECASE), mask)
    for pattern, mask in (
        (r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", "<id>"),
        (r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,64}(?:\.[\w-]{1,64}){1,4}", "<email>"),
        (
            r"\b\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:[.,]\d+)?)?(?:Z|[+-]\d\d:?\d\d)?)?",
            "<time>",
        ),
        (r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b", "<ip>"),
        (r"\b0x[0-9a-f]+\b", "<hex>"),
        (r"\b(?=[a-f]*\d)(?=\d*[a-f])[0-9a-f]{8,}\b", "<hex>"),
        # Zero-padded addresses such as 00544988 are hex too, even when they have only digits.
        (r"(?<![\w.,:+-])0\d{7}(?![\w.,:-]*\d)\b", "<hex>"),
        (r'"[^"]*"', "<text>"),
        (r"(?<![A-Za-z0-9])[+-]?\d+(?:[.,:]\d+)*|\d+(?:[.,:]\d+)*", "<num>"),
    )
]


def tokenize(message: str) -> list[str]:
    for pattern, mask in MASKS:
        message = pattern.sub(mask, message)
    tokens = message.split()
    if len(tokens) > MAX_TOKENS:
        # The end of a long message, such as a stack trace, varies too much to compare.
        tokens = [*tokens[: MAX_TOKENS - 1], WILDCARD]
    return tokens


@dataclass
class Pattern:
    service: str
    level: str
    tokens: list[str]
    count: int
    first: int
    last: int
    id: int | None = None
    changed: bool = False

    @property
    def template(self) -> str:
        return " ".join(self.tokens)


class PatternSet:
    """The patterns of one workspace. Service and level are part of a pattern's identity."""

    def __init__(self, patterns: Iterable[Pattern] = ()):
        self.groups: dict[tuple[str, str, int], list[Pattern]] = {}
        for pattern in patterns:
            self._group(pattern.service, pattern.level, pattern.tokens).append(pattern)

    def _group(self, service: str, level: str, tokens: list[str]) -> list[Pattern]:
        return self.groups.setdefault((service, level, len(tokens)), [])

    def match(self, service: str, level: str, tokens: list[str]) -> Pattern | None:
        """Return the closest pattern without changing anything, or None for a new kind."""
        best, score = None, -1
        for pattern in self.groups.get((service, level, len(tokens)), []):
            pairs = zip(pattern.tokens, tokens, strict=True)
            equal = sum(ours == theirs != WILDCARD for ours, theirs in pairs)
            if equal > score:
                best, score = pattern, equal
        if best and (best.tokens == tokens or score >= SIMILARITY * len(tokens)):
            return best
        return None

    def assign(self, service: str, level: str, message: str, at: int) -> Pattern:
        """Return the pattern of a message, widening the closest one or adding a new one."""
        tokens = tokenize(message)
        best = self.match(service, level, tokens)
        if best:
            best.tokens = [
                ours if ours == theirs else WILDCARD
                for ours, theirs in zip(best.tokens, tokens, strict=True)
            ]
            best.count += 1
            best.first, best.last = min(best.first, at), max(best.last, at)
        else:
            best = Pattern(service, level, tokens, 1, at, at)
            self._group(service, level, tokens).append(best)
        best.changed = True
        return best

    def changed(self) -> list[Pattern]:
        return [pattern for group in self.groups.values() for pattern in group if pattern.changed]
