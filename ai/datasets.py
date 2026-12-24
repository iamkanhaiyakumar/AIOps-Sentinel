"""Check the public log datasets before any model uses them.

Run from the project folder: python -m ai.datasets [--download] [--only BGL]
Archives stay compressed in data/raw, which is ignored by Git. Reports go to ai/reports.
"""

import argparse
import csv
import hashlib
import io
import json
import re
import time
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx

from services.log_parser import PatternSet

ROOT = Path(__file__).parents[1]
ZENODO = "https://zenodo.org"
CRAWL_DELAY = 10  # Seconds between downloads, from Zenodo's robots.txt.
RAW = ROOT / "data" / "raw"
REPORTS = ROOT / "ai" / "reports"

# Zenodo record and MD5 checksum, as Zenodo publishes them.
LOGHUB, LOGHUB2 = "8196385", "8275861"
ARCHIVES = {
    "HDFS_v1": (LOGHUB, "76a24b4d9a6164d543fb275f89773260"),
    "BGL": (LOGHUB, "4452953c470f2d95fcb32d5f6e733f7a"),
    "Apache": (LOGHUB2, "0c52d166e5ee118b2d19d8a57cd2d0b4"),
    "Hadoop": (LOGHUB2, "e8d413f0ea3f3e90956f185da9d635a8"),
    "OpenSSH": (LOGHUB2, "fef920579c366462ea7d341af8f533d8"),
    "OpenStack": (LOGHUB2, "707faeedf8b1b9f920c073114139a023"),
    "Zookeeper": (LOGHUB2, "e696a94a9b703eb3fd93a2c78e3050ed"),
}
BGL_TIME = re.compile(rb"\d{4}-\d\d-\d\d-\d\d\.\d\d\.\d\d\.\d{6}")
HDFS_LINE = re.compile(rb"(\d{6}) (\d{6}) \d+ [A-Z]+ [^ ]+: ")
BLOCK = re.compile(rb"blk_(-?\d+)")
DAY = 86_400


def archive(name: str) -> Path:
    folder = "loghub" if ARCHIVES[name][0] == LOGHUB else "loghub2"
    return RAW / folder / f"{name}.zip"


def checksum(path: Path) -> str:
    with path.open("rb") as file:
        # Zenodo publishes MD5. It shows a damaged download, not a malicious one.
        return hashlib.file_digest(file, lambda: hashlib.md5(usedforsecurity=False)).hexdigest()


def download(name: str) -> bool:
    """Fetch one archive unless a good copy exists. Returns whether anything was fetched."""
    path = archive(name)
    if path.exists() and checksum(path) == ARCHIVES[name][1]:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    url = f"{ZENODO}/records/{ARCHIVES[name][0]}/files/{name}.zip?download=1"
    with httpx.stream("GET", url, follow_redirects=True, timeout=60) as response:
        if not response.is_success:
            raise RuntimeError(
                f"Zenodo answered {response.status_code}. Open {url} in a browser, "
                f"save the file as {path} and run this again."
            )
        with part.open("wb") as file:
            for block in response.iter_bytes():
                file.write(block)
    verify(name, part)
    part.replace(path)
    return True


def verify(name: str, path: Path) -> None:
    if checksum(path) != ARCHIVES[name][1]:
        raise ValueError(f"{path.name} does not match its published checksum")


@contextmanager
def member(name: str, ending: str) -> Iterator[io.BufferedReader]:
    """Open one file inside an archive without unpacking it to disk."""
    with zipfile.ZipFile(archive(name)) as files:
        (found,) = [n for n in files.namelist() if n.endswith(ending)]
        with files.open(found) as file:
            yield file


class Timeline:
    """Order, repeats and problem share over time, using little memory."""

    def __init__(self) -> None:
        self.first = self.last = self.previous = None
        self.backwards = self.repeats = 0
        self.days: dict[int, list[int]] = {}
        self._second: set[int] = set()

    def add(self, at: int, line: bytes, problem: bool) -> None:
        if self.previous is not None and at < self.previous:
            self.backwards += 1
        if at != self.previous:
            self._second.clear()
        # Exact repeats share a timestamp, so only neighbours with the same second are kept.
        key = hash(line)
        self.repeats += key in self._second
        self._second.add(key)
        self.previous = at
        self.first = at if self.first is None else min(self.first, at)
        self.last = at if self.last is None else max(self.last, at)
        day = self.days.setdefault(at // DAY, [0, 0])
        day[0] += 1
        day[1] += problem

    def report(self) -> dict:
        def show(at):
            return at if at is None else datetime.fromtimestamp(at, UTC).isoformat()

        return {
            "first": show(self.first),
            "last": show(self.last),
            "days_with_logs": len(self.days),
            "days_with_anomalies": sum(1 for _, problems in self.days.values() if problems),
            "timestamps_going_back": self.backwards,
            "repeated_lines": self.repeats,
        }


def check_bgl(lines: Iterable[bytes]) -> dict:
    """Each line starts with "-" when normal, or with the category of its alert."""
    timeline, alerts = Timeline(), Counter()
    total = malformed = undecodable = 0
    flags = bytearray()
    for raw in lines:
        total += 1
        line = raw.rstrip(b"\r\n")
        parts = line.split(b" ", 9)
        if len(parts) < 9 or not parts[1].isdigit() or not BGL_TIME.fullmatch(parts[4]):
            malformed += 1
            continue
        try:
            line.decode()
        except UnicodeDecodeError:
            undecodable += 1
        problem = parts[0] != b"-"
        if problem:
            alerts[parts[0].decode(errors="replace")] += 1
        flags.append(problem)
        timeline.add(int(parts[1]), line, problem)
    anomalies = sum(alerts.values())
    return {
        "lines": total,
        "malformed_lines": malformed,
        "not_utf8_lines": undecodable,
        "anomalous_lines": anomalies,
        "anomaly_share": share(anomalies, len(flags)),
        "alert_categories": len(alerts),
        "top_alerts": dict(alerts.most_common(5)),
        "anomaly_share_by_tenth": tenths(flags),
        **timeline.report(),
    }


def check_hdfs(lines: Iterable[bytes], labels: Iterable[str]) -> dict:
    """Labels belong to blocks. A block is anomalous as a whole, over all its lines."""
    known: dict[int, bool] = {}
    repeated_labels = conflicts = invalid_labels = 0
    for row in csv.DictReader(labels):
        block, label = row["BlockId"].removeprefix("blk_"), row["Label"]
        if label not in ("Normal", "Anomaly"):
            invalid_labels += 1
            continue
        problem = label == "Anomaly"
        if int(block) in known:
            repeated_labels += 1
            conflicts += known[int(block)] != problem
        known[int(block)] = problem
    timeline = Timeline()
    total = malformed = without_block = undecodable = 0
    # Position of the first and last line of each block, in order of first appearance.
    seen: dict[int, list[int]] = {}
    for raw in lines:
        total += 1
        line = raw.rstrip(b"\r\n")
        found = HDFS_LINE.match(line)
        if not found:
            malformed += 1
            continue
        try:
            line.decode()
        except UnicodeDecodeError:
            undecodable += 1
        blocks = {int(block) for block in BLOCK.findall(line)}
        without_block += not blocks
        for block in blocks:
            seen.setdefault(block, [total, total])[1] = total
        moment = hdfs_time(found[1], found[2])
        timeline.add(moment, line, any(known.get(block) for block in blocks))
    cut = total * 0.8
    return {
        "lines": total,
        "malformed_lines": malformed,
        "not_utf8_lines": undecodable,
        "lines_without_block": without_block,
        "labelled_blocks": len(known),
        "anomalous_blocks": sum(known.values()),
        "anomaly_share": share(sum(known.values()), len(known)),
        "invalid_labels": invalid_labels,
        "repeated_labels": repeated_labels,
        "conflicting_labels": conflicts,
        "blocks_without_label": len(seen.keys() - known.keys()),
        "labels_without_logs": len(known.keys() - seen.keys()),
        "blocks_across_80_percent_cut": sum(first <= cut < last for first, last in seen.values()),
        "anomaly_share_by_tenth": tenths([known.get(block, False) for block in seen]),
        **timeline.report(),
    }


_days: dict[bytes, int] = {}


def hdfs_time(day: bytes, clock: bytes) -> int:
    if day not in _days:
        parsed = datetime.strptime(day.decode(), "%y%m%d").replace(tzinfo=UTC)
        _days[day] = int(parsed.timestamp())
    return _days[day] + int(clock[:2]) * 3600 + int(clock[2:4]) * 60 + int(clock[4:])


def share(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 0.0


def tenths(flags) -> list[float]:
    """The anomaly share in each tenth of the data, in order. Uneven data needs careful splits."""
    size = len(flags)
    edges = [size * step // 10 for step in range(11)]
    return [share(sum(flags[a:b]), b - a) for a, b in zip(edges, edges[1:], strict=False)]


def check_parser(rows: Iterable[tuple[str, str]]) -> dict:
    """Compare our patterns with the templates that people assigned.

    A message counts as grouped correctly only if its pattern holds exactly the same messages as
    its true template. This is the usual, strict "grouping accuracy" for log parsers.
    """
    patterns, pairs = PatternSet(), Counter()
    for message, template in rows:
        # The parsed files have no level, so everything counts as one service and level.
        pairs[id(patterns.assign("dataset", "info", message, 0)), template] += 1
    ours, truth = Counter(), Counter()
    for (pattern, template), count in pairs.items():
        ours[pattern] += count
        truth[template] += count
    exact = [
        count
        for (pattern, template), count in pairs.items()
        if ours[pattern] == truth[template] == count
    ]
    messages = sum(pairs.values())
    return {
        "messages": messages,
        "true_templates": len(truth),
        "our_patterns": len(ours),
        "grouping_accuracy": share(sum(exact), messages),
        # The same idea counted per template, so rare ones matter as much as common ones.
        "template_f1": round(2 * len(exact) / (len(ours) + len(truth)), 4) if messages else 0.0,
        # Of the messages that share a pattern, how many belong to its main template.
        "purity": share(
            sum(_largest(pairs).values()),
            messages,
        ),
    }


def _largest(pairs: Counter) -> dict[int, int]:
    largest: dict[int, int] = {}
    for (pattern, _), count in pairs.items():
        largest[pattern] = max(count, largest.get(pattern, 0))
    return largest


def check_templates(name: str) -> dict:
    """Check that the labelled file, the raw log and the template list agree."""
    counts: Counter[str] = Counter()
    empty = 0

    def rows():
        nonlocal empty
        with member(name, "_structured.csv") as file:
            for row in csv.DictReader(io.TextIOWrapper(file, "utf-8", newline="")):
                counts[row["EventId"]] += 1
                empty += not row["Content"].strip()
                yield row["Content"], row["EventId"]

    accuracy = check_parser(rows())
    with member(name, "_templates.csv") as file:
        listed = {
            row["EventId"]: int(row["Occurrences"])
            for row in csv.DictReader(io.TextIOWrapper(file, "utf-8", newline=""))
        }
    with member(name, "_full.log") as file:
        lines = sum(1 for _ in file)
    return {
        "lines": lines,
        "labelled_lines": sum(counts.values()),
        "empty_messages": empty,
        "templates_with_wrong_count": sum(
            counts[event] != listed.get(event, 0) for event in counts.keys() | listed.keys()
        ),
        "parser": accuracy,
    }


def check(name: str) -> dict:
    verify(name, archive(name))
    if name == "BGL":
        with member(name, "BGL.log") as lines:
            return check_bgl(lines)
    if name == "HDFS_v1":
        with member(name, "HDFS.log") as lines, member(name, "anomaly_label.csv") as labels:
            return check_hdfs(lines, io.TextIOWrapper(labels, "utf-8", newline=""))
    return check_templates(name)


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate the log datasets")
    parser.add_argument("--only", choices=ARCHIVES, action="append", help="check these datasets")
    parser.add_argument("--download", action="store_true", help="fetch missing archives first")
    options = parser.parse_args()
    REPORTS.mkdir(exist_ok=True)
    for name in options.only or ARCHIVES:
        if options.download and download(name):
            time.sleep(CRAWL_DELAY)
        report = {"dataset": name, "zenodo_record": ARCHIVES[name][0], **check(name)}
        text = json.dumps(report, indent=2) + "\n"
        (REPORTS / f"{name.lower()}.json").write_text(text, encoding="utf-8")
        print(text)


if __name__ == "__main__":
    main()
