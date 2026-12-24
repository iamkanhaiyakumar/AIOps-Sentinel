# Features
`.\dvc.ps1 repro` turns the raw archives into two tables in data/processed and describes every column in reports/features.json. dvc.lock records the checksums of the code, the inputs and the results. The tables stay out of Git; there is no shared DVC storage yet, so another computer downloads the archives and rebuilds them.

| Table | One row is | Training | Validation | Test |
|---|---|---|---|---|
| bgl.parquet | One hour, silent hours included | 3,092 (439 with an alert) | 1,031 (117) | 1,031 (109) |
| hdfs.parquet | One block | 345,036 (11,158 anomalous) | 115,012 (4,001) | 115,013 (1,679) |

## Columns
**HDFS:** the count of each of the 29 events, zeros included, plus the number of lines and of different events.

**BGL:** lines, nodes, severity and component counts, the 60 most frequent message patterns, everything else as pattern_other, the number of different and of never-seen patterns, silent hours before, and the change against the last 24 hours. `alert_now` and `hours_since_alert` need labelled alerts, so they are only for predicting `alert_next`.

## Keeping the answers out
- Splits follow time: 60% training, 20% validation, 20% test. Settings are chosen on validation; the test part is for the final score.
- Patterns are learned from the training period only. Later messages that fit none count as pattern_other.
- Labels, the HDFS failure type and the BGL alert category are never features.
- `alert_next` is empty in the last hour of each split, because its answer lies in the next split.
- A test changes the later logs and checks that the earlier rows stay the same.

HDFS blocks are assigned by their first line. Blocks that start before a cut and end after it keep all their events, so their later lines are included.

## BGL changes over time
Messages outside the 60 frequent patterns are 3% of the lines in training, 16% in validation and 82% in the test period: the system starts to log things it never logged before. Models that rely on single patterns will therefore get worse over time, while general columns such as fatal and patterns should last longer. This is a reason to measure drift and retrain (task 28), not to tune on the test period.
