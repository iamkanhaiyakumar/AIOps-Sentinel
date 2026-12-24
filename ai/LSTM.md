# LSTM: results
An LSTM is a network that reads events one after another and remembers what came before. Made with `.\dvc.ps1 repro`; all numbers are in reports/lstm.json. The data is described in SEQUENCES.md.

## Anomalies in HDFS
The network learns which event usually comes next in a block. A block is as suspicious as its most surprising event.

| Method | Validation F1 | Test F1 (95% interval) | Test PR-AUC |
|---|---|---|---|
| LSTM, normal rows only | 0.93 | 0.78 (0.74 to 0.81) | 0.95 |
| LSTM | 0.88 | 0.71 (0.67 to 0.75) | 0.55 |
| Rule: sequence never seen in normal training blocks | 0.97 | 0.79 (0.75 to 0.82) | 0.65 |
| Autoencoder on the event counts, normal rows only | 0.9990 | **0.996** | 1.00 |

- **The order of events does not help here.** Counting them works better. Several machines write to a block at the same time, so harmless events often change places, and new orders of normal events look suspicious.
- The LSTM misses almost nothing (recall 0.999), but more than a third of its reports are false alarms (precision 0.63).
- Three random seeds gave F1 0.77 to 0.79 for normal rows only, and 0.51 to 0.71 for the other variant, which is therefore unreliable.
- The networks are small and were trained for 1,500 steps, chosen for a two-core laptop. Larger ones or longer training were not tried.

## Alerts in the next hour in BGL
The network reads the last 6 or 24 hours. It is judged on the same 1,030 test hours as the methods in FORECAST.md.

| Method | Validation PR-AUC | Test PR-AUC |
|---|---|---|
| Logistic regression | 0.19 | 0.20 |
| XGBoost | 0.24 | 0.19 |
| LSTM (24 hours) | 0.20 | 0.19 |

- **The order of the hours does not help either.** The three methods cannot be told apart, and the target of 0.80 is far away.
- Three random seeds gave 0.18 to 0.19. The LSTM warns of 12% of the alerts that follow a quiet hour, with 19% of those warnings right.
- This supports the conclusion of FORECAST.md: these hourly logs hold little warning of the next alert.
