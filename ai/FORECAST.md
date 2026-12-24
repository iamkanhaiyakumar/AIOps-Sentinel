# Predicting the next hour: first results
**With these logs, alerts can hardly be predicted an hour ahead.** Made with `.\dvc.ps1 repro`; all numbers are in reports/forecast.json.

The question is whether the next hour of BGL brings an alert. XGBoost sees the hourly features, whether there is an alert now, the hours since the last one, and sums over the last 3 and 24 hours. Options, the number of trees and thresholds are chosen on validation. The test period has 1,030 hours, 109 of them followed by an alert.

| Method | Validation PR-AUC | Test PR-AUC | Test F1 (95% interval) |
|---|---|---|---|
| Rule: alert now | 0.15 | 0.14 | 0.25 (0.16 to 0.33) |
| Rule: alerts in the last 24 hours | 0.13 | 0.12 | 0.21 (0.17 to 0.25) |
| Logistic regression | 0.19 | 0.20 | 0.27 (0.19 to 0.34) |
| XGBoost | 0.24 | 0.19 | 0.26 (0.17 to 0.34) |

Guessing at random gives a PR-AUC of about 0.11. Five random seeds of XGBoost gave 0.19 to 0.21.

- **XGBoost is no better than logistic regression on the test period**, and only a little better than the rules. The project target of 0.80 is far away.
- **It misses the alerts that matter.** 82 of the 109 alerts follow an hour without one. XGBoost warns of 2% of those.
- The chances it gives are hardly better than always naming the training average (Brier score 0.093 against 0.096).
- The features most used are recent alerts, so it mostly learns that alerts come in groups.

BGL failures often start without a warning in the log, and one row per hour hides what happens within it. The application must not show this as a failure forecast. An LSTM finds no more in the order of the hours (LSTM.md). Measurements such as memory and latency of our own services are the more promising source.
