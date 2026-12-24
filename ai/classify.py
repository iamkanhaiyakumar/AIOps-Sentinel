"""Tell the cause of an incident from its logs.

Run from the project folder: python -m ai.classify
Uses two sources: incidents from our fault simulator, where the cause is known for certain, and
the alert categories and severities of BGL, which are real but describe another system.
"""

import json
from collections import Counter
from collections.abc import Callable, Iterable
from functools import lru_cache

import joblib
import numpy as np
import pandas as pd
from sklearn.decomposition import TruncatedSVD
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
from sklearn.pipeline import make_pipeline

from ai.anomaly import MODELS
from ai.datasets import REPORTS, member
from ai.features import PROCESSED
from ai.incidents import FILE
from services.log_parser import tokenize

MEASUREMENTS = ["duration_ms", "cpu_ms", "database_ms", "memory_mb"]


def text_forest():
    words = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, tokenizer=str.split)
    forest = RandomForestClassifier(200, class_weight="balanced", random_state=0)
    return make_pipeline(words, forest)


def text_embedding(size: int = 50):
    """Dense vectors learned from the training texts (latent semantic analysis)."""
    pieces = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True)
    return make_pipeline(
        pieces,
        TruncatedSVD(size, random_state=0),
        LogisticRegression(C=10, class_weight="balanced", max_iter=2000),
    )


def number_forest():
    return RandomForestClassifier(200, random_state=0)


def worst_log(incident: dict) -> dict:
    """The log that shows the problem: the slowest or failed request."""
    return max(
        incident["logs"],
        key=lambda log: (log["level"] == "error", log["attributes"]["duration_ms"]),
    )


def incident_table(incidents: Iterable[dict]) -> pd.DataFrame:
    rows = []
    for incident in incidents:
        log = worst_log(incident)
        values = log["attributes"]
        rows.append(
            {
                "service": incident["service"],
                "cause": incident["cause"],
                "text": f"{log['level']} {log['message']} {values.get('error', '')}".strip(),
                **{name: values[name] for name in MEASUREMENTS},
                "failed": int(log["level"] == "error"),
            }
        )
    return pd.DataFrame(rows)


def by_hand(row: pd.Series) -> str:
    """What an engineer would write after reading the documentation of the logs."""
    if row["failed"]:
        return "connection" if "connection" in row["text"] else "error"
    if row["memory_mb"] > 0:
        return "memory"
    if row["database_ms"] > row["duration_ms"] / 2:
        return "database"
    return "cpu" if row["cpu_ms"] > row["duration_ms"] / 10 else "latency"


def quality(actual, predicted) -> dict:
    return {
        "accuracy": round(float(accuracy_score(actual, predicted)), 4),
        "macro_f1": round(float(f1_score(actual, predicted, average="macro", zero_division=0)), 4),
    }


def across_services(table: pd.DataFrame, build: Callable, columns) -> np.ndarray:
    """Predict each service with a model that never saw that service."""
    predicted = np.empty(len(table), object)
    for service in table["service"].unique():
        test = (table["service"] == service).to_numpy()
        model = build().fit(table.loc[~test, columns], table.loc[~test, "cause"])
        predicted[test] = model.predict(table.loc[test, columns])
    return predicted


def simulated(table: pd.DataFrame) -> dict:
    causes = sorted(table["cause"].unique())
    numbers = [*MEASUREMENTS, "failed"]
    duration = ["duration_ms", "failed"]
    results = {
        "Rule written by hand": table.apply(by_hand, axis=1).to_numpy(),
        "Random Forest, measurements": across_services(table, number_forest, numbers),
        "Random Forest, only duration and failure": across_services(table, number_forest, duration),
        "Random Forest, text": across_services(table, text_forest, "text"),
        "Embedding, text": across_services(
            table, lambda: text_embedding(min(50, table["text"].nunique())), "text"
        ),
    }
    actual = table["cause"].to_numpy()
    return {
        "incidents": len(table),
        "causes": causes,
        "distinct_texts": int(table["text"].nunique()),
        "most_any_text_model_can_reach": round(
            float(table.groupby("text")["cause"].agg(lambda c: c.value_counts().iloc[0]).sum())
            / len(table),
            4,
        ),
        "methods": {
            name: quality(actual, predicted)
            | {"confusion": confusion_matrix(actual, predicted, labels=causes).tolist()}
            for name, predicted in results.items()
        },
    }


def bgl_texts(
    lines: Iterable[bytes], validation_from: int, test_from: int
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Every distinct text per split with its line count: alerts by category, all by severity."""
    alert_counts: Counter = Counter()
    severity_counts: Counter = Counter()

    @lru_cache(maxsize=50_000)
    def mask(message: bytes) -> str:
        return " ".join(tokenize(message.decode(errors="replace")))

    for line in lines:
        parts = line.rstrip().split(b" ", 9)
        if len(parts) < 9:
            continue
        at = int(parts[1])
        split = "test" if at >= test_from else "validation" if at >= validation_from else "train"
        text = mask(parts[9]) if len(parts) > 9 else ""
        severity_counts[split, parts[8].decode(), text] += 1
        if parts[0] != b"-":
            alert_counts[split, parts[0].decode(), text] += 1
    columns = ["split", "label", "text", "lines"]
    alerts, severities = (
        pd.DataFrame([(*key, count) for key, count in counts.items()], columns=columns)
        for counts in (alert_counts, severity_counts)
    )
    return alerts, severities


def compare_texts(table: pd.DataFrame) -> dict:
    """Learn labels from the training texts and score the later splits."""
    train = table[table["split"] == "train"]
    known_labels, known_texts = set(train["label"]), set(train["text"])
    usual = train.groupby("label")["lines"].sum().idxmax()
    # A text with several labels teaches its most frequent one.
    lessons = train.sort_values("lines", ascending=False, kind="stable").drop_duplicates("text")
    report: dict = {"train_texts": len(lessons), "train_labels": len(known_labels)}
    models = {
        "Random Forest, text": text_forest().fit(lessons["text"], lessons["label"]),
        "Embedding, text": text_embedding().fit(lessons["text"], lessons["label"]),
    }
    for split in ("validation", "test"):
        rows = table[table["split"] == split]
        actual = rows["label"].to_numpy()
        new = ~rows["text"].isin(known_texts).to_numpy()
        predictions = {f"Always {usual}": np.full(len(rows), usual, object)}
        predictions |= {name: model.predict(rows["text"]) for name, model in models.items()}
        report[split] = {
            "texts": len(rows),
            "texts_new_to_the_model": int(new.sum()),
            "texts_of_unknown_label": int((~rows["label"].isin(known_labels)).sum()),
            "methods": {},
        }
        for name, predicted in predictions.items():
            right = predicted == actual
            report[split]["methods"][name] = {
                **quality(actual, predicted),
                "accuracy_new_texts": round(float(right[new].mean()), 4) if new.any() else None,
                "accuracy_by_lines": round(float(np.average(right, weights=rows["lines"])), 4),
            }
    return report


def main() -> None:
    MODELS.mkdir(parents=True, exist_ok=True)
    incidents = incident_table(map(json.loads, FILE.read_text(encoding="utf-8").splitlines()))
    report = {"simulator": simulated(incidents)}
    hours = pd.read_parquet(PROCESSED / "bgl.parquet", columns=["start", "split"])
    starts = hours.groupby("split")["start"].min().map(lambda at: int(at.timestamp()))
    with member("BGL", "BGL.log") as lines:
        alerts, severities = bgl_texts(lines, starts["validation"], starts["test"])
    report["bgl_category"] = compare_texts(alerts)
    report["bgl_severity"] = compare_texts(severities)

    # The model for our own incidents learns from all services once its quality is known.
    columns = [*MEASUREMENTS, "failed"]
    model = number_forest().fit(incidents[columns], incidents["cause"])
    joblib.dump({"model": model, "features": columns}, MODELS / "incident-cause.joblib")
    text = json.dumps(report, indent=2) + "\n"
    (REPORTS / "classification.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
