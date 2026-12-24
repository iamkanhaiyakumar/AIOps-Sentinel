"""How well does the drift check of the application work?

Run from the project folder: python -m ai.drift
First on healthy work of the demo services: how often does it warn although nothing changed, and
how often does it notice work that became slower? Then on BGL and HDFS, whose later periods are
known to differ (ai/FEATURES.md).
"""

import json

import numpy as np
import pandas as pd

from ai.datasets import REPORTS
from ai.features import PROCESSED
from ai.incidents import FILE
from services.drift import CHANGE, ENOUGH, compare

REPEATS = 2000
SLOWER = (1.0, 1.1, 1.25, 1.5, 2.0)
SIZES = (ENOUGH, 50)
# Enough rows for a stable answer. The limit of the test adapts to the number.
ROWS = 1000


def warning_rate(values: np.ndarray, slower: float, size: int, seed: int = 0) -> float:
    """How often `size` logs, made slower by a factor, are told apart from the others."""
    random = np.random.default_rng(seed)
    warnings = 0
    for _ in range(REPEATS):
        mixed = random.permutation(values)
        warnings += compare(mixed[size:].tolist(), (mixed[:size] * slower).tolist()).shifted
    return warnings / REPEATS


def changed_inputs(before: pd.DataFrame, after: pd.DataFrame) -> list[str]:
    return [c for c in before if compare(before[c].tolist(), after[c].tolist()).shifted]


def periods(table: pd.DataFrame, features: list[str], seed: int = 0) -> dict:
    """Compare two random halves of the training rows, then training with the later periods."""
    parts = {name: rows[features].astype(float) for name, rows in table.groupby("split")}
    train = parts["train"].sample(frac=1, random_state=seed)
    half = min(ROWS, len(train) // 2)
    found = {"training, another half": changed_inputs(train[:half], train[half : 2 * half])}
    for name in ("validation", "test"):
        rows = parts[name].sample(min(ROWS, len(parts[name])), random_state=seed)
        found[name] = changed_inputs(train[:half], rows)
    return {
        "inputs": len(features),
        "changed": {name: len(changed) for name, changed in found.items()},
        "examples": found["test"][:10],
    }


def healthy_durations(incidents: list[dict]) -> dict[str, np.ndarray]:
    rows: dict[str, list[float]] = {}
    for incident in incidents:
        for log in incident["logs"]:
            if log["level"] == "info":
                rows.setdefault(incident["service"], []).append(log["attributes"]["duration_ms"])
    return {service: np.array(values, float) for service, values in rows.items()}


def main() -> None:
    incidents = [json.loads(line) for line in FILE.read_text(encoding="utf-8").splitlines()]
    report: dict = {"smallest_change": CHANGE, "repeats": REPEATS, "services": {}}
    for service, values in healthy_durations(incidents).items():
        report["services"][service] = {
            f"{size} logs": {str(f): warning_rate(values, f, size) for f in SLOWER}
            for size in SIZES
        }
    known = json.loads((REPORTS / "features.json").read_text(encoding="utf-8"))
    for name in ("bgl", "hdfs"):
        table = pd.read_parquet(PROCESSED / f"{name}.parquet")
        report[name] = periods(table, [c for c in known[name]["features"] if c in table])
    text = json.dumps(report, indent=2) + "\n"
    (REPORTS / "drift.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
