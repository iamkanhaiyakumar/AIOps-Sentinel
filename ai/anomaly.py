"""Find anomalies with an Isolation Forest and compare it with simpler methods.

Run from the project folder: python -m ai.anomaly
Models learn from the training split, and every choice is made on validation. The test split is
only used for the final numbers in ai/reports/anomaly.json.
"""

import json
from dataclasses import dataclass, field

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import average_precision_score, precision_recall_curve, roc_auc_score

from ai.datasets import REPORTS, ROOT
from ai.explore import scores
from ai.features import PROCESSED

MODELS = ROOT / "data" / "models"
SEEDS = range(5)
TREES = 200
GRID = [
    {"max_samples": samples, "max_features": features}
    for samples in (256, 1024)
    for features in (0.5, 1.0)
]


@dataclass
class Data:
    """One dataset: features on a log scale, answers, and the split and group of each row."""

    name: str
    features: list[str]
    inputs: np.ndarray
    anomaly: np.ndarray
    split: np.ndarray
    # Rows that belong together when estimating uncertainty: days for BGL.
    group: np.ndarray
    rule_name: str
    rule: np.ndarray

    def __post_init__(self) -> None:
        # Most HDFS rows are identical, so each distinct one is scored only once.
        self.distinct, back = np.unique(self.inputs, axis=0, return_inverse=True)
        self.back = back.ravel()

    def rows(self, split: str) -> np.ndarray:
        return self.split == split

    def score(self, model: "Normal | Forest") -> np.ndarray:
        return model.score(self.distinct)[self.back]


@dataclass
class Normal:
    """Statistical baseline: how far a row is from the training average, over all features."""

    mean: np.ndarray = field(default_factory=lambda: np.zeros(0))
    spread: np.ndarray = field(default_factory=lambda: np.zeros(0))

    def fit(self, inputs: np.ndarray) -> "Normal":
        self.mean = inputs.mean(axis=0)
        # A feature that never varied in training would otherwise divide by zero.
        self.spread = np.maximum(inputs.std(axis=0), 0.05)
        return self

    def score(self, inputs: np.ndarray) -> np.ndarray:
        return (((inputs - self.mean) / self.spread) ** 2).mean(axis=1)


class Forest:
    """Isolation Forest whose score grows with the anomaly."""

    def __init__(self, seed: int = 0, **options):
        self.model = IsolationForest(n_estimators=TREES, random_state=seed, **options)

    def fit(self, inputs: np.ndarray) -> "Forest":
        self.model.fit(inputs)
        return self

    def score(self, inputs: np.ndarray) -> np.ndarray:
        return -self.model.score_samples(inputs)


def best_threshold(score: np.ndarray, anomaly: np.ndarray) -> float:
    """The lowest score to report, chosen for the highest F1."""
    precision, recall, limits = precision_recall_curve(anomaly, score)
    total = precision + recall
    f1 = np.divide(2 * precision * recall, total, out=np.zeros_like(total), where=total > 0)
    return float(limits[int(np.argmax(f1[:-1]))])


def evaluate(score: np.ndarray, limit: float, anomaly: np.ndarray) -> dict:
    found = score >= limit
    return {
        **scores(found, anomaly),
        "pr_auc": round(float(average_precision_score(anomaly, score)), 4),
        "roc_auc": round(float(roc_auc_score(anomaly, score)), 4),
        "reported": int(found.sum()),
    }


def interval(found: np.ndarray, anomaly: np.ndarray, group: np.ndarray) -> list[float]:
    """95% interval of F1, drawing whole groups because neighbouring rows are alike."""
    names, member = np.unique(group, return_inverse=True)
    size = len(names)
    hits = np.bincount(member, weights=found & anomaly, minlength=size)
    marked = np.bincount(member, weights=found, minlength=size)
    actual = np.bincount(member, weights=anomaly, minlength=size)
    draws = np.random.default_rng(0).integers(0, size, (2000, size))
    total = (marked[draws] + actual[draws]).sum(axis=1)
    f1 = 2 * hits[draws].sum(axis=1) / np.maximum(total, 1)
    return [round(float(value), 4) for value in np.quantile(f1, [0.025, 0.975])]


def choose(data: Data, train: np.ndarray) -> dict:
    """Pick the forest options with the best validation PR-AUC."""
    check = data.rows("validation")
    tried = []
    for options in GRID:
        model = Forest(**options).fit(data.inputs[train])
        quality = average_precision_score(data.anomaly[check], data.score(model)[check])
        tried.append({**options, "validation_pr_auc": round(float(quality), 4)})
    return max(tried, key=lambda row: row["validation_pr_auc"]) | {"tried": tried}


def run(data: Data) -> tuple[dict, dict]:
    train, check, test = (data.rows(name) for name in ("train", "validation", "test"))
    clean = train & ~data.anomaly
    report: dict = {
        "features": len(data.features),
        "test_rows": int(test.sum()),
        "test_anomalies": int(data.anomaly[test].sum()),
        "methods": {},
    }

    def add(name: str, score: np.ndarray, limit: float, **extra) -> None:
        found = score >= limit
        report["methods"][name] = {
            "validation": evaluate(score[check], limit, data.anomaly[check]),
            "test": evaluate(score[test], limit, data.anomaly[test])
            | {"f1_interval": interval(found[test], data.anomaly[test], data.group[test])},
            "test_distinct_rows": distinct_scores(data, test, found),
            **extra,
        }

    add(f"Rule: {data.rule_name}", data.rule.astype(float), 1.0)
    score = data.score(Normal().fit(data.inputs[train]))
    add("Distance from average", score, best_threshold(score[check], data.anomaly[check]))

    saved: dict = {}
    for name, rows in (
        ("Isolation Forest", train),
        ("Isolation Forest, normal rows only", clean),
    ):
        chosen = choose(data, rows)
        options = {key: chosen[key] for key in GRID[0]}
        f1, quality = [], []
        for seed in SEEDS:
            model = Forest(seed, **options).fit(data.inputs[rows])
            score = data.score(model)
            limit = best_threshold(score[check], data.anomaly[check])
            result = evaluate(score[test], limit, data.anomaly[test])
            f1.append(result["f1"])
            quality.append(result["pr_auc"])
            if seed == 0:
                # The first seed is the reported model, whatever the others score.
                add(name, score, limit, options=chosen)
                saved[name] = {
                    "model": model.model,
                    "threshold": limit,
                    "features": data.features,
                }
        report["methods"][name]["test_f1_by_seed"] = f1
        report["methods"][name]["test_pr_auc_by_seed"] = quality
    return report, saved


def distinct_scores(data: Data, rows: np.ndarray, found: np.ndarray) -> dict:
    """The same scores with each combination of features and answer counted once."""
    table = np.column_stack([data.inputs[rows], data.anomaly[rows]])
    _, first = np.unique(table, axis=0, return_index=True)
    return {
        "rows": len(first),
        **scores(found[rows][first], data.anomaly[rows][first]),
    }


def load(name: str) -> Data:
    described = json.loads((REPORTS / "features.json").read_text(encoding="utf-8"))[name]
    frame = pd.read_parquet(PROCESSED / f"{name}.parquet")
    features = described["features"]
    values = frame[features].to_numpy(np.float64)
    # Counts span from zero to thousands. lines_change is already a difference of logs.
    counts = np.array([feature != "lines_change" for feature in features])
    values[:, counts] = np.log1p(values[:, counts])
    if name == "bgl":
        group = frame["start"].dt.strftime("%Y-%m-%d").to_numpy()
        rule_name, rule = "any FATAL line", frame["fatal"] > 0
    else:
        group = np.arange(len(frame)) // 1000
        # The best single event of the exploration: an unexpected error while deleting.
        rule_name, rule = "event E20", frame["E20"] > 0
    return Data(
        name,
        features,
        values,
        frame[described["label"]].to_numpy() == 1,
        frame["split"].to_numpy(),
        group,
        rule_name,
        rule.to_numpy(),
    )


def main() -> None:
    MODELS.mkdir(parents=True, exist_ok=True)
    report = {}
    for name in ("bgl", "hdfs"):
        report[name], saved = run(load(name))
        joblib.dump(saved, MODELS / f"anomaly-{name}.joblib")
    text = json.dumps(report, indent=2) + "\n"
    (REPORTS / "anomaly.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
