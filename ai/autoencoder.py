"""Find anomalies with an autoencoder: rows it cannot rebuild well are unusual.

Run from the project folder: python -m ai.autoencoder
Follows the rules of ai/anomaly.py, on the same rows, so the scores can be compared directly. For
BGL one option also shows the network the hours before, taken from the sequences.
"""

import json

import joblib
import numpy as np
import torch
from sklearn.metrics import average_precision_score
from torch import nn

from ai.anomaly import MODELS, Data, best_threshold, distinct_scores, evaluate, interval, load
from ai.datasets import REPORTS
from ai.sequences import fit_scale, scale

SEEDS = range(3)
STEPS = 2000
BATCH = 256
LIMIT = 10
# Sharing work between threads costs more than it saves for networks this small.
torch.set_num_threads(1)


def network(width: int, size: int) -> nn.Sequential:
    """Squeeze the row through a layer of the given size and rebuild it."""
    return nn.Sequential(
        nn.Linear(width, 64), nn.ReLU(),
        nn.Linear(64, size), nn.ReLU(),
        nn.Linear(size, 64), nn.ReLU(),
        nn.Linear(64, width),
    )  # fmt: skip


def errors(model: nn.Module, inputs: np.ndarray) -> np.ndarray:
    """Mean squared difference between each row and its rebuilt copy."""
    model.eval()
    with torch.no_grad():
        rows = torch.from_numpy(inputs)
        return ((model(rows) - rows) ** 2).mean(dim=1).numpy().astype(np.float64)


def train(rows: np.ndarray, repeats: np.ndarray, size: int, seed: int = 0) -> nn.Module:
    """Learn to rebuild the rows. Each distinct row is drawn as often as it occurs."""
    torch.manual_seed(seed)
    inputs = torch.from_numpy(rows)
    draws = np.random.default_rng(seed).choice(len(rows), (STEPS, BATCH), p=repeats / repeats.sum())
    model = network(rows.shape[1], size)
    optimizer = torch.optim.Adam(model.parameters(), lr=1e-3)
    model.train()
    for draw in torch.from_numpy(draws):
        optimizer.zero_grad()
        batch = inputs[draw]
        nn.functional.mse_loss(model(batch), batch).backward()
        optimizer.step()
    return model


def with_history(values: np.ndarray, hours: int) -> np.ndarray:
    """Each row together with the rows before it. The first rows repeat the earliest one."""
    index = np.arange(len(values))[:, None] - np.arange(hours)
    return values[np.maximum(index, 0)].reshape(len(values), -1)


def grid(name: str) -> list[dict]:
    # Blocks of HDFS are independent of each other, hours of BGL are not.
    hours = (1, 6) if name == "bgl" else (1,)
    return [{"size": size, "hours": count} for size in (4, 16) for count in hours]


def run(data: Data) -> tuple[dict, dict]:
    train_rows, check, test = (data.rows(name) for name in ("train", "validation", "test"))
    scaled = scale(data.inputs, train_rows, LIMIT)
    # Most HDFS rows are identical, so the network sees each distinct one with its frequency.
    distinct = np.empty_like(scaled, shape=(len(data.distinct), scaled.shape[1]))
    distinct[data.back] = scaled
    report: dict = {"methods": {}}
    saved = {}

    def score(rows: np.ndarray, options: dict, seed: int) -> tuple[nn.Module, np.ndarray]:
        if options["hours"] == 1:
            inputs, back = distinct, data.back
        else:
            inputs, back = with_history(scaled, options["hours"]), np.arange(len(scaled))
        repeats = np.bincount(back[rows], minlength=len(inputs))
        model = train(inputs, repeats, options["size"], seed)
        return model, errors(model, inputs)[back]

    for name, rows in (
        ("Autoencoder", train_rows),
        ("Autoencoder, normal rows only", train_rows & ~data.anomaly),
    ):
        tried = []
        for options in grid(data.name):
            _, result = score(rows, options, 0)
            quality = average_precision_score(data.anomaly[check], result[check])
            tried.append({**options, "validation_pr_auc": round(float(quality), 4)})
        best = max(tried, key=lambda row: row["validation_pr_auc"])
        options = {key: best[key] for key in ("size", "hours")}
        f1, quality = [], []
        for seed in SEEDS:
            model, result = score(rows, options, seed)
            limit = best_threshold(result[check], data.anomaly[check])
            final = evaluate(result[test], limit, data.anomaly[test])
            f1.append(final["f1"])
            quality.append(final["pr_auc"])
            if seed == 0:
                found = result >= limit
                report["methods"][name] = {
                    "validation": evaluate(result[check], limit, data.anomaly[check]),
                    "test": final
                    | {"f1_interval": interval(found[test], data.anomaly[test], data.group[test])},
                    "test_distinct_rows": distinct_scores(data, test, found),
                    "options": options | {"tried": tried},
                }
                mean, spread = fit_scale(data.inputs, train_rows)
                saved[name] = {
                    "weights": {key: value.numpy() for key, value in model.state_dict().items()},
                    "options": options,
                    "mean": mean,
                    "spread": spread,
                    "threshold": limit,
                    "features": data.features,
                }
        report["methods"][name]["test_f1_by_seed"] = f1
        report["methods"][name]["test_pr_auc_by_seed"] = quality
    # Learning from normal rows only needs labels, so it must also beat a list of those rows.
    found = never_normal(data, train_rows & ~data.anomaly)
    report["methods"]["Rule: never seen in normal training rows"] = {
        "validation": evaluate(found[check].astype(float), 1, data.anomaly[check]),
        "test": evaluate(found[test].astype(float), 1, data.anomaly[test])
        | {"f1_interval": interval(found[test], data.anomaly[test], data.group[test])},
        "test_distinct_rows": distinct_scores(data, test, found),
    }
    return report, saved


def never_normal(data: Data, normal: np.ndarray) -> np.ndarray:
    """Whether a row differs from every normal training row: what a plain list could tell."""
    return ~np.isin(data.back, np.unique(data.back[normal]))


def restore(saved: dict) -> nn.Module:
    """Rebuild a saved network."""
    width = len(saved["features"]) * saved["options"]["hours"]
    model = network(width, saved["options"]["size"])
    model.load_state_dict({key: torch.from_numpy(v) for key, v in saved["weights"].items()})
    return model


def main() -> None:
    MODELS.mkdir(parents=True, exist_ok=True)
    report = {}
    for name in ("bgl", "hdfs"):
        report[name], saved = run(load(name))
        joblib.dump(saved, MODELS / f"autoencoder-{name}.joblib")
    text = json.dumps(report, indent=2) + "\n"
    (REPORTS / "autoencoder.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
