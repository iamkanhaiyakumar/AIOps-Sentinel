"""Write the cause model as plain JSON for the application.

Run from the project folder: python -m ai.export
The application then needs neither scikit-learn nor a pickle, which could run code when loaded.
Every answer is compared with the original model before the file is written.
"""

import json

import joblib
import numpy as np

from ai.anomaly import MODELS
from ai.classify import incident_table
from ai.incidents import FILE
from services.inference import CauseModel


def as_json(model, features: list[str]) -> bytes:
    trees = []
    for estimator in model.estimators_:
        tree = estimator.tree_
        trees.append(
            {
                "feature": tree.feature.tolist(),
                "threshold": tree.threshold.tolist(),
                "left": tree.children_left.tolist(),
                "right": tree.children_right.tolist(),
                "votes": tree.value[:, 0, :].tolist(),
            }
        )
    content = {"features": features, "classes": model.classes_.tolist(), "trees": trees}
    return json.dumps(content, separators=(",", ":")).encode()


def compare(model, features: list[str], exported: CauseModel, rows: np.ndarray) -> float:
    """The largest difference between the confidence of both. Fails if an answer differs."""
    chances = model.predict_proba(rows)
    largest = 0.0
    for row, chance in zip(rows, chances, strict=True):
        cause, confidence = exported.predict(dict(zip(features, row.tolist(), strict=True)))
        place = exported.classes.index(cause)
        largest = max(largest, abs(chance.max() - chance[place]), abs(chance[place] - confidence))
    if largest > 1e-9:
        raise ValueError(f"the exported model differs by {largest}")
    return largest


def main() -> None:
    saved = joblib.load(MODELS / "incident-cause.joblib")
    model, features = saved["model"], saved["features"]
    lines = FILE.read_text(encoding="utf-8").splitlines()
    known = incident_table(map(json.loads, lines))[features].to_numpy(np.float64)
    # Values the model never saw must agree too.
    random = np.random.default_rng(0)
    other = np.column_stack(
        [random.integers(0, int(top) * 2 + 2, 500) for top in known.max(axis=0)]
    ).astype(np.float64)
    content = as_json(model, features)
    exported = CauseModel(content)
    compare(model, features, exported, np.vstack([known, other]))
    (MODELS / "incident-cause.json").write_bytes(content)
    print(f"{exported.version}: {len(exported.trees)} trees, {len(content) // 1024} KB")


if __name__ == "__main__":
    main()
