"""Turn HDFS and BGL into feature tables.

Run from the project folder: python -m ai.features
Tables go to data/processed, a description of them to ai/reports/features.json.

Both datasets are split by time: 60% training, 20% validation, 20% test. Anything learned from
the data, such as the BGL patterns, comes from the training period only.
"""

import json
from array import array
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import pandas as pd

from ai.datasets import REPORTS, ROOT, member
from services.log_parser import PatternSet, tokenize

PROCESSED = ROOT / "data" / "processed"
SPLITS = ("train", "validation", "test")
VALIDATION_FROM, TEST_FROM = 0.6, 0.8
WINDOW = 3600
HISTORY = 24
PATTERNS = 60

FATAL, ERROR, WARNING, OTHER_LEVEL = range(4)
LEVELS = {
    b"FATAL": FATAL,
    b"ERROR": ERROR,
    b"SEVERE": ERROR,
    b"FAILURE": ERROR,
    b"WARNING": WARNING,
}
COMPONENTS = (b"KERNEL", b"APP", b"MMCS", b"DISCOVERY")

# Labels, and columns that are only known when somebody already labels alerts.
BGL_LABELS = ["alert", "alert_next"]
BGL_PREDICTION_ONLY = ["alert_now", "hours_since_alert"]


def split_names(size: int) -> np.ndarray:
    """Name the split of each row. Rows must be in time order."""
    edges = [int(size * VALIDATION_FROM), int(size * TEST_FROM)]
    return np.array(SPLITS)[np.searchsorted(edges, np.arange(size), side="right")]


@dataclass
class BglLines:
    """One entry per log line. `texts` holds each distinct masked message once."""

    times: np.ndarray
    alerts: np.ndarray
    levels: np.ndarray
    components: np.ndarray
    nodes: np.ndarray
    messages: np.ndarray
    texts: list[str]


def read_bgl(lines: Iterable[bytes]) -> BglLines:
    times, alerts, levels, components = array("q"), bytearray(), bytearray(), bytearray()
    nodes, messages = array("i"), array("i")
    node_ids: dict[bytes, int] = {}
    text_ids: dict[str, int] = {}
    component_ids = {name: number for number, name in enumerate(COMPONENTS)}

    @lru_cache(maxsize=100_000)
    def text_id(message: bytes) -> int:
        text = " ".join(tokenize(message.decode(errors="replace")))
        return text_ids.setdefault(text, len(text_ids))

    for line in lines:
        parts = line.rstrip().split(b" ", 9)
        times.append(int(parts[1]))
        alerts.append(parts[0] != b"-")
        nodes.append(node_ids.setdefault(parts[3], len(node_ids)))
        components.append(component_ids.get(parts[7], len(COMPONENTS)))
        levels.append(LEVELS.get(parts[8], OTHER_LEVEL))
        messages.append(text_id(parts[9] if len(parts) > 9 else b""))
    return BglLines(
        np.array(times, np.int64),
        np.array(alerts, bool),
        np.array(levels, np.int8),
        np.array(components, np.int8),
        np.array(nodes, np.int32),
        np.array(messages, np.int32),
        list(text_ids),
    )


def learn_patterns(texts: Iterable[str]) -> PatternSet:
    patterns = PatternSet()
    for text in texts:
        patterns.assign("bgl", "any", text, 0)
    return patterns


def number_patterns(data: BglLines, train: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """Give each distinct message a pattern number, learned from training lines only.

    Later messages that fit no known pattern get numbers after the known ones.
    """
    first_seen = pd.unique(data.messages[train])
    known = learn_patterns(data.texts[index] for index in first_seen)
    numbers = {id(p): n for n, p in enumerate(p for group in known.groups.values() for p in group)}
    names = [p.template for group in known.groups.values() for p in group]
    result = np.empty(len(data.texts), np.int32)
    unknown = len(names)
    for index, text in enumerate(data.texts):
        found = known.match("bgl", "any", tokenize(text))
        if found:
            result[index] = numbers[id(found)]
        else:
            result[index] = unknown
            unknown += 1
    return result, names


def bgl_features(data: BglLines) -> tuple[pd.DataFrame, list[str]]:
    """One row per hour, silent hours included. Returns the table and the pattern templates."""
    window = ((data.times - data.times[0]) // WINDOW).astype(np.int64)
    size = int(window[-1]) + 1
    split = split_names(size)
    train = split[window] == "train"

    def per_window(chosen: np.ndarray) -> np.ndarray:
        return np.bincount(window[chosen], minlength=size)

    lines = np.bincount(window, minlength=size)
    table = {
        "lines": lines,
        "nodes": distinct(window, data.nodes, size),
        "fatal": per_window(data.levels == FATAL),
        "errors": per_window(data.levels == ERROR),
        "warnings": per_window(data.levels == WARNING),
    }
    for number, name in enumerate((*COMPONENTS, b"OTHER")):
        table[f"component_{name.decode().lower()}"] = per_window(data.components == number)

    numbers, names = number_patterns(data, train)
    pattern = numbers[data.messages]
    table["patterns"] = distinct(window, pattern, size)
    # Kinds of message never logged in an earlier hour. High at the start, when all are new.
    _, first = np.unique(pattern, return_index=True)
    table["new_patterns"] = np.bincount(window[first], minlength=size)
    frequent = np.argsort(-np.bincount(pattern[train], minlength=len(names)), kind="stable")
    frequent = frequent[: min(PATTERNS, len(names))]
    counted = np.zeros(size, np.int64)
    for place, number in enumerate(frequent):
        table[f"pattern_{place:02}"] = per_window(pattern == number)
        counted += table[f"pattern_{place:02}"]
    table["pattern_other"] = lines - counted

    table["silent_hours"] = silence_before(lines)
    usual = pd.Series(lines).shift().rolling(HISTORY, min_periods=1).mean().fillna(0)
    table["lines_change"] = np.log1p(lines) - np.log1p(usual.to_numpy())

    alert = per_window(data.alerts) > 0
    table["alert_now"] = alert.astype(np.int8)
    table["hours_since_alert"] = hours_since(alert)
    table["alert"] = alert.astype(np.int8)
    following = pd.Series(alert).shift(-1).astype("Float32")
    # The last hour of each split would take its answer from the next split.
    following[np.append(split[1:] != split[:-1], True)] = pd.NA
    table["alert_next"] = following
    start = pd.to_datetime(data.times[0] + np.arange(size) * WINDOW, unit="s", utc=True)
    frame = pd.DataFrame({"start": start, "split": split, **table})
    return frame, [names[number] for number in frequent]


def distinct(window: np.ndarray, values: np.ndarray, size: int) -> np.ndarray:
    pairs = np.unique(window * (int(values.max()) + 1) + values)
    return np.bincount(pairs // (int(values.max()) + 1), minlength=size)


def silence_before(lines: np.ndarray) -> np.ndarray:
    """Hours without any log directly before each hour."""
    result, silent = np.zeros(len(lines), np.int64), 0
    for index, count in enumerate(lines):
        result[index] = silent
        silent = 0 if count else silent + 1
    return result


def hours_since(alert: np.ndarray) -> np.ndarray:
    """Hours since the last alert, 0 for now. Counts from the start before the first one."""
    result, since = np.zeros(len(alert), np.int64), 0
    for index, now in enumerate(alert):
        since = 0 if now else since + 1
        result[index] = since
    return result


def hdfs_features(blocks: pd.DataFrame) -> pd.DataFrame:
    """One row per block: how often each event occurred, zeros included."""
    events = [name for name in blocks.columns if name.startswith("E")]
    frame = blocks[["BlockId", *events]].rename(columns={"BlockId": "block"})
    frame.insert(1, "split", split_names(len(frame)))
    frame["lines"] = blocks[events].sum(axis=1).astype(np.int32)
    frame["event_kinds"] = (blocks[events] > 0).sum(axis=1).astype(np.int8)
    frame["anomaly"] = (blocks["Label"] == "Fail").astype(np.int8)
    return frame


def read_hdfs() -> pd.DataFrame:
    # Blocks are in order of appearance. The Type column is an answer and is not loaded.
    names = [f"E{number}" for number in range(1, 30)]
    with member("HDFS_v1", "Event_occurrence_matrix.csv") as file:
        return pd.read_csv(
            file, usecols=["BlockId", "Label", *names], dtype=dict.fromkeys(names, "int16")
        )


def describe(frame: pd.DataFrame, label: str) -> dict:
    groups = frame.groupby("split")[label]
    return {
        name: {"rows": int(groups.size()[name]), label: int(groups.sum()[name])} for name in SPLITS
    }


def main() -> None:
    PROCESSED.mkdir(parents=True, exist_ok=True)
    with member("BGL", "BGL.log") as lines:
        bgl, templates = bgl_features(read_bgl(lines))
    bgl.to_parquet(PROCESSED / "bgl.parquet", index=False)
    hdfs = hdfs_features(read_hdfs())
    hdfs.to_parquet(PROCESSED / "hdfs.parquet", index=False)

    ignored = {"start", "split", *BGL_LABELS, *BGL_PREDICTION_ONLY}
    report = {
        "bgl": {
            "row": "one hour",
            "label": "alert",
            "splits": describe(bgl, "alert"),
            "test_from": str(bgl.loc[bgl["split"] == "test", "start"].iloc[0]),
            "features": [name for name in bgl.columns if name not in ignored],
            "prediction_label": "alert_next",
            "prediction_only_features": BGL_PREDICTION_ONLY,
            "patterns": {f"pattern_{n:02}": text for n, text in enumerate(templates)},
        },
        "hdfs": {
            "row": "one block",
            "label": "anomaly",
            "splits": describe(hdfs, "anomaly"),
            "features": [n for n in hdfs.columns if n not in ("block", "split", "anomaly")],
        },
    }
    text = json.dumps(report, indent=2) + "\n"
    (REPORTS / "features.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
