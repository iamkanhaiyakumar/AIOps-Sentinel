"""Record every evaluated method in MLflow and register the models.

Run from the project folder: .\\mlflow.ps1 register
Each task is an experiment, each method a run. The best model of a task gets the alias "champion"
if ai/evaluate.py approved it, otherwise "challenger". Running it again adds nothing new.
"""

import hashlib
import json
import os
from importlib.metadata import version
from pathlib import Path

# MLflow reports usage to its makers unless told not to. This must happen before the import.
os.environ["MLFLOW_DISABLE_TELEMETRY"] = "true"
os.environ["DO_NOT_TRACK"] = "true"

import joblib  # noqa: E402
import mlflow  # noqa: E402
import numpy as np  # noqa: E402
from mlflow import MlflowClient  # noqa: E402
from mlflow.utils import requirements_utils  # noqa: E402

from ai.anomaly import MODELS  # noqa: E402
from ai.datasets import REPORTS, ROOT  # noqa: E402
from ai.sources import code_version  # noqa: E402
from services.inference import CauseModel  # noqa: E402

STORE = ROOT / ".local-mlflow"
# Which file holds the models of a task, and the name of the model when it holds only one.
FILES = {
    "anomaly-bgl": (("anomaly-bgl", None), ("autoencoder-bgl", None)),
    "anomaly-hdfs": (("anomaly-hdfs", None), ("autoencoder-hdfs", None), ("lstm-hdfs", None)),
    "next-hour-alert": (("forecast-bgl", "XGBoost"), ("lstm-bgl", None)),
    "incident-cause": (("incident-cause", "Random Forest, measurements"),),
}

# MLflow reads every file of every installed package to build this list, which takes minutes with
# many packages. The versions are exact and named below, so these few entries are enough.
requirements_utils._MODULES_TO_PACKAGES = {
    "mlflow": ["mlflow"],
    "cloudpickle": ["cloudpickle"],
    "numpy": ["numpy"],
    "sklearn": ["scikit-learn"],
    "torch": ["torch"],
    "xgboost": ["xgboost"],
}


def connect(store: Path = STORE) -> MlflowClient:
    store.mkdir(parents=True, exist_ok=True)
    address = f"sqlite:///{(store / 'mlflow.db').as_posix()}"
    mlflow.set_tracking_uri(address)
    mlflow.set_registry_uri(address)
    return MlflowClient()


def saved_models(task: str, folder: Path = MODELS) -> dict[str, dict]:
    found = {}
    for file, name in FILES[task]:
        content = joblib.load(folder / f"{file}.joblib")
        found |= {name: content} if name else content
    return found


def fingerprint(*parts: object) -> str:
    """Changes when a model, its scores or its place in the ranking changes."""
    return hashlib.sha256(joblib.hash(parts).encode()).hexdigest()[:16]


def sources() -> dict[str, str]:
    """The code and data behind the models."""
    commit, changed = code_version()
    lock = ROOT / "dvc.lock"
    return {
        "git_commit": commit,
        "uncommitted_changes": str(changed).lower(),
        "dvc_lock_md5": hashlib.md5(lock.read_bytes(), usedforsecurity=False).hexdigest()
        if lock.exists()
        else "unknown",
    }


def packages(*names: str) -> list[str]:
    """Named here, because MLflow would load every model in a new process to find out."""
    return [f"{name}=={version(name)}" for name in names]


def log_model(saved: dict) -> str:
    """Store the model in its own format and return its address."""
    # Loading a pickle can run code. This registry holds only models made on this computer.
    if "weights" in saved:
        import mlflow.pytorch

        from ai import autoencoder, lstm

        network = lstm if "kind" in saved else autoencoder
        return mlflow.pytorch.log_model(
            network.restore(saved),
            name="model",
            serialization_format="pickle",
            pip_requirements=packages("torch", "numpy"),
        ).model_uri
    if type(saved["model"]).__module__.startswith("xgboost"):
        import mlflow.xgboost

        return mlflow.xgboost.log_model(
            saved["model"],
            name="model",
            pip_requirements=packages("xgboost", "scikit-learn", "numpy"),
        ).model_uri
    import mlflow.sklearn

    return mlflow.sklearn.log_model(
        saved["model"],
        name="model",
        serialization_format="cloudpickle",
        pip_requirements=packages("scikit-learn", "numpy", "cloudpickle"),
    ).model_uri


def settings(saved: dict) -> dict:
    """Everything needed to use the model besides the model itself."""
    kept = {key: value for key, value in saved.items() if key not in ("model", "weights")}
    return {k: v.tolist() if isinstance(v, np.ndarray) else v for k, v in kept.items()}


def existing_run(client: MlflowClient, experiment: str, mark: str) -> str | None:
    found = client.search_runs([experiment], f"tags.fingerprint = '{mark}'", max_results=1)
    return found[0].info.run_id if found and found[0].info.status == "FINISHED" else None


def register(client: MlflowClient, task: str, judged: dict, models: dict[str, dict]) -> dict:
    """Record one task. Returns the version of each model and the alias of the best."""
    experiment = client.get_experiment_by_name(task)
    if experiment:
        number = experiment.experiment_id
    else:
        place = Path(mlflow.get_tracking_uri().removeprefix("sqlite:///")).parent / "artifacts"
        number = client.create_experiment(task, (place / task).as_uri())
    if not client.search_registered_models(f"name = '{task}'"):
        client.create_registered_model(task)
    versions: dict[str, str] = {}
    for name, scores in judged["methods"].items():
        saved = models.get(name)
        mark = fingerprint(name, scores, saved and settings(saved), saved and saved.get("weights"))
        known = {
            v.tags.get("fingerprint"): v.version
            for v in client.search_model_versions(f"name = '{task}'")
        }
        if existing_run(client, number, mark):
            if saved:
                versions[name] = str(known[mark])
            continue
        with mlflow.start_run(experiment_id=number, run_name=name) as run:
            mlflow.set_tags(sources() | {"simple_method": str(scores["simple"]).lower()})
            for part in ("validation", "test"):
                mlflow.log_metrics({f"{part}_{k}": v for k, v in scores[part].items()})
            if saved:
                kept = settings(saved)
                mlflow.log_params({k: v for k, v in kept.items() if isinstance(v, int | float)})
                mlflow.log_params(kept.get("options", {}))
                mlflow.log_dict(kept, "settings.json")
                created = client.create_model_version(
                    task,
                    log_model(saved),
                    run.info.run_id,
                    tags={"fingerprint": mark, "method": name},
                )
                versions[name] = str(created.version)
            # Set last, so a run that was interrupted is repeated instead of trusted.
            mlflow.set_tag("fingerprint", mark)
    alias = "champion" if judged["approved"] else "challenger"
    client.delete_registered_model_alias(task, "challenger" if alias == "champion" else "champion")
    client.set_registered_model_alias(task, alias, versions[judged["best_model"]])
    return {"versions": versions, alias: versions[judged["best_model"]]}


def record_drift(client: MlflowClient, report: dict) -> bool:
    """Record the check of the drift detection. Returns False if it is known already."""
    experiment = client.get_experiment_by_name("drift")
    number = experiment.experiment_id if experiment else client.create_experiment("drift")
    mark = fingerprint(report)
    if existing_run(client, number, mark):
        return False
    with mlflow.start_run(experiment_id=number, run_name="Kolmogorov-Smirnov with median"):
        mlflow.set_tags(sources())
        for name in ("bgl", "hdfs"):
            for period, count in report[name]["changed"].items():
                key = f"{name}_changed_{period}".replace(",", "").replace(" ", "_")
                mlflow.log_metric(key, count)
        for service, sizes in report["services"].items():
            for size, rates in sizes.items():
                for factor, rate in rates.items():
                    key = f"{service}_{size}_x{factor}_warned".replace(" ", "_")
                    mlflow.log_metric(key, rate)
        mlflow.set_tag("fingerprint", mark)
    return True


def main() -> None:
    client = connect()
    judged = json.loads((REPORTS / "evaluation.json").read_text(encoding="utf-8"))
    for task, result in judged.items():
        found = register(client, task, result, saved_models(task))
        print(task, json.dumps(found))
        if task == "incident-cause":
            # The name that ai/release.py and the alerts use for the same model.
            content = (MODELS / "incident-cause.json").read_bytes()
            number = found["versions"][FILES[task][0][1]]
            name = CauseModel(content).version
            client.set_model_version_tag(task, number, "application_version", name)
    drift = json.loads((REPORTS / "drift.json").read_text(encoding="utf-8"))
    print("drift", "recorded" if record_drift(client, drift) else "known")


if __name__ == "__main__":
    main()
