# Incident classification: first results
Made with `.\dvc.ps1 repro`; all numbers are in reports/classification.json. A Random Forest is compared with text embeddings. The embeddings are learned from the training texts (latent semantic analysis), not taken from a large pretrained language model.

## Cause of an incident, on our own fault simulator
360 incidents: 3 demo services, 6 causes, 20 of each. The faults really happen in the services, so the cause is known for certain. Each service is judged by a model that never saw that service.

| Method | Accuracy |
|---|---|
| Rule written by hand | 1.00 |
| Random Forest on the measurements (duration, CPU, database, memory, failure) | 0.997 (1 error) |
| Random Forest on duration and failure only | 0.82 |
| Random Forest or embedding on the message text | 0.50 |

- **The text is not enough.** Slow requests log the same message whether the cause is latency, CPU, memory or the database, so no text model can get above 0.50 here. The measurements tell them apart.
- **These scores are too good for the real world.** Each fault leaves its own clear trace, there is one fault at a time, and the rule was written by someone who knows the simulator. They show that the pipeline works, not how well it handles real incidents.

## Alert category, on real BGL logs
Models learn from the alert texts of the training period. Every distinct text counts once.

| Period | Texts | Category never seen in training | Random Forest | Embedding |
|---|---|---|---|---|
| Validation | 39 | 14 | 0.62 | 0.64 |
| Test | 23 | 7 | 0.70 | 0.70 |

- Of the texts whose category was known, the forest got 24 of 25 and 16 of 16 right, the embedding all of them. **Nearly every error is a new category**, which a classifier cannot name. It should be able to answer "unknown".
- Macro F1 on the test period is 0.50 for the forest and 0.45 for the embedding. The project target of 0.85 is not reached.
- There are few texts, so small differences between the two mean nothing.

## Severity, on real BGL logs
The model reads only the message and predicts the severity (7 levels), for all lines.

| Test period | Distinct texts right (1,341) | Macro F1 | Log lines right (482,331) |
|---|---|---|---|
| Random Forest | 0.96 | 0.68 | 0.43 |
| Embedding | 0.91 | 0.38 | 0.13 |
| Always INFO | 0.40 | 0.06 | 0.87 |

- The forest is right for most messages, also for those it never saw (0.96).
- **On log lines it is worse than always answering INFO.** Two new messages, a count of interrupts and the time spent in a signal handler, make up 56% of the test lines. Both are INFO, and the forest calls both FATAL.
- The severity that a service writes itself therefore stays the source in the application. A prediction is only useful for logs without one.

## Consequences
- The cause model is saved as data/models/incident-cause.joblib, trained on all three services. It is not connected to the live application yet.
- The application should use the measurements for the cause and show its confidence.
- The incident file is made by running real faults, so its timings differ slightly each time. DVC keeps the version behind these numbers.
