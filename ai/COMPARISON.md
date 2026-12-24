# All models compared
Made with `.\dvc.ps1 repro`; all numbers are in reports/comparison.json. Every model is loaded from its saved file and judged again on the same test rows. The run stops if a file does not give the score of its report.

![Scores on the unseen test period](reports/comparison.png)

## Is the difference real?
Each method is compared with the best simple method, which is chosen on validation. The interval shows where the difference lies with 95% confidence, drawing whole days (BGL) or groups of 1,000 blocks (HDFS) 1,000 times.

| Task | Best trained model | Best simple method | Difference | Verdict |
|---|---|---|---|---|
| Anomalies in BGL (F1) | Autoencoder, normal rows only: 0.706 | Any FATAL line: 0.871 | -0.24 to -0.08 | The rule is better |
| Anomalies in HDFS (F1) | Autoencoder, normal rows only: 0.996 | List of normal rows: 0.978 | +0.004 to +0.036 | The model is better |
| Alert in the next hour (PR-AUC) | XGBoost: 0.193 | Logistic regression: 0.197 | -0.04 to +0.02 | No clear difference |

The best trained model is the one with the best validation score. The cause of incidents is not included, because it has no test period: see CLASSIFICATION.md.

## Speed and size
Measured once on the development laptop (two cores, busy with other programs), without loading data or network time. Expect other values elsewhere.

| Method | One row | 1,000 rows | Stored size |
|---|---|---|---|
| Rules | under 0.1 ms | under 0.1 ms | 0 to 1,552 KB (lists of known rows) |
| Autoencoder | 0.2 to 0.3 ms | 1.0 to 1.7 ms | 19 to 49 KB |
| XGBoost | 0.4 ms | 2.4 ms | 42 KB |
| LSTM | 0.7 to 0.9 ms | 27 to 32 ms | 13 to 98 KB |
| Isolation Forest | 7 to 10 ms | 12 to 23 ms | 861 to 2,675 KB |

Every method is fast enough for live use. Speed does not decide the choice.

## Choice for the live application
| Task | Use | Reason |
|---|---|---|
| Anomalies in logs like BGL | The FATAL rule | Clearly better than every model |
| Anomalies in logs like HDFS | The list of normal rows; the autoencoder next to it for observation | The autoencoder is better on the test period, but is not approved: on validation it was behind by 0.0006, and the rule for approval was set before |
| Alert in the next hour | Nothing | No method is good enough to show to users |
| Cause of an incident | The hand-written rule | It is simpler and made no error on the simulated incidents |

- **More complex models did not do better.** The LSTM is the most complex one and wins nowhere. The Isolation Forest is the slowest and among the weakest.
- HDFS and BGL are not our services. These models know their events only, so the application needs models trained on its own logs. The method and the approval rule can be reused.
- The test period has now been used for several models. New ideas should be judged on validation, and at the end on new data.
- Task 26 follows this table: rules decide in the application, with the incident-cause forest next to them for observation. See Inference in docs/PLAN.md.
