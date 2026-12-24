# Anomaly detection: first results
**The Isolation Forest does not beat the simple methods.** Made with `.\dvc.ps1 repro`; all numbers are in reports/anomaly.json.

Models learn from the training period without using the answers. Options and thresholds are chosen on validation. The scores below are on the test period, which was not used for any choice.

| BGL, 109 of 1,031 test hours have an alert | Precision | Recall | F1 (95% interval) | PR-AUC |
|---|---|---|---|---|
| **Rule: any FATAL line** | 0.78 | 0.99 | **0.87** (0.81 to 0.92) | 0.77 |
| Isolation Forest, normal rows only | 0.75 | 0.51 | 0.61 (0.50 to 0.71) | 0.72 |
| Isolation Forest | 0.81 | 0.47 | 0.59 (0.50 to 0.68) | 0.79 |
| Distance from average | 0.59 | 0.49 | 0.53 (0.42 to 0.64) | 0.55 |

| HDFS, 1,679 of 115,013 test blocks are anomalous | Precision | Recall | F1 (95% interval) | PR-AUC |
|---|---|---|---|---|
| **Distance from average** | 0.77 | 1.00 | **0.87** (0.84 to 0.90) | 0.94 |
| Isolation Forest | 0.36 | 0.91 | 0.52 (0.47 to 0.58) | 0.77 |
| Rule: event E20 | 1.00 | 0.15 | 0.26 (0.15 to 0.35) | 0.16 |
| Isolation Forest, normal rows only | 0.23 | 0.09 | 0.13 (0.09 to 0.17) | 0.04 |

"Normal rows only" removes the known anomalies before training, so it needs labels. PR-AUC judges the ranking alone, without a threshold.

## What this means
- **On BGL the forest ranks hours about as well as the rule, but its threshold does not last.** Its PR-AUC is 0.79 against 0.77, yet at the threshold from validation it misses half of the alerts. The forest's F1 fell from 0.71 on validation to 0.59 on test, in a period where the log messages changed strongly (see FEATURES.md).
- **On HDFS the distance works better than the forest.** Of the forest's 2,676 false alarms, 2,167 come from one harmless combination of events that is common in the test period.
- **Luck is not the reason.** Five random seeds gave F1 between 0.57 and 0.60 for the main forest on BGL, and 0.52 on HDFS. The variant trained on normal rows varies more on BGL, from 0.53 to 0.72.
- **The HDFS test has only 56 distinct rows.** Counting each once, the distance scores 0.89 and the forest 0.78.
- The project target of F1 0.90 is not reached by any method.

## Consequences
- The FATAL rule stays the baseline for BGL and the distance for HDFS. A later model replaces them only if it scores higher on the same test period.
- Tasks 19 and 20 learn from the answers, which these methods do not. Thresholds need regular renewal (task 28).
- These test scores have now been seen. Changing these models because of them would make the test period worthless, so improvements must be chosen on validation.
