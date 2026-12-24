import json

import pytest

from services.inference import Analyst, CauseModel, number

USUAL = {"duration_ms": 1820, "cpu_ms": 0, "database_ms": 50, "memory_mb": 0}
FEATURES = ["duration_ms", "cpu_ms", "database_ms", "memory_mb", "failed"]


def content(**changes):
    """One question: did it use more than 500 ms of processor time?"""
    tree = {
        "feature": [1, -2, -2],
        "threshold": [500.0, -2.0, -2.0],
        "left": [1, -1, -1],
        "right": [2, -1, -1],
        "votes": [[1, 1], [1, 3], [9, 1]],
    }
    model = {"features": FEATURES, "classes": ["cpu", "latency"], "trees": [tree | changes]}
    return json.dumps(model).encode()


@pytest.mark.parametrize(
    ("level", "message", "changes", "expected"),
    [
        ("warning", "work exceeded its time budget", {}, ("latency", "latency")),
        ("warning", "slow", {"cpu_ms": 900}, ("latency", "cpu")),
        ("warning", "slow", {"memory_mb": 64}, ("latency", "memory")),
        ("warning", "slow", {"database_ms": 1700}, ("latency", "database")),
        ("error", "connection to dependency failed", {}, ("errors", "connection")),
        ("critical", "unhandled error", {}, ("errors", "error")),
        ("info", "work completed", {"duration_ms": 500}, ("latency", "latency")),
        ("info", "work completed", {"duration_ms": 499}, (None, None)),
        ("warning", "disk is filling up", {"duration_ms": None}, (None, None)),
        # Slow, but without the measurements no cause can be named.
        ("warning", "slow", {"cpu_ms": None}, ("latency", None)),
    ],
)
def test_rules(level, message, changes, expected):
    verdict = Analyst(500).judge(level, message, USUAL | changes)
    assert (verdict.symptom, verdict.cause) == expected
    assert verdict.observed_cause is None


def test_strange_measurements_are_ignored():
    for value in (True, "1820", -5, 1e300, float("nan"), None, 10**400):
        assert number({"duration_ms": value}, "duration_ms") is None
        assert Analyst(500).judge("info", "x", USUAL | {"duration_ms": value}).symptom is None


def test_only_measured_success_counts_as_healthy():
    analyst = Analyst(500)
    assert analyst.healthy("info", {"duration_ms": 80})
    assert not analyst.healthy("info", {})
    assert not analyst.healthy("info", {"duration_ms": 900})
    assert not analyst.healthy("error", {"duration_ms": 80})


def test_the_model_observes_but_never_decides():
    analyst = Analyst(500, CauseModel(content()))
    verdict = analyst.judge("warning", "slow", USUAL | {"cpu_ms": 501, "memory_mb": 64})
    assert verdict.cause == "memory"
    assert (verdict.observed_cause, verdict.observed_confidence) == ("cpu", 0.9)
    assert [method["role"] for method in analyst.methods()] == ["active", "observation"]


def test_an_unsure_model_says_so():
    model = CauseModel(content(votes=[[1, 1], [1, 1], [1, 1]]))
    verdict = Analyst(500, model).judge("warning", "slow", USUAL)
    assert (verdict.observed_cause, verdict.observed_confidence) == ("unknown", 0.5)


@pytest.mark.parametrize(
    "changes",
    [
        {"left": [0, -1, -1]},
        {"right": [3, -1, -1]},
        {"feature": [5, -2, -2]},
        {"votes": [[1, 1], [1], [1, 1]]},
        {"votes": [[1, 1], [0, 0], [1, 1]]},
        {"threshold": [1.0]},
    ],
)
def test_damaged_models_are_refused(changes):
    with pytest.raises(ValueError):
        CauseModel(content(**changes))


def entry(at, level="warning", message="slow", **changes):
    return {"at": at, "level": level, "message": message, "attributes": USUAL | changes}


def test_the_clearest_log_explains_a_problem():
    logs = [entry(1), entry(3, duration_ms=4000), entry(2, "error", "unhandled error")]
    verdict, evidence = Analyst(500).explain(logs, 1)
    assert verdict.cause == "error" and evidence is logs[2]


def test_a_healthy_log_separates_two_problems():
    logs = [
        entry(1, cpu_ms=900),
        entry(2, "info", duration_ms=80),
        entry(3, memory_mb=64),
        entry(5, duration_ms=2500, memory_mb=64),
    ]
    analyst = Analyst(500)
    assert analyst.explain(logs, 1)[0].cause == "cpu"
    # The slowest log of the second problem, also when it came after the opening.
    assert analyst.explain(logs, 4)[1] is logs[3]
    assert analyst.explain(logs, 0) is None
    assert analyst.explain(logs[1:2], 9) is None


def test_export_gives_the_answers_of_the_forest():
    np = pytest.importorskip("numpy")
    ensemble = pytest.importorskip("sklearn.ensemble")
    pytest.importorskip("xgboost")
    from ai.export import as_json, compare

    random = np.random.default_rng(0)
    rows = random.random((200, 5)) * 100
    causes = np.where(rows[:, 1] > 50, "cpu", np.where(rows[:, 3] > 50, "memory", "latency"))
    forest = ensemble.RandomForestClassifier(10, random_state=0).fit(rows, causes)
    exported = CauseModel(as_json(forest, FEATURES))
    assert compare(forest, FEATURES, exported, random.random((100, 5)) * 100) < 1e-9
    exported.trees = exported.trees[:1]
    with pytest.raises(ValueError):
        compare(forest, FEATURES, exported, rows)
