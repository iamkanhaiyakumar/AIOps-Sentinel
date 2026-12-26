# Model versions and drift
## Versions
`ai/release.py` publishes the model that the application uses. Every version is a folder in data/models/releases with the model and a manifest: scores, the simple method it was compared with, data checksum, Git commit and a description of the training data. The name comes from the content of the model. A version never changes, and a changed or damaged file is refused.

```powershell
python -m ai.release publish
python -m ai.release list
python -m ai.release use forest-3567264cf451
python -m ai.release rollback
```

`use` and `rollback` check the version before selecting it. Restart the API and the log worker afterwards; the dashboard says when a restart is due. Every alert keeps the version that observed it. In MLflow the same name is the tag `application_version`. Releases are on this computer only, outside Git and DVC; the current one can be rebuilt with `.\dvc.ps1 repro`.

Publishing does not mean approving. The current version is not approved (MODELS.md) and only observes.

## Drift checks
The application compares the latest logs of a workspace (up to 1000 from the last 24 hours) with the training data:

| Check | Warns when |
|---|---|
| Kinds of messages | More than 10% of the logs match no known message |
| Measurements of problems | More than 10% lie outside the range seen in training |
| Agreement with the rules | The model names another cause, or none, for more than 10% |
| Normal speed of a service | Healthy work is distributed differently (Kolmogorov-Smirnov, 1% level) **and** its median changed by more than 20% |

Each needs at least 20 logs; otherwise the answer is "not enough logs". The limits were chosen by hand. The mix of causes is not checked, because it changes with every incident.

## How reliable is it?
Measured with healthy work of the demo services, 2000 random draws each (reports/drift.json). The table shows how often the speed check warned with 20 logs:

| Service | No change | 10% slower | 25% slower | 50% slower |
|---|---|---|---|---|
| Payments | 0% | 0% | 100% | 100% |
| Authentication | 0.3% | 20% | 95% | 100% |
| Users | 0% | 0% | 100% | 100% |

The same comparison on the public datasets, as the number of inputs that changed:

| | Inputs | Training against itself | Validation | Test |
|---|---|---|---|---|
| BGL | 75 | 0 | 5 | 3 |
| HDFS | 31 | 0 | 0 | 4 |

In BGL it finds the change known from FEATURES.md: messages outside the frequent patterns.

## Limits
- Most BGL inputs are zero in most hours, so their median hardly ever changes. The comparison misses changes in such rare events.
- The draws come from one run on one laptop. Logs of a real day depend on each other, so more false warnings are likely.
- Drift does not prove that the model is wrong, and no drift does not prove that it is right.
- Agreement compares the model with rules, not with the truth. Feedback from engineers (docs/PLAN.md) should replace it.
- Nothing retrains automatically, and drift raises no alert.
