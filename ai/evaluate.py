"""Compare all models with the simple methods and decide which may be used.

Run from the project folder: python -m ai.evaluate
A model is approved when it beats every simple method and reaches the project target, both on
validation. Test scores are shown next to it but never decide. Writes ai/reports/evaluation.json.
"""

import json
from dataclasses import dataclass

from ai.datasets import REPORTS

SIMPLE = ("Rule", "Distance from average", "Logistic regression", "Always")


@dataclass(frozen=True)
class Task:
    """What a model is for, how it is judged, and the reports with its scores."""

    name: str
    metric: str
    target: float
    reports: tuple[tuple[str, str], ...]


TASKS = (
    Task("anomaly-bgl", "f1", 0.90, (("anomaly", "bgl"), ("autoencoder", "bgl"))),
    Task(
        "anomaly-hdfs", "f1", 0.90, (("anomaly", "hdfs"), ("autoencoder", "hdfs"), ("lstm", "hdfs"))
    ),
    Task("next-hour-alert", "pr_auc", 0.80, (("forecast", ""), ("lstm", "bgl"))),
    Task("incident-cause", "macro_f1", 0.85, (("classification", "simulator"),)),
)


def numbers(scores: dict) -> dict[str, float]:
    return {
        name: value
        for name, value in scores.items()
        if isinstance(value, int | float) and not isinstance(value, bool)
    }


def judge(task: Task, methods: dict[str, dict]) -> dict:
    """Rank the methods of one task by their validation score."""
    rows = {}
    for name, scores in methods.items():
        # The cause model has no time split. Each service is predicted by the others instead.
        validation = scores.get("validation", scores)
        rows[name] = {
            "simple": name.startswith(SIMPLE),
            "validation": numbers(validation),
            "test": numbers(scores.get("test", {})),
        }
    simple = {n: r["validation"][task.metric] for n, r in rows.items() if r["simple"]}
    models = {n: r["validation"][task.metric] for n, r in rows.items() if not r["simple"]}
    if not simple or not models:
        raise ValueError(f"{task.name} needs at least one simple method and one model")
    best_simple, best_model = max(simple, key=simple.get), max(models, key=models.get)
    beats, reaches = models[best_model] > simple[best_simple], models[best_model] >= task.target
    return {
        "metric": task.metric,
        "target": task.target,
        "best_simple_method": best_simple,
        "best_model": best_model,
        "beats_simple_methods": beats,
        "reaches_target": reaches,
        "approved": beats and reaches,
        "methods": rows,
    }


def evaluate_all(folder=REPORTS) -> dict:
    result = {}
    for task in TASKS:
        methods: dict[str, dict] = {}
        for file, part in task.reports:
            report = json.loads((folder / f"{file}.json").read_text(encoding="utf-8"))
            methods |= (report[part] if part else report)["methods"]
        result[task.name] = judge(task, methods)
    return result


def main() -> None:
    result = evaluate_all()
    text = json.dumps(result, indent=2) + "\n"
    (REPORTS / "evaluation.json").write_text(text, encoding="utf-8")
    for name, row in result.items():
        best, simple = row["best_model"], row["best_simple_method"]
        print(f"{name}: {'approved' if row['approved'] else 'not approved'} ({row['metric']})")
        for method in (best, simple):
            scores = row["methods"][method]
            print(
                f"  {method}: validation {scores['validation'][row['metric']]},"
                f" test {scores['test'].get(row['metric'], '-')}"
            )


if __name__ == "__main__":
    main()
