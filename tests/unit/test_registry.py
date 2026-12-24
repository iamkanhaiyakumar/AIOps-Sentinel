"""Needs MLflow, which has its own folder: run .\\mlflow.ps1 test"""

import pytest

pytest.importorskip("mlflow")

import mlflow  # noqa: E402
import numpy as np  # noqa: E402
from sklearn.ensemble import IsolationForest  # noqa: E402

from ai import autoencoder, registry  # noqa: E402
from ai.evaluate import Task, judge  # noqa: E402


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    # Creating the database takes seconds, so the tests share one and use their own task names.
    return registry.connect(tmp_path_factory.mktemp("store"))


@pytest.fixture
def task(request):
    return request.node.name


def saved(seed=0):
    inputs = np.random.default_rng(seed).normal(size=(50, 2))
    forest = IsolationForest(n_estimators=5, random_state=seed).fit(inputs)
    return {"model": forest, "threshold": 0.5, "features": ["a", "b"]}


def judged(forest=0.95):
    scores = {"Rule: x": 0.5, "Forest": forest}
    methods = {n: {"validation": {"f1": v}, "test": {"f1": v}} for n, v in scores.items()}
    return judge(Task("toy", "f1", 0.9, ()), methods)


def test_registered_model_gives_the_same_scores(client, task):
    model = saved()
    result = registry.register(client, task, judged(), {"Forest": model})
    assert result == {"versions": {"Forest": "1"}, "champion": "1"}
    loaded = mlflow.sklearn.load_model(f"models:/{task}@champion")
    inputs = np.random.default_rng(9).normal(size=(20, 2))
    assert (loaded.score_samples(inputs) == model["model"].score_samples(inputs)).all()
    run = client.get_run(client.get_model_version(task, "1").run_id)
    assert run.data.metrics["validation_f1"] == 0.95
    assert run.data.params["threshold"] == "0.5"
    assert len(run.data.tags["git_commit"]) == 40
    kept = mlflow.artifacts.load_dict(f"{run.info.artifact_uri}/settings.json")
    assert kept["features"] == ["a", "b"]


def test_drift_report_is_recorded_once(client):
    changed = {"training, another half": 0, "test": 4}
    report = {
        "services": {"Users": {"20 logs": {"1.0": 0.0, "1.5": 1.0}}},
        "bgl": {"changed": changed},
        "hdfs": {"changed": changed},
    }
    assert registry.record_drift(client, report)
    assert not registry.record_drift(client, report)
    (run,) = client.search_runs([client.get_experiment_by_name("drift").experiment_id])
    assert run.data.metrics["bgl_changed_test"] == 4
    assert run.data.metrics["Users_20_logs_x1.5_warned"] == 1


def test_repeating_adds_nothing_and_a_new_model_adds_a_version(client, task):
    models = {"Forest": saved()}
    first = registry.register(client, task, judged(), models)
    assert registry.register(client, task, judged(), models) == first
    number = client.get_experiment_by_name(task).experiment_id
    assert len(client.search_runs([number])) == 2
    changed = registry.register(client, task, judged(0.96), models)
    assert changed["champion"] == "2"


def test_a_model_that_is_no_longer_approved_loses_the_title(client, task):
    models = {"Forest": saved()}
    registry.register(client, task, judged(), models)
    result = registry.register(client, task, judged(0.7), models)
    assert result["challenger"] == "2"
    assert set(client.get_registered_model(task).aliases) == {"challenger"}


def test_an_interrupted_run_is_repeated(client, task, monkeypatch):
    def fail(_):
        raise RuntimeError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(registry, "log_model", fail)
        with pytest.raises(RuntimeError):
            registry.register(client, task, judged(), {"Forest": saved()})
    assert registry.register(client, task, judged(), {"Forest": saved()})["champion"] == "1"


def test_autoencoder_can_be_loaded(client, task):
    network = autoencoder.network(2, 4)
    model = {
        "weights": {key: value.numpy() for key, value in network.state_dict().items()},
        "options": {"size": 4, "hours": 1},
        "mean": np.zeros(2),
        "spread": np.ones(2),
        "threshold": 1.0,
        "features": ["a", "b"],
    }
    registry.register(client, task, judged(), {"Forest": model})
    loaded = mlflow.pytorch.load_model(f"models:/{task}@champion")
    inputs = np.ones((3, 2), np.float32)
    assert np.allclose(
        autoencoder.errors(loaded, inputs), autoencoder.errors(network, inputs), atol=1e-6
    )
