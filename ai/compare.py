"""Compare the saved models on the same test rows: quality, uncertainty, speed and size.

Run from the project folder: python -m ai.compare
Every model is loaded from its file and judged again, so this also checks that the files give the
scores of the reports. Writes ai/reports/comparison.json and comparison.png.
"""

import json
import pickle
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import joblib
import numpy as np
from sklearn.metrics import average_precision_score, f1_score

from ai import autoencoder, forecast, lstm
from ai.anomaly import MODELS, Data, Normal, best_threshold, load
from ai.datasets import REPORTS
from ai.evaluate import SIMPLE, evaluate_all
from ai.sequences import windows

DRAWS = 1000
# Reports are rounded to 4 digits.
TOLERANCE = 0.00011


@dataclass
class Method:
    """A way to score rows. Judge gets row numbers and returns one score for each."""

    name: str
    judge: Callable[[np.ndarray], np.ndarray]
    # The score from which a row is reported. Chosen on validation if the file has none.
    threshold: float | None = None
    # What has to be stored to use the method.
    stored: object = None

    @property
    def simple(self) -> bool:
        return self.name.startswith(SIMPLE)


@dataclass
class Contest:
    """Methods for one task, with the answers and the rows that count."""

    metric: str
    answer: np.ndarray
    check: np.ndarray
    test: np.ndarray
    group: np.ndarray
    methods: list[Method]
    # Rows with the same key get the same score and are judged once.
    key: np.ndarray | None = None
    expected: dict[str, float] = field(default_factory=dict)

    def score(self, method: Method, rows: np.ndarray) -> np.ndarray:
        if self.key is None:
            return method.judge(rows)
        _, first, back = np.unique(self.key[rows], return_index=True, return_inverse=True)
        return method.judge(rows[first])[back]


def value(metric: str, answer: np.ndarray, score: np.ndarray, limit: float) -> float:
    if metric == "f1":
        return float(f1_score(answer, score >= limit, zero_division=0))
    return float(average_precision_score(answer, score))


def difference(
    metric: str, answer: np.ndarray, group: np.ndarray, ours: tuple, theirs: tuple
) -> list[float]:
    """95% interval of our value minus theirs. Both are judged on the same drawn groups."""
    names, member = np.unique(group, return_inverse=True)
    draws = np.random.default_rng(0).integers(0, len(names), (DRAWS, len(names)))
    if metric == "f1":

        def values(score: np.ndarray, limit: float) -> np.ndarray:
            found = score >= limit
            hits, marked, actual = (
                np.bincount(member, weights=part, minlength=len(names))[draws].sum(axis=1)
                for part in (found & answer, found, answer)
            )
            return 2 * hits / np.maximum(marked + actual, 1)

        gaps = values(*ours) - values(*theirs)
    else:
        rows = [np.flatnonzero(member == number) for number in range(len(names))]
        gaps = []
        for draw in draws:
            part = np.concatenate([rows[number] for number in draw])
            if answer[part].any():
                gaps.append(
                    average_precision_score(answer[part], ours[0][part])
                    - average_precision_score(answer[part], theirs[0][part])
                )
    return [round(float(edge), 4) for edge in np.quantile(gaps, [0.025, 0.975])]


def speed(method: Method, rows: np.ndarray) -> dict[str, float]:
    """Milliseconds for one row and for a thousand rows together. The best of several tries."""

    def best(part: np.ndarray, tries: int) -> float:
        taken = []
        for _ in range(tries):
            start = time.perf_counter()
            method.judge(part)
            taken.append(time.perf_counter() - start)
        return round(min(taken) * 1000, 3)

    return {"ms_one_row": best(rows[:1], 20), "ms_1000_rows": best(rows[:1000], 3)}


def verdict(edges: list[float]) -> str:
    return "better" if edges[0] > 0 else "worse" if edges[1] < 0 else "no clear difference"


def hold(contest: Contest) -> dict:
    check, test = np.flatnonzero(contest.check), np.flatnonzero(contest.test)
    results: dict[str, dict] = {}
    scores: dict[str, tuple[np.ndarray, float]] = {}
    for method in contest.methods:
        first = contest.score(method, check)
        limit = method.threshold
        if limit is None:
            limit = best_threshold(first, contest.answer[check])
        scores[method.name] = contest.score(method, test), limit
        results[method.name] = {
            "simple": method.simple,
            "validation": round(value(contest.metric, contest.answer[check], first, limit), 4),
            "test": round(value(contest.metric, contest.answer[test], *scores[method.name]), 4),
            **speed(method, test),
            "stored_kb": round(len(pickle.dumps(method.stored)) / 1024, 1),
        }
        expected = contest.expected.get(method.name)
        if expected is not None and abs(expected - results[method.name]["test"]) > TOLERANCE:
            found = results[method.name]["test"]
            raise ValueError(f"{method.name}: the file scores {found}, the report says {expected}")
    simple = {name: row for name, row in results.items() if row["simple"]}
    rival = max(simple, key=lambda name: simple[name]["validation"])
    for name, row in results.items():
        if name != rival:
            edges = difference(
                contest.metric,
                contest.answer[test],
                contest.group[test],
                scores[name],
                scores[rival],
            )
            row["difference_interval"] = edges
            row["against_best_simple"] = verdict(edges)
    return {
        "metric": contest.metric,
        "test_rows": len(test),
        "best_simple_method": rival,
        "methods": results,
    }


def saved(file: str) -> dict:
    return joblib.load(MODELS / f"{file}.joblib")


def rebuild_error(data: Data, kept: dict) -> Callable[[np.ndarray], np.ndarray]:
    model, hours = autoencoder.restore(kept), np.arange(kept["options"]["hours"])
    limit = autoencoder.LIMIT

    def judge(rows: np.ndarray) -> np.ndarray:
        inputs = data.inputs[np.maximum(rows[:, None] - hours, 0)]
        scaled = np.clip((inputs - kept["mean"]) / kept["spread"], -limit, limit)
        return autoencoder.errors(model, scaled.reshape(len(rows), -1).astype(np.float32))

    return judge


def order_surprise(
    blocks: list[np.ndarray], back: np.ndarray, kept: dict
) -> Callable[[np.ndarray], np.ndarray]:
    model, kind = lstm.restore(kept), kept["options"]["score"]
    return lambda rows: lstm.surprise(model, [blocks[number] for number in back[rows]])[kind]


def row_methods(data: Data) -> list[Method]:
    """Everything that judges the feature tables of ai/anomaly.py."""
    train = data.rows("train")
    average = Normal().fit(data.inputs[train])
    normal = np.unique(data.back[train & ~data.anomaly])
    methods = [
        Method(f"Rule: {data.rule_name}", lambda rows: data.rule[rows].astype(float), 1.0),
        Method(
            "Rule: never seen in normal training rows",
            lambda rows: (~np.isin(data.back[rows], normal)).astype(float),
            1.0,
            data.distinct[normal],
        ),
        Method(
            "Distance from average", lambda rows: average.score(data.inputs[rows]), None, average
        ),
    ]
    for name, kept in saved(f"anomaly-{data.name}").items():
        methods.append(
            Method(
                name,
                lambda rows, model=kept["model"]: -model.score_samples(data.inputs[rows]),
                kept["threshold"],
                kept,
            )
        )
    for name, kept in saved(f"autoencoder-{data.name}").items():
        methods.append(Method(name, rebuild_error(data, kept), kept["threshold"], kept))
    return methods


def anomaly_contest(name: str) -> Contest:
    data = load(name)
    methods, key = row_methods(data), None
    if name == "hdfs":
        sequences = lstm.load("hdfs")
        blocks, back = lstm.distinct_blocks(sequences["events"], sequences["offsets"])
        normal = np.unique(back[data.rows("train") & ~data.anomaly])
        methods.append(
            Method(
                "Rule: sequence never seen in normal training blocks",
                lambda rows: (~np.isin(back[rows], normal)).astype(float),
                1.0,
                [blocks[number] for number in normal],
            )
        )
        for title, kept in saved("lstm-hdfs").items():
            judge = order_surprise(blocks, back, kept)
            methods.append(Method(title, judge, kept["threshold"], kept))
        # Equal sequences also have equal counts.
        key = back
    return Contest(
        "f1", data.anomaly, data.rows("validation"), data.rows("test"), data.group, methods, key
    )


def forecast_contest() -> Contest:
    frame, features = forecast.load()
    known = frame["alert_next"].notna().to_numpy()
    answer = frame["alert_next"].fillna(0).to_numpy() == 1
    split = frame["split"].to_numpy()
    inputs = frame[features].to_numpy(np.float64)
    logs = np.log1p(np.abs(inputs))
    now, recent = (frame[c].to_numpy(np.float64) for c in ("alert_now", "alert_now_24h"))
    train = known & (split == "train")
    line = forecast.logistic().fit(logs[train], answer[train])
    trees, network = saved("forecast-bgl"), saved("lstm-bgl")["LSTM"]
    table, model = lstm.load("bgl")["values"], lstm.restore(network)
    methods = [
        Method("Rule: alert now", lambda rows: now[rows], 1.0),
        Method("Rule: alerts in the last 24 hours", lambda rows: recent[rows]),
        Method(
            "Logistic regression", lambda rows: line.predict_proba(logs[rows])[:, 1], None, line
        ),
        Method(
            "XGBoost",
            lambda rows: trees["model"].predict_proba(inputs[rows])[:, 1].astype(np.float64),
            trees["threshold"],
            trees,
        ),
        Method(
            "LSTM",
            lambda rows: lstm.chance(model, windows(table, rows, network["options"]["hours"])),
            network["threshold"],
            network,
        ),
    ]
    day = frame["start"].dt.strftime("%Y-%m-%d").to_numpy()
    check, test = (known & (split == name) for name in ("validation", "test"))
    return Contest("pr_auc", answer, check, test, day, methods)


def draw(result: dict) -> None:
    from matplotlib import pyplot as plt

    from ai.explore import BLUE, GRID, INK, MUTED, SURFACE

    titles = {
        "anomaly-bgl": "Anomalies in BGL (F1)",
        "anomaly-hdfs": "Anomalies in HDFS (F1)",
        "next-hour-alert": "Alert in the next hour, BGL (PR-AUC)",
    }
    heights = [len(row["methods"]) for row in result.values()]
    figure, axes = plt.subplots(
        len(result), 1, figsize=(9, 0.33 * sum(heights) + 2), height_ratios=heights, sharex=True
    )
    for axis, (name, row) in zip(axes, result.items(), strict=True):
        order = sorted(row["methods"].items(), key=lambda item: item[1]["test"])
        for place, (_, method) in enumerate(order):
            color = MUTED if method["simple"] else BLUE
            axis.barh(place, method["test"], height=0.62, color=color)
            axis.text(
                method["test"] + 0.008, place, f"{method['test']:.3f}", va="center", color=INK,
                fontsize=8,
            )  # fmt: skip
        axis.set_yticks(range(len(order)), [title for title, _ in order], color=INK, fontsize=8)
        axis.set_title(titles[name], loc="left", color=INK, fontsize=10)
        axis.set_xlim(0, 1.08)
        axis.set_facecolor(SURFACE)
        axis.spines[["top", "right", "left"]].set_visible(False)
        axis.spines["bottom"].set_color(GRID)
        axis.tick_params(colors=MUTED, length=0, labelsize=8)
        axis.tick_params(axis="y", labelcolor=INK)
    handles = [plt.Rectangle((0, 0), 1, 1, color=color) for color in (BLUE, MUTED)]
    figure.legend(
        handles, ["Trained model", "Simple method"], frameon=False, fontsize=9, ncols=2,
        labelcolor=INK, loc="upper right",
    )  # fmt: skip
    figure.suptitle("Scores on the unseen test period", x=0.01, ha="left", color=INK, fontsize=12)
    figure.tight_layout()
    figure.savefig(REPORTS / "comparison.png", dpi=130, facecolor=SURFACE)
    plt.close(figure)


def main() -> None:
    judged = evaluate_all()
    contests = {
        "anomaly-bgl": anomaly_contest("bgl"),
        "anomaly-hdfs": anomaly_contest("hdfs"),
        "next-hour-alert": forecast_contest(),
    }
    result = {}
    for name, contest in contests.items():
        contest.expected = {
            method: row["test"][contest.metric] for method, row in judged[name]["methods"].items()
        }
        missing = set(contest.expected) ^ {method.name for method in contest.methods}
        if missing:
            raise ValueError(f"{name}: not compared or not reported: {sorted(missing)}")
        result[name] = hold(contest)
    text = json.dumps(result, indent=2) + "\n"
    (REPORTS / "comparison.json").write_text(text, encoding="utf-8")
    draw(result)
    print(text)


if __name__ == "__main__":
    main()
