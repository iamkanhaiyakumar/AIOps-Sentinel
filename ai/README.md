# AI
Model training, retrieval and agent evaluation are scheduled in ../TASKS.md.

Install the extra packages with `python -m pip install -r ai/requirements.in`. [EXPLORATION.md](EXPLORATION.md) shows what the data looks like and what follows for the models. [FEATURES.md](FEATURES.md) describes the tables that models train on. [ANOMALY.md](ANOMALY.md) compares the first anomaly detectors. [CLASSIFICATION.md](CLASSIFICATION.md) covers the cause and severity of incidents, [FORECAST.md](FORECAST.md) the prediction of alerts, [SEQUENCES.md](SEQUENCES.md) the data for deep learning and [AUTOENCODER.md](AUTOENCODER.md) and [LSTM.md](LSTM.md) the neural networks. [COMPARISON.md](COMPARISON.md) compares them all, and [MODELS.md](MODELS.md) decides which model may be used. [DRIFT.md](DRIFT.md) covers the versions in the application and how changed logs are noticed. [RETRIEVAL.md](RETRIEVAL.md) measures the search in documents, and [INVESTIGATIONS.md](INVESTIGATIONS.md) the agents.

## Datasets
`python -m ai.datasets --download` fetches the seven archives (265 MB) into data/raw, which Git ignores, verifies their published checksums and writes one report each to ai/reports. Archives are read without unpacking them. Use `--only BGL` for a single dataset.

| Dataset | Used for | Source |
|---|---|---|
| HDFS_v1, BGL | Anomaly detection | [LogHub](https://zenodo.org/records/8196385) |
| Apache, Hadoop, OpenSSH, OpenStack, Zookeeper | Log parser accuracy | [LogHub 2.0](https://zenodo.org/records/8275861) |

### What the checks found
| | HDFS_v1 | BGL |
|---|---|---|
| Lines | 11,175,629 | 4,747,963 |
| Malformed lines | 0 | 0 |
| Label applies to | A block (575,061) | A line |
| Anomalous | 2.93% of blocks | 7.34% of lines |
| Period | 9 to 11 November 2008 | 3 June 2005 to 4 January 2006 |
| Exact repeats | 2,118 lines | 4 lines |

Rules for training that follow from this:
- **Split BGL by time and report each period.** 41% of its first tenth is anomalous but under 0.5% of the third to sixth tenths, so one overall score would hide a lot.
- **Split HDFS by whole blocks.** 60,021 blocks (10%) have lines on both sides of a cut at 80% of the lines and would leak from training into testing.
- **Do not use accuracy as the main score.** Always answering "normal" would score 97% on HDFS and 93% on BGL.
- **Do not give the label to the model.** The first field of a BGL line is the label.

### Log parser accuracy
Grouping accuracy counts a message only if its pattern holds exactly the messages of its true template. Template F1 weighs every template equally.

| Dataset | Messages | Grouping accuracy | Template F1 |
|---|---|---|---|
| Apache | 51,978 | 0.997 | 0.933 |
| Zookeeper | 74,273 | 0.995 | 0.890 |
| Hadoop | 179,993 | 0.911 | 0.872 |
| OpenSSH | 638,947 | 0.779 | 0.909 |
| OpenStack | 207,632 | 0.342 | 0.759 |

OpenStack is low mainly because quoted text is masked, so GET and POST requests share a pattern. The parser was not tuned on these files. Tuning it needs other data for the final score. The test leaves out the limit of 500 patterns per workspace, and treats every message as one service and level.

### License and citation
Zenodo lists both collections under CC BY 4.0. The LogHub repository says they are free for research or academic work. Ask its authors before commercial use.

Jieming Zhu, Shilin He, Pinjia He, Jinyang Liu, Michael R. Lyu. Loghub: A Large Collection of System Log Datasets for AI-driven Log Analytics. ISSRE, 2023. https://github.com/logpai/loghub

BGL: Adam J. Oliner, Jon Stearley. What Supercomputers Say: A Study of Five System Logs. DSN, 2007.
