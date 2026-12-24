import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")
pytest.importorskip("torch")

from ai import autoencoder  # noqa: E402
from ai.anomaly import Data, evaluate  # noqa: E402
from ai.autoencoder import errors, never_normal, restore, run, train, with_history  # noqa: E402


@pytest.fixture(autouse=True)
def small(monkeypatch):
    monkeypatch.setattr(autoencoder, "SEEDS", range(2))
    monkeypatch.setattr(autoencoder, "STEPS", 300)


def example(name="hdfs", shift=0.0):
    """In normal rows the columns move together. Anomalies break that link, not the range."""
    random = np.random.default_rng(1)
    base = random.normal(size=(1000, 1))
    inputs = base * np.array([[1.0, -1.0, 2.0, 1.0]]) + random.normal(0, 0.05, (1000, 4))
    anomaly = np.zeros(1000, bool)
    anomaly[::20] = True
    inputs[anomaly, 1] *= -1
    split = np.array(["train"] * 600 + ["validation"] * 200 + ["test"] * 200)
    inputs[split == "test"] += shift
    return Data(
        name, list("abcd"), inputs, anomaly, split, np.arange(1000) // 10, "none", np.zeros(1000)
    )


def test_broken_relations_are_hard_to_rebuild():
    data = example()
    inputs = data.inputs.astype(np.float32)
    model = train(inputs, data.rows("train") & ~data.anomaly, 4)
    assert evaluate(errors(model, inputs), 0, data.anomaly)["roc_auc"] > 0.9


def test_training_is_repeatable():
    inputs = example().inputs[:200].astype(np.float32)
    first, second = (errors(train(inputs, np.ones(200), 4, seed=5), inputs) for _ in range(2))
    assert np.allclose(first, second)


def test_repeats_count_as_weight():
    rows = np.array([[1.0, 0], [0, 1.0]], np.float32)
    common, rare = errors(train(rows, np.array([99, 1]), 1), rows)
    assert common < rare


def test_history_never_looks_ahead():
    rows = with_history(np.array([[1.0], [2], [3]]), 2)
    assert rows.tolist() == [[1, 1], [2, 1], [3, 2]]


def test_report_and_saved_model():
    data = example("bgl")
    report, saved = run(data)
    method = report["methods"]["Autoencoder, normal rows only"]
    assert len(method["options"]["tried"]) == 4
    assert len(method["test_f1_by_seed"]) == 2
    kept = saved["Autoencoder, normal rows only"]
    inputs = np.clip((data.inputs - kept["mean"]) / kept["spread"], -10, 10).astype(np.float32)
    inputs = with_history(inputs, kept["options"]["hours"])
    test = data.rows("test")
    found = errors(restore(kept), inputs[test]) >= kept["threshold"]
    assert int(found.sum()) == method["test"]["reported"]


def test_the_test_period_never_influences_a_choice():
    calm, moved = (run(example(shift=shift))[0]["methods"] for shift in (0.0, 5.0))
    for name in calm:
        assert calm[name]["validation"] == moved[name]["validation"]
        assert calm[name].get("options") == moved[name].get("options")
    assert calm != moved


def test_list_of_normal_rows():
    inputs = np.array([[1.0], [2], [1], [2], [3]])
    anomaly = np.array([False, True, False, False, False])
    data = Data(
        "x", ["a"], inputs, anomaly, np.array(["train"] * 2 + ["test"] * 3), anomaly, "", anomaly
    )
    normal = data.rows("train") & ~anomaly
    assert never_normal(data, normal).tolist() == [False, True, False, True, True]
