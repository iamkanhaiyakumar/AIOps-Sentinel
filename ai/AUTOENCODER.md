# Autoencoder: results
An autoencoder is a small neural network that squeezes a row through a narrow layer and rebuilds it. Rows it rebuilds badly are unusual. Made with `.\dvc.ps1 repro`; all numbers are in reports/autoencoder.json.

Rows, splits and rules are those of ANOMALY.md, so the scores can be compared directly. "Normal rows only" leaves the known anomalies out of training, so it needs labels.

| BGL, 109 of 1,031 test hours have an alert | Validation F1 | Test F1 (95% interval) | Test PR-AUC |
|---|---|---|---|
| **Rule: any FATAL line** | 0.82 | **0.87** (0.81 to 0.92) | 0.77 |
| Autoencoder, normal rows only | 0.78 | 0.71 (0.64 to 0.78) | 0.81 |
| Autoencoder | 0.60 | 0.64 (0.56 to 0.71) | 0.69 |
| Isolation Forest | 0.71 | 0.59 (0.50 to 0.68) | 0.79 |

| HDFS, 1,679 of 115,013 test blocks are anomalous | Validation F1 | Test F1 (95% interval) | Test PR-AUC |
|---|---|---|---|
| **Autoencoder, normal rows only** | 0.9990 | **0.996** (0.991 to 0.999) | 1.00 |
| Rule: never seen in normal training rows | 0.9996 | 0.978 (0.961 to 0.991) | 0.96 |
| Distance from average | 0.96 | 0.87 (0.84 to 0.90) | 0.94 |
| Autoencoder | 0.95 | 0.87 (0.83 to 0.90) | 0.71 |
| Isolation Forest | 0.83 | 0.52 (0.47 to 0.58) | 0.77 |

## What this means
- **HDFS looks solved, but it is an easy dataset.** The result was checked for leakage: labels are not among the features, and the threshold comes from validation. The reason is repetition: 575,061 blocks have only 589 different feature rows, and 99.9% of the test blocks look exactly like a training block. A plain list of the normal rows gets 0.978 without any model.
- Counting each distinct test row once, the autoencoder scores 0.94 and the list 0.98. There are only 56 such rows, so this difference is uncertain.
- **On BGL the autoencoder is better than the forest in F1 but still loses to the rule.** It ranks hours slightly better (PR-AUC 0.81 against 0.77), yet its threshold from validation gives too many false alarms later.
- Three random seeds gave F1 0.66 to 0.71 on BGL and 0.995 to 0.997 on HDFS for the variant trained on normal rows.
- Showing the network the last 6 hours instead of one made BGL much worse on validation (PR-AUC 0.36 against 0.65), so one hour was chosen.
