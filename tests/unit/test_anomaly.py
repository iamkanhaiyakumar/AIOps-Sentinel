from dataclasses import replace

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")

from ai import anomaly as module  # noqa: E402
from ai.anomaly import (  # noqa: E402
    Data,
    Forest,
    Normal,
    best_threshold,
    evaluate,
    interval,
    run,
)


@pytest.fixture(autouse=True)
def small(monkeypatch):
    monkeypatch.setattr(module, "TREES", 20)
    monkeypatch.setattr(module, "SEEDS", range(2))
    options = [{"max_samples": size, "max_features": 1.0} for size in (64, 256)]
    monkeypatch.setattr(module, "GRID", options)


def example(shift=0.0):
    """Normal rows near zero with a few far away, in time order."""
    random = np.random.default_rng(1)
    inputs = random.normal(size=(1000, 3))
    anomaly = np.zeros(1000, bool)
    anomaly[::20] = True
    inputs[anomaly] += 8
    split = np.array(["train"] * 600 + ["validation"] * 200 + ["test"] * 200)
    inputs[split == "test"] += shift
    group = np.arange(1000) // 10
    return Data("toy", list("abc"), inputs, anomaly, split, group, "none", np.zeros(1000, bool))


def test_threshold_separates_the_scores():
    score, anomaly = np.array([0.1, 0.2, 0.8, 0.9]), np.array([0, 0, 1, 1], bool)
    assert best_threshold(score, anomaly) == 0.8
    assert evaluate(score, 0.8, anomaly)["f1"] == 1


def test_models_score_far_rows_higher():
    data = example()
    train = data.rows("train")
    for model in (Normal(), Forest()):
        score = model.fit(data.inputs[train]).score(data.inputs)
        assert evaluate(score, 0, data.anomaly)["roc_auc"] > 0.99


def test_a_constant_feature_does_not_break_the_baseline():
    score = Normal().fit(np.zeros((5, 2))).score(np.array([[0.0, 0.0], [1.0, 0.0]]))
    assert np.isfinite(score).all() and score[1] > score[0] == 0


def test_repeated_rows_get_the_score_of_their_values():
    data = example()
    data = replace(data, inputs=np.round(data.inputs))
    model = Forest().fit(data.inputs)
    assert len(data.distinct) < len(data.inputs)
    assert np.allclose(data.score(model), model.score(data.inputs))


def test_report_and_saved_model():
    report, saved = run(example())
    forest = report["methods"]["Isolation Forest"]
    assert forest["test"]["f1"] > 0.95
    assert len(forest["test_f1_by_seed"]) == 2
    assert report["methods"]["Rule: none"]["test"]["f1"] == 0
    assert report["test_anomalies"] == 10
    assert saved["Isolation Forest"]["features"] == ["a", "b", "c"]


def test_the_test_period_never_influences_a_choice():
    calm, moved = run(example())[0], run(example(shift=5.0))[0]
    for name, method in calm["methods"].items():
        assert method["validation"] == moved["methods"][name]["validation"]
        assert method.get("options") == moved["methods"][name].get("options")
    assert calm != moved


def test_interval_contains_the_score():
    anomaly = np.tile([True, False, False, False], 100)
    found = anomaly.copy()
    found[::16] = False
    f1 = evaluate(found.astype(float), 1, anomaly)["f1"]
    low, high = interval(found, anomaly, np.arange(400) // 4)
    assert low < f1 < high
    assert high <= 1
