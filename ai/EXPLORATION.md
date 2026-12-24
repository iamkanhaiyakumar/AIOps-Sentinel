# What the data shows
Made with `python -m ai.explore`; all numbers are in reports/exploration.json. Except for the weekly chart, everything uses the first 80% of each dataset, so the test period stays unseen.

## BGL: alerts come in bursts
![Share of BGL log lines that are alerts, by week](reports/bgl-weekly-alerts.png)

- 319,545 alert lines form only 699 episodes when alerts within 5 minutes count as one. Half of the episodes have 3 lines or fewer, but one in twenty has over 1,000. Scores per line would mostly reward the few large episodes, so **evaluate per window or episode**.
- The word FATAL is not enough. It finds almost every alert line (recall 1.00), but only 40% of FATAL lines are alerts (F1 0.57). **This is the simple rule a model has to beat.**
- The system is often silent: 75% of 5-minute windows have no logs at all. With 1-hour windows 72% have logs, the middle one has 46 lines, and 13% contain an alert. **Start with 1-hour windows**, and treat silence as its own signal.

![Chance of an alert in the next BGL window](reports/bgl-next-window.png)

- An alert now makes another one in the next hour about three times as likely (30% against 11%). Recent alerts are therefore a useful feature for prediction, but also a trap: **compare prediction models with the rule "an alert now means an alert next"**, and report separately how many alerts after a quiet hour were predicted.

## HDFS: missing steps matter as much as errors
![Share of HDFS blocks that contain each event](reports/hdfs-events.png)

- A third of the anomalous blocks never log that a block was received and stored, which practically every normal block does. Counting only error messages would miss them, so **features need the count of every event, including zero**.
- No single event is enough. The best one, an unexpected error while deleting, finds 32% of the anomalies (F1 0.48).
- **HDFS is an easy test.** The 460,048 blocks have only 575 different combinations of event counts, and 99.9% of the later blocks repeat a combination seen before. Memorising those combinations gives F1 0.999 on the blocks it was built from. A high HDFS score is therefore weak evidence; report BGL next to it, and HDFS also on distinct combinations.
- The event matrix has a Type column that names the kind of failure. It is an answer and is not loaded.

## Decisions for the next tasks
| Task | Decision |
|---|---|
| 17 Features | HDFS: counts of all events per block. BGL: 1-hour windows with event counts, FATAL count, number of lines and time since the last alert |
| 18 Isolation Forest | Fit on the training period. Compare with the FATAL rule and the best single HDFS event |
| 20 Prediction | Predict an alert in the next hour. Compare with "alert now means alert next" |
| All | Split by time, HDFS by whole blocks. Report precision, recall and F1, not accuracy |

These datasets are from 2005 and 2008 and other systems. They show that the methods work, not how well they work on our own services.
