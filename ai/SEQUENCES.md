# Sequential datasets
`.\dvc.ps1 repro` builds them with ai/sequences.py for the deep learning models. Splits are the same as in FEATURES.md.

| File | One example | Training | Validation | Test |
|---|---|---|---|---|
| sequences-hdfs.npz | The events of one block, in order | 345,036 | 115,012 | 115,013 |
| sequences-bgl.npz | 24 consecutive hours with 77 features each | 3,069 | 1,031 | 1,031 |

- **HDFS:** 11,175,629 events in one array, with the start of each block next to it, so nothing is cut off. A block has 2 to 298 events, 19 in the middle, and 99% have at most 33. `padded` makes rows of equal length for training.
- **Check:** counting the events of every sequence gives exactly the feature table, for all 575,061 blocks. The order comes from the dataset's own trace file.
- There are 18,373 different sequences. 1,493 validation and 1,168 test blocks have one that never occurs in training.
- **BGL:** the hours are stored once and `windows` cuts them when needed. A window ends with the hour to judge, so it never looks ahead. The first windows of validation and test reach back into the period before, as they would in real use.
- Scaling uses the training period only, and values are limited to 10 spreads.
- An answer of -1 means that the next hour lies in another split. These windows must be left out when predicting.
