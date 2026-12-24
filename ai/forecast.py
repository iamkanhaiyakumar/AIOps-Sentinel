"""Predict from the logs so far whether the next hour will bring an alert.

Run from the project folder: python -m ai.forecast
XGBoost and simpler methods learn from the training split of BGL. Options, the number of trees and
thresholds are chosen on validation. The test split only gives the final numbers in
ai/reports/forecast.json.
"""

import json
from itertools import product

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from ai.anomaly import MODELS, best_threshold, evaluate, interval
from ai.datasets import REPORTS
from ai.features import PROCESSED

SEEDS = range(5)
HISTORY = (3, 24)
GRID = [
    {"max_depth": depth, "learning_rate": rate, "min_child_weight": weight}
    for depth, rate, weight in product((2, 4), (0.03, 0.1), (1, 10))
]


def add_history(frame: pd.DataFrame) -> pd.DataFrame:
    """Sums over the last hours. Each window ends with the current hour, never later."""
    added = {}
    for name in ("lines", "fatal", "errors", "new_patterns", "alert_now"):
        for hours in HISTORY:
            added[f"{name}_{hours}h"] = frame[name].rolling(hours, min_periods=1).sum()
    return pd.concat([frame, pd.DataFrame(added)], axis=1)


def forest(seed: int = 0, trees: int = 1000, **options) -> XGBClassifier:
    return XGBClassifier(
        n_estimators=trees,
        subsample=0.8,
        colsample_bytree=0.5,
        eval_metric="aucpr",
        tree_method="hist",
        random_state=seed,
        n_jobs=2,
        **options,
    )


def logistic():
    return make_pipeline(StandardScaler(), LogisticRegression(C=0.01, max_iter=5000))


def choose(train: tuple, check: tuple, grid=None) -> tuple[dict, list[dict]]:
    """Try every option. Each stops adding trees when validation no longer improves."""
    tried = []
    for options in grid or GRID:
        model = forest(early_stopping_rounds=50, **options)
        model.fit(*train, eval_set=[check], verbose=False)
        quality = average_precision_score(check[1], model.predict_proba(check[0])[:, 1])
        tried.append(
            {
                **options,
                "trees": int(model.best_iteration) + 1,
                "validation_pr_auc": round(float(quality), 4),
            }
        )
    best = max(tried, key=lambda row: row["validation_pr_auc"])
    return {key: value for key, value in best.items() if key != "validation_pr_auc"}, tried


def compare(frame: pd.DataFrame, features: list[str]) -> tuple[dict, dict]:
    """Score all methods. The frame has one row per hour in time order."""
    known = frame["alert_next"].notna().to_numpy()
    inputs = frame[features].to_numpy(np.float64)
    answer = frame["alert_next"].fillna(0).to_numpy() == 1
    now = frame["alert_now"].to_numpy() > 0
    train, check, test = (
        known & (frame["split"] == name).to_numpy() for name in ("train", "validation", "test")
    )
    day = frame["start"].dt.strftime("%Y-%m-%d").to_numpy()
    report: dict = {
        "features": len(features),
        "test_hours": int(test.sum()),
        "test_alerts": int(answer[test].sum()),
        # The hard and useful part: an alert follows an hour without one.
        "test_alerts_after_a_quiet_hour": int(answer[test & ~now].sum()),
        "methods": {},
    }

    def add(name: str, score: np.ndarray, limit: float | None = None, **extra) -> float:
        limit = best_threshold(score[check], answer[check]) if limit is None else limit
        found = score >= limit
        quiet = test & ~now
        report["methods"][name] = {
            "validation": evaluate(score[check], limit, answer[check]),
            "test": evaluate(score[test], limit, answer[test])
            | {"f1_interval": interval(found[test], answer[test], day[test])},
            "test_after_a_quiet_hour": evaluate(score[quiet], limit, answer[quiet]),
            **extra,
        }
        return limit

    add("Rule: alert now", now.astype(float), 1.0)
    add("Rule: alerts in the last 24 hours", frame["alert_now_24h"].to_numpy(np.float64))
    line = logistic().fit(np.log1p(np.abs(inputs[train])), answer[train])
    chance = line.predict_proba(np.log1p(np.abs(inputs)))[:, 1]
    add("Logistic regression", chance, brier=brier(answer[test], chance[test]))

    options, tried = choose((inputs[train], answer[train]), (inputs[check], answer[check]))
    quality, saved = [], {}
    for seed in SEEDS:
        model = forest(seed, **options).fit(inputs[train], answer[train])
        chance = model.predict_proba(inputs)[:, 1]
        quality.append(round(float(average_precision_score(answer[test], chance[test])), 4))
        if seed == 0:
            limit = add(
                "XGBoost",
                chance,
                options=options,
                tried=tried,
                brier=brier(answer[test], chance[test]),
                most_used_features=most_used(model, features),
            )
            saved = {"model": model, "threshold": limit, "features": features}
    report["methods"]["XGBoost"]["test_pr_auc_by_seed"] = quality
    report["brier_of_always_the_training_rate"] = brier(
        answer[test], np.full(int(test.sum()), answer[train].mean())
    )
    return report, saved


def brier(answer: np.ndarray, chance: np.ndarray) -> float:
    """Mean squared error of the predicted chance: lower is better."""
    return round(float(brier_score_loss(answer, chance)), 4)


def most_used(model: XGBClassifier, features: list[str], count: int = 10) -> dict[str, float]:
    order = np.argsort(model.feature_importances_)[::-1][:count]
    return {features[i]: round(float(model.feature_importances_[i]), 4) for i in order}


def load() -> tuple[pd.DataFrame, list[str]]:
    described = json.loads((REPORTS / "features.json").read_text(encoding="utf-8"))["bgl"]
    frame = pd.read_parquet(PROCESSED / "bgl.parquet")
    before = set(frame)
    frame = add_history(frame)
    history = [name for name in frame if name not in before]
    return frame, [*described["features"], "alert_now", "hours_since_alert", *history]


def main() -> None:
    MODELS.mkdir(parents=True, exist_ok=True)
    report, saved = compare(*load())
    joblib.dump(saved, MODELS / "forecast-bgl.joblib")
    text = json.dumps(report, indent=2) + "\n"
    (REPORTS / "forecast.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
