"""Do the logs of a workspace still look like the ones the model learned from?

A drifted model can be wrong without any error. These checks cannot prove that it is wrong, only
that its test scores no longer say much.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from services.inference import MEASUREMENTS, Analyst, number
from services.log_parser import PatternSet, tokenize
from services.releases import Reference

# Fewer logs would make every check a guess.
ENOUGH = 20
# Largest acceptable share of logs that are new, out of range or judged differently.
SHARE = 0.10
# Smallest change of the median that matters. With many logs even 1 ms would be "significant".
CHANGE = 0.20
# Kolmogorov-Smirnov: equal distributions exceed this in about 1 of 100 comparisons.
CRITICAL = 1.628


@dataclass(frozen=True)
class Shift:
    distance: float
    limit: float
    before: float
    after: float

    @property
    def shifted(self) -> bool:
        difference = abs(self.after - self.before)
        return self.distance > self.limit and difference > CHANGE * abs(self.before)


def compare(before: Sequence[float], after: Sequence[float]) -> Shift:
    """Two-sample Kolmogorov-Smirnov distance: the largest gap between the two distributions."""
    first, second = sorted(before), sorted(after)
    sizes = len(first), len(second)
    if not all(sizes):
        raise ValueError("both samples need values")
    i = j = 0
    distance = 0.0
    while i < sizes[0] and j < sizes[1]:
        value = min(first[i], second[j])
        while i < sizes[0] and first[i] == value:
            i += 1
        while j < sizes[1] and second[j] == value:
            j += 1
        distance = max(distance, abs(i / sizes[0] - j / sizes[1]))
    limit = CRITICAL * math.sqrt(sum(sizes) / (sizes[0] * sizes[1]))
    return Shift(distance, limit, median(first), median(second))


def share_check(name: str, found: int, logs: int) -> dict:
    """At most a tenth of the logs may be unusual."""
    share = found / logs if logs else None
    status = "unknown" if logs < ENOUGH else "drift" if share > SHARE else "ok"
    return {"check": name, "service": None, "status": status, "logs": logs, "share": share}


def duration_check(service: str, before: list[float], after: list[float]) -> dict:
    result = {"check": "duration", "service": service, "status": "unknown", "logs": len(after)}
    if len(after) < ENOUGH or len(before) < ENOUGH:
        return result
    shift = compare(before, after)
    return result | {
        "status": "drift" if shift.shifted else "ok",
        "before_ms": shift.before,
        "after_ms": shift.after,
    }


def check(reference: Reference, analyst: Analyst, logs: list[dict]) -> dict:
    """Compare recent logs with the training data. Every check needs enough logs to answer."""
    known = PatternSet()
    for service, level, message in reference.messages:
        known.assign(service, level, message, 0)
    new = outside = different = problems = judged = 0
    durations: dict[str, list[float]] = {service: [] for service in reference.durations}
    for log in logs:
        service, level, values = log["service"], log["level"], log["attributes"]
        new += known.match(service, level, tokenize(log["message"])) is None
        if analyst.healthy(level, values):
            durations.setdefault(service, []).append(number(values, "duration_ms") or 0)
            continue
        verdict = analyst.judge(level, log["message"], values)
        found = {name: number(values, name) for name in MEASUREMENTS}
        if not verdict.symptom or None in found.values():
            continue
        problems += 1
        outside += any(
            not low <= (found[name] or 0) <= high
            for name, (low, high) in reference.ranges.items()
            if name in found
        )
        if verdict.observed_cause:
            judged += 1
            different += verdict.observed_cause != verdict.cause
    checks = [
        share_check("messages", new, len(logs)),
        share_check("inputs", outside, problems),
        share_check("agreement", different, judged),
        *(
            duration_check(service, reference.durations.get(service, []), values)
            for service, values in sorted(durations.items())
        ),
    ]
    states = {row["status"] for row in checks}
    status = "drift" if "drift" in states else "ok" if "ok" in states else "unknown"
    return {"status": status, "logs": len(logs), "checks": checks}
