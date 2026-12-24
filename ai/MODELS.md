# Which model may be used
`.\dvc.ps1 repro` compares all models (reports/evaluation.json) and `.\mlflow.ps1 register` records them in MLflow. `.\mlflow.ps1 ui` shows them on http://127.0.0.1:5055.

A model is approved when it beats every simple method **and** reaches the project target, both on validation. Test scores are shown but never decide.

| Task | Best model | Best simple method | Target | Approved |
|---|---|---|---|---|
| Anomalies in BGL (F1) | Autoencoder, normal rows only: 0.78 | Any FATAL line: 0.82 | 0.90 | No |
| Anomalies in HDFS (F1) | Autoencoder, normal rows only: 0.9990 | List of normal rows: 0.9996 | 0.90 | No |
| Alert in the next hour (PR-AUC) | XGBoost: 0.24 | Logistic regression: 0.19 | 0.80 | No |
| Cause of a simulated incident (macro F1) | Random Forest: 0.997 | Hand-written rule: 1.00 | 0.85 | No |

These are validation scores. The causes have no time split: each service is judged by a model that never saw it.

**No model is approved yet.** On HDFS the autoencoder is ahead on the test period (0.996 against 0.978), but the rule was set before and choosing by test scores would make them worthless. The LSTMs (LSTM.md) change nothing in this table. [COMPARISON.md](COMPARISON.md) has the details. The application should start with the simple methods.

## The registry
- Each task is an experiment and each method a run, with its scores, settings, Git commit and the checksum of dvc.lock.
- The best model of a task has the alias `champion` if it is approved, otherwise `challenger`.
- Registering again adds nothing unless a model or its scores changed. An interrupted run is repeated.
- Everything is stored in .local-mlflow on this computer, outside Git. MLflow's usage reporting is switched off.
- MLflow lives in its own folder (.tools), like DVC. Its tests run with `.\mlflow.ps1 test`; the normal test run skips them.
- Models are stored as pickles, which can run code when loaded. Only load models made on this computer.
