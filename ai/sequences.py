"""Turn the logs into sequences for the deep learning models.

Run from the project folder: python -m ai.sequences
HDFS becomes the ordered events of each block and BGL a scaled table whose windows of consecutive
hours are cut on demand. Splits are the ones of ai/features.py. Results go to
data/processed/sequences-*.npz, with a description in ai/reports/sequences.json.
"""

import json
import re

import numpy as np
import pandas as pd

from ai.datasets import REPORTS, member
from ai.features import PROCESSED

EVENTS = 29
WINDOW = 24
EVENT = re.compile(r"E(\d+)")


def pack(traces: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    """All events in one array. Block i owns events[offsets[i]:offsets[i + 1]]."""
    # Many blocks share the same trace, so each distinct one is parsed once.
    codes, texts = pd.factorize(traces)
    parsed = [np.array([int(n) for n in EVENT.findall(text)], np.int8) for text in texts]
    events = np.concatenate([parsed[code] for code in codes])
    lengths = np.array([len(events) for events in parsed])[codes]
    return events, np.concatenate([[0], np.cumsum(lengths)])


def unpack(events: np.ndarray, offsets: np.ndarray, block: int) -> np.ndarray:
    return events[offsets[block] : offsets[block + 1]]


def padded(events: np.ndarray, offsets: np.ndarray, blocks: np.ndarray, length: int) -> np.ndarray:
    """The first events of each block as equal rows. Zero means no event."""
    rows = np.zeros((len(blocks), length), np.int64)
    for row, block in enumerate(blocks):
        part = unpack(events, offsets, block)[:length]
        rows[row, : len(part)] = part
    return rows


def count_events(events: np.ndarray, offsets: np.ndarray) -> np.ndarray:
    """How often each event occurs in each block."""
    block = np.repeat(np.arange(len(offsets) - 1), np.diff(offsets))
    cells = np.bincount(block * EVENTS + events - 1, minlength=(len(offsets) - 1) * EVENTS)
    return cells.reshape(-1, EVENTS)


def fit_scale(values: np.ndarray, train: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Average and spread in training. A feature that never varies must not divide by zero."""
    return values[train].mean(axis=0), np.maximum(values[train].std(axis=0), 0.05)


def scale(values: np.ndarray, train: np.ndarray, limit: float = 10) -> np.ndarray:
    """Zero mean and unit spread in training. Later extremes are cut so none can dominate."""
    mean, spread = fit_scale(values, train)
    return np.clip((values - mean) / spread, -limit, limit).astype(np.float32)


def windows(values: np.ndarray, ends: np.ndarray, length: int = WINDOW) -> np.ndarray:
    """For each end row the rows before it, itself last: (windows, hours, features)."""
    if len(ends) and ends.min() < length - 1:
        raise ValueError("a window would start before the first hour")
    return values[ends[:, None] + np.arange(1 - length, 1)]


def bgl_sequences(frame: pd.DataFrame, features: list[str]) -> dict[str, np.ndarray]:
    values = frame[features].to_numpy(np.float64)
    counts = np.array([name != "lines_change" for name in features])
    values[:, counts] = np.log1p(values[:, counts])
    train = (frame["split"] == "train").to_numpy()
    mean, spread = fit_scale(values, train)
    return {
        "values": scale(values, train),
        "mean": mean,
        "spread": spread,
        "day": frame["start"].dt.strftime("%Y-%m-%d").to_numpy(str),
        "features": np.array(features),
        "split": frame["split"].to_numpy(str),
        "alert": frame["alert"].to_numpy(np.int8),
        # -1 marks the last hour of a split, whose answer lies in the next one.
        "alert_next": frame["alert_next"].fillna(-1).to_numpy(np.int8),
        "ends": np.arange(WINDOW - 1, len(frame)),
    }


def main() -> None:
    with member("HDFS_v1", "Event_traces.csv") as file:
        blocks = pd.read_csv(file, usecols=["BlockId", "Label", "Features"])
    table = pd.read_parquet(PROCESSED / "hdfs.parquet")
    if not table["block"].equals(blocks["BlockId"]):
        raise ValueError("the sequences and the feature table list different blocks")
    events, offsets = pack(blocks["Features"])
    counts = table[[f"E{n}" for n in range(1, EVENTS + 1)]].to_numpy()
    different = int((count_events(events, offsets) != counts).any(axis=1).sum())
    anomaly = (blocks["Label"] == "Fail").to_numpy()
    split = table["split"].to_numpy(str)
    np.savez_compressed(
        PROCESSED / "sequences-hdfs.npz",
        events=events,
        offsets=offsets,
        split=split,
        anomaly=anomaly,
    )

    described = json.loads((REPORTS / "features.json").read_text(encoding="utf-8"))["bgl"]
    frame = pd.read_parquet(PROCESSED / "bgl.parquet")
    bgl = bgl_sequences(frame, [*described["features"], *described["prediction_only_features"]])
    np.savez_compressed(PROCESSED / "sequences-bgl.npz", **bgl)

    lengths = np.diff(offsets)
    known = set(blocks.loc[split == "train", "Features"])
    report = {
        "hdfs": {
            "row": "the ordered events of one block",
            "blocks": len(blocks),
            "events": len(events),
            "blocks_that_differ_from_the_feature_table": different,
            "labels_that_differ_from_the_feature_table": int(
                (anomaly != (table["anomaly"] == 1)).sum()
            ),
            "length": {
                f"{name}": int(np.quantile(lengths, at))
                for name, at in (("shortest", 0), ("median", 0.5), ("p99", 0.99), ("longest", 1))
            },
            "distinct_sequences": int(blocks["Features"].nunique()),
            "blocks_with_a_sequence_unknown_in_training": {
                name: int((~blocks.loc[split == name, "Features"].isin(known)).sum())
                for name in ("validation", "test")
            },
        },
        "bgl": {
            "row": f"{WINDOW} consecutive hours, ending with the hour to judge",
            "features": len(bgl["features"]),
            "windows": {
                name: int((bgl["split"][bgl["ends"]] == name).sum())
                for name in ("train", "validation", "test")
            },
        },
    }
    text = json.dumps(report, indent=2) + "\n"
    (REPORTS / "sequences.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
