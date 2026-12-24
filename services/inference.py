"""Judge what services log: is it a problem, and what is the likely cause?

The rules decide, because no trained model beat them (ai/MODELS.md). A model can run next to them
for observation: its answer is stored and shown as such, but changes nothing.
"""

import hashlib
import json
import struct
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

RULES = "rules-1"
FAILED = ("error", "critical")
MEASUREMENTS = ("duration_ms", "cpu_ms", "database_ms", "memory_mb")
# Below this share of votes the model says that it does not know.
CONFIDENT = 0.6
# More than any real measurement in milliseconds or megabytes.
LARGEST = 1e12
MAX_MODEL = 20 * 1024 * 1024


def number(attributes: Mapping, name: str) -> float | None:
    """A measurement, or None if it is missing or cannot be one."""
    value = attributes.get(name)
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value < LARGEST:
        return None
    return value


def cause_of(failed: bool, words: str, values: Mapping[str, float]) -> str:
    """The rule that ai/classify.py compares with the models."""
    if failed:
        return "connection" if "connection" in words else "error"
    if values["memory_mb"] > 0:
        return "memory"
    if values["database_ms"] > values["duration_ms"] / 2:
        return "database"
    return "cpu" if values["cpu_ms"] > values["duration_ms"] / 10 else "latency"


@dataclass(frozen=True)
class Verdict:
    """The answer for one log. Without a symptom there is no problem."""

    symptom: str | None = None
    cause: str | None = None
    reason: str = "Nothing unusual"
    observed_cause: str | None = None
    observed_confidence: float | None = None


class CauseModel:
    """The Random Forest of ai/classify.py, read from JSON.

    JSON holds numbers only. The original file is a pickle, which could run code when loaded.
    """

    def __init__(self, content: bytes):
        if len(content) > MAX_MODEL:
            raise ValueError("the model file is too large")
        data = json.loads(content)
        self.features: list[str] = data["features"]
        self.classes: list[str] = data["classes"]
        self.trees: list[dict[str, list]] = data["trees"]
        self.version = "forest-" + hashlib.sha256(content).hexdigest()[:12]
        if set(self.features) != {*MEASUREMENTS, "failed"} or not self.trees:
            raise ValueError("the model expects other inputs")
        for tree in self.trees:
            self._check(tree)

    def _check(self, tree: dict[str, list]) -> None:
        size = len(tree["feature"])
        if not size or any(len(tree[k]) != size for k in ("threshold", "left", "right", "votes")):
            raise ValueError("a tree is incomplete")
        for node in range(size):
            children = tree["left"][node], tree["right"][node]
            if children == (-1, -1):
                votes = tree["votes"][node]
                if len(votes) != len(self.classes) or not sum(votes) > 0:
                    raise ValueError("a leaf does not match the causes")
            # Children always come later, so walking down a tree must end.
            elif not all(node < child < size for child in children) or not (
                0 <= tree["feature"][node] < len(self.features)
            ):
                raise ValueError("a tree is damaged")

    def predict(self, values: Mapping[str, float]) -> tuple[str, float]:
        """The most likely cause and its share of the votes."""
        # The forest compares 32 bit numbers.
        row = [struct.unpack("f", struct.pack("f", values[name]))[0] for name in self.features]
        votes = [0.0] * len(self.classes)
        for tree in self.trees:
            node = 0
            while tree["left"][node] != -1:
                below = row[tree["feature"][node]] <= tree["threshold"][node]
                node = tree["left" if below else "right"][node]
            leaf = tree["votes"][node]
            total = sum(leaf)
            for place, share in enumerate(leaf):
                votes[place] += share / total
        best = max(range(len(votes)), key=votes.__getitem__)
        return self.classes[best], votes[best] / len(self.trees)


class Analyst:
    """Judges logs with the rules, and with a model for observation if there is one."""

    def __init__(self, threshold: int, model: CauseModel | None = None):
        self.threshold = threshold
        self.model = model

    def judge(self, level: str, message: str, attributes: Mapping) -> Verdict:
        found = {name: number(attributes, name) for name in MEASUREMENTS}
        failed, duration = level in FAILED, found["duration_ms"]
        if not failed and (duration is None or duration < self.threshold):
            return Verdict()
        values = {name: value for name, value in found.items() if value is not None}
        complete = len(values) == len(MEASUREMENTS)
        cause = None
        if failed or complete:
            cause = cause_of(failed, f"{message} {attributes.get('error') or ''}", values)
        observed, confidence = None, None
        if self.model and complete:
            observed, confidence = self.model.predict(values | {"failed": int(failed)})
            observed = observed if confidence >= CONFIDENT else "unknown"
            confidence = round(confidence, 3)
        reason = (
            f"Logged as {level}" if failed else f"Took {duration:g} ms, limit {self.threshold} ms"
        )
        return Verdict("errors" if failed else "latency", cause, reason, observed, confidence)

    def healthy(self, level: str, attributes: Mapping) -> bool:
        """Whether a log proves that work succeeded in time. Most logs prove nothing."""
        duration = number(attributes, "duration_ms")
        return level in ("info", "debug") and duration is not None and duration < self.threshold

    def explain(self, logs: Iterable[dict], opened: int) -> tuple[Verdict, dict] | None:
        """The verdict on the log that shows a problem best: a failure, else the slowest.

        A healthy log ends a problem. `opened` tells which one is meant: the last that had begun.
        """
        chosen: list[tuple[Verdict, dict]] = []
        current: list[tuple[Verdict, dict]] = []
        for log in sorted(logs, key=lambda log: log["at"]):
            if self.healthy(log["level"], log["attributes"]):
                current = []
                continue
            verdict = self.judge(log["level"], log["message"], log["attributes"])
            if verdict.symptom:
                if not current and log["at"] <= opened:
                    chosen = current
                current.append((verdict, log))
        return max(
            chosen,
            key=lambda item: (
                item[0].symptom == "errors",
                number(item[1]["attributes"], "duration_ms") or 0,
            ),
            default=None,
        )

    def methods(self) -> list[dict]:
        rules = {
            "version": RULES,
            "role": "active",
            "description": f"Failures, and work of {self.threshold} ms or more",
        }
        model = {
            "version": self.model.version if self.model else None,
            "role": "observation",
            "description": "Random Forest trained on simulated incidents",
        }
        return [rules, model] if self.model else [rules]
