"""Explore HDFS and BGL to decide which features to build.

Run from the project folder: python -m ai.explore
Writes ai/reports/exploration.json and the charts next to it. Everything that could influence a
feature uses the first 80% of the data only, so the test period stays unseen.
"""

import json
import textwrap
from array import array
from collections.abc import Iterable

import numpy as np
import pandas as pd

from ai.datasets import REPORTS, member

TRAIN = 0.8
WEEK = 7 * 86_400
# Alerts closer together than this belong to one episode.
EPISODE_GAP = 300
WINDOWS = {"5 minutes": 300, "1 hour": 3600, "6 hours": 21_600}

SURFACE, INK, MUTED, GRID = "#ffffff", "#191919", "#666666", "#e6e6e6"
BLUE, ORANGE = "#257de0", "#f47230"


def read_bgl(lines: Iterable[bytes]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return the time, alert flag and FATAL flag of every line."""
    times, alerts, fatal = array("q"), bytearray(), bytearray()
    for line in lines:
        parts = line.split(None, 9)
        times.append(int(parts[1]))
        alerts.append(parts[0] != b"-")
        fatal.append(parts[8] == b"FATAL")
    return (
        np.array(times, dtype=np.int64),
        np.array(alerts, dtype=bool),
        np.array(fatal, dtype=bool),
    )


def scores(predicted: np.ndarray, actual: np.ndarray) -> dict:
    right = int((predicted & actual).sum())
    precision = right / max(int(predicted.sum()), 1)
    recall = right / max(int(actual.sum()), 1)
    total = precision + recall
    f1 = 2 * precision * recall / total if total else 0.0
    return {"precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4)}


def explore_bgl(times: np.ndarray, alerts: np.ndarray, fatal: np.ndarray) -> dict:
    week = (times - times[0]) // WEEK
    lines = np.bincount(week)
    share = np.bincount(week, weights=alerts) / np.maximum(lines, 1)

    cut = times[0] + int((times[-1] - times[0]) * TRAIN)
    train = times < cut
    times, alerts, fatal = times[train], alerts[train], fatal[train]
    moments = times[alerts]
    new_episode = np.diff(moments, prepend=-np.inf) > EPISODE_GAP
    starts = moments[new_episode]
    windows = {}
    for name, size in WINDOWS.items():
        slot = (times - times[0]) // size
        count = np.bincount(slot)
        hit = np.bincount(slot, weights=alerts) > 0
        used = count > 0
        # Whether an alert now says anything about an alert in the next window.
        after = hit[1:]
        windows[name] = {
            "windows": len(count),
            "with_logs": round(float(used.mean()), 4),
            "median_lines": int(np.median(count[used])),
            "with_alert": round(float(hit.mean()), 4),
            "alert_next_if_alert_now": rate(after[hit[:-1]]),
            "alert_next_if_quiet_now": rate(after[~hit[:-1]]),
        }
    return {
        "train_lines": len(times),
        "train_alert_lines": int(alerts.sum()),
        "alert_episodes": len(starts),
        "hours_between_episodes": quantiles(np.diff(starts) / 3600),
        "alerts_per_episode": quantiles(np.bincount(np.cumsum(new_episode) - 1)),
        "fatal_as_alert": scores(fatal, alerts),
        "windows": windows,
        "weekly_alert_share": [round(float(value), 4) for value in share],
        "weekly_lines": lines.tolist(),
    }


def rate(flags: np.ndarray) -> float | None:
    return round(float(flags.mean()), 4) if len(flags) else None


def quantiles(values: np.ndarray) -> dict:
    if not len(values):
        return {}
    points = np.quantile(values, [0.25, 0.5, 0.75, 0.95])
    names = ("p25", "p50", "p75", "p95")
    return {name: round(float(value), 2) for name, value in zip(names, points, strict=True)}


def explore_hdfs(blocks: pd.DataFrame) -> dict:
    """`blocks` has one row per block in order of appearance: a Label and counts of each event."""
    events = [name for name in blocks.columns if name.startswith("E")]
    train = blocks.iloc[: int(len(blocks) * TRAIN)]
    later = blocks.iloc[len(train) :]
    bad = (train["Label"] == "Fail").to_numpy()
    counts = train[events].to_numpy()
    present = counts > 0
    length = counts.sum(axis=1)

    by_event = {
        event: {
            "anomalous": rate(present[bad, index]),
            "normal": rate(present[~bad, index]),
            **scores(present[:, index], bad),
        }
        for index, event in enumerate(events)
    }
    # Blocks with the same counts look identical to a model that only sees counts.
    groups = train.assign(bad=bad).groupby(events, sort=False)["bad"].agg(["size", "sum"])
    known = pd.MultiIndex.from_frame(later[events]).isin(groups.index)
    majority = groups["sum"] * 2 > groups["size"]
    caught = int(groups["sum"][majority].sum())
    marked = int(groups["size"][majority].sum())
    total = int(bad.sum())
    return {
        "train_blocks": len(train),
        "train_anomalous": total,
        "lines_per_block": {
            "normal": quantiles(length[~bad]),
            "anomalous": quantiles(length[bad]),
        },
        "events": by_event,
        "distinct_count_vectors": len(groups),
        "vectors_with_both_labels": int(((groups["sum"] > 0) & ~pure(groups)).sum()),
        "anomalies_that_look_normal": total - caught,
        "best_f1_from_counts": round(2 * caught / max(marked + total, 1), 4),
        "later_blocks_already_seen": rate(known),
    }


def pure(groups: pd.DataFrame) -> pd.Series:
    return groups["sum"] == groups["size"]


def read_hdfs() -> tuple[pd.DataFrame, dict[str, str]]:
    # The Type column names the kind of failure. It is an answer, so it is never loaded.
    names = [f"E{number}" for number in range(1, 30)]
    with member("HDFS_v1", "Event_occurrence_matrix.csv") as file:
        blocks = pd.read_csv(file, usecols=["Label", *names], dtype=dict.fromkeys(names, "int16"))
    with member("HDFS_v1", "HDFS.log_templates.csv") as file:
        table = pd.read_csv(file)
    return blocks, dict(zip(table["EventId"], table["EventTemplate"], strict=True))


def short(template: str, width: int = 52) -> str:
    text = " ".join(template.replace("[*]", " ").strip(" :").split())
    return textwrap.shorten(text, width, placeholder="…")


def style(axis, title: str) -> None:
    axis.set_title(title, loc="left", color=INK, fontsize=12, pad=14)
    axis.set_facecolor(SURFACE)
    axis.spines[["top", "right", "left"]].set_visible(False)
    axis.spines["bottom"].set_color(GRID)
    axis.tick_params(colors=MUTED, length=0, labelsize=9)
    axis.set_axisbelow(True)


def draw(report: dict, templates: dict[str, str]) -> None:
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.ticker import PercentFormatter

    def save(figure, name):
        figure.savefig(REPORTS / name, dpi=130, facecolor=SURFACE, bbox_inches="tight")
        plt.close(figure)

    weekly = report["bgl"]["weekly_alert_share"]
    figure, axis = plt.subplots(figsize=(9, 3.4))
    axis.bar(range(1, len(weekly) + 1), weekly, width=0.7, color=BLUE)
    style(axis, "BGL: share of log lines that are alerts, by week")
    axis.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    axis.grid(axis="y", color=GRID, linewidth=0.8)
    axis.set_xlabel("Week since 3 June 2005", color=MUTED, fontsize=9)
    edge = len(weekly) * TRAIN + 0.5
    axis.axvline(edge, color=MUTED, linewidth=1.5, linestyle=(0, (6, 4)))
    top = max(weekly)
    axis.text(edge + 0.2, top, "Test period (last 20%)", color=MUTED, fontsize=9, va="top")
    save(figure, "bgl-weekly-alerts.png")

    windows = report["bgl"]["windows"]
    figure, axis = plt.subplots(figsize=(7, 3))
    places = np.arange(len(windows))
    for shift, key, color, label in (
        (-0.17, "alert_next_if_alert_now", ORANGE, "After a window with an alert"),
        (0.17, "alert_next_if_quiet_now", BLUE, "After a quiet window"),
    ):
        values = [window[key] or 0 for window in windows.values()]
        axis.barh(places + shift, values, height=0.3, color=color, label=label)
        for place, value in zip(places + shift, values, strict=True):
            axis.text(value + 0.01, place, f"{value:.0%}", va="center", color=INK, fontsize=9)
    style(axis, "BGL: chance of an alert in the next window")
    axis.set_yticks(places, windows)
    axis.set_xticks([])
    axis.invert_yaxis()
    axis.legend(frameon=False, fontsize=9, labelcolor=INK, loc="upper left", bbox_to_anchor=(0, 0))
    save(figure, "bgl-next-window.png")

    events = report["hdfs"]["events"]
    gap = {name: abs(row["anomalous"] - row["normal"]) for name, row in events.items()}
    chosen = sorted(gap, key=gap.get, reverse=True)[:10]
    figure, axis = plt.subplots(figsize=(9, 4.6))
    for place, name in enumerate(chosen):
        row = events[name]
        axis.plot([row["normal"], row["anomalous"]], [place, place], color=GRID, linewidth=2)
    for key, color, label in (
        ("normal", BLUE, "Normal blocks"),
        ("anomalous", ORANGE, "Anomalous blocks"),
    ):
        axis.scatter(
            [events[name][key] for name in chosen],
            range(len(chosen)),
            s=80,
            color=color,
            edgecolor=SURFACE,
            linewidth=1.5,
            label=label,
            zorder=3,
        )
    style(axis, "HDFS: share of blocks that contain each event, largest differences first")
    axis.set_yticks(range(len(chosen)), [short(templates[name]) for name in chosen])
    axis.invert_yaxis()
    axis.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    axis.grid(axis="x", color=GRID, linewidth=0.8)
    below = {"loc": "upper left", "bbox_to_anchor": (0, -0.08), "ncol": 2}
    axis.legend(frameon=False, fontsize=9, labelcolor=INK, **below)
    save(figure, "hdfs-events.png")


def main() -> None:
    with member("BGL", "BGL.log") as lines:
        bgl = explore_bgl(*read_bgl(lines))
    blocks, templates = read_hdfs()
    report = {"train_share": TRAIN, "bgl": bgl, "hdfs": explore_hdfs(blocks)}
    text = json.dumps(report, indent=2) + "\n"
    (REPORTS / "exploration.json").write_text(text, encoding="utf-8")
    draw(report, templates)
    print(text)


if __name__ == "__main__":
    main()
