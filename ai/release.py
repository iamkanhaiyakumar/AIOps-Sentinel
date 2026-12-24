"""Publish, select and roll back the model that the application uses.

Run from the project folder:
python -m ai.release publish            adds data/models/incident-cause.json as a new version
python -m ai.release list               shows all versions
python -m ai.release use VERSION        selects a version
python -m ai.release rollback           returns to the version selected before
The API and the log worker read the selection when they start.
"""

import argparse
import hashlib
import json
from datetime import UTC, datetime

from ai.anomaly import MODELS
from ai.classify import MEASUREMENTS, incident_table
from ai.datasets import REPORTS
from ai.incidents import FILE
from ai.sources import code_version
from services.inference import CauseModel
from services.releases import Manifest, Reference, Releases

FOLDER = MODELS / "releases"
TASK, METHOD = "incident-cause", "Random Forest, measurements"


def reference(incidents: list[dict]) -> Reference:
    table = incident_table(incidents)
    durations: dict[str, list[float]] = {}
    messages = set()
    for incident in incidents:
        for log in incident["logs"]:
            messages.add((incident["service"], log["level"], log["message"]))
            if log["level"] == "info":
                values = durations.setdefault(incident["service"], [])
                values.append(log["attributes"]["duration_ms"])
    return Reference(
        ranges={k: (float(table[k].min()), float(table[k].max())) for k in MEASUREMENTS},
        durations={service: sorted(values) for service, values in durations.items()},
        messages=sorted(messages),
    )


def describe(content: bytes, data: bytes, judged: dict) -> Manifest:
    """What the version is, where it comes from and how good it was."""
    incidents = [json.loads(line) for line in data.splitlines()]
    simple = judged["best_simple_method"]
    commit, changed = code_version()
    return Manifest(
        version=CauseModel(content).version,
        created=datetime.now(UTC),
        method=METHOD,
        # The approval of the task counts only for its best model.
        approved=judged["approved"] and judged["best_model"] == METHOD,
        scores=judged["methods"][METHOD]["validation"],
        simple_method=simple,
        simple_scores=judged["methods"][simple]["validation"],
        incidents=len(incidents),
        data_md5=hashlib.md5(data, usedforsecurity=False).hexdigest(),
        git_commit=commit,
        uncommitted_changes=changed,
        reference=reference(incidents),
    )


def main(arguments: list[str] | None = None, releases: Releases | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m ai.release")
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("publish", "list", "rollback"):
        actions.add_parser(name)
    actions.add_parser("use").add_argument("version")
    options = parser.parse_args(arguments)
    releases = releases or Releases(FOLDER)
    if options.action == "publish":
        judged = json.loads((REPORTS / "evaluation.json").read_text(encoding="utf-8"))[TASK]
        content = (MODELS / "incident-cause.json").read_bytes()
        manifest = describe(content, FILE.read_bytes(), judged)
        new = releases.publish(content, manifest)
        print(manifest.version, "published" if new else "exists already")
        return
    try:
        if options.action == "use":
            releases.use(options.version)
        elif options.action == "rollback":
            releases.rollback()
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Not changed: {exc}\n")
    selected = releases.selected()
    for row in releases.summaries():
        mark = "*" if row["version"] == selected else " "
        state = "damaged" if row.get("damaged") else f"{row['created'][:16]} {row['scores']}"
        print(mark, row["version"], state)
    if options.action != "list":
        print("Restart the API and the log worker to load it.")


if __name__ == "__main__":
    main()
