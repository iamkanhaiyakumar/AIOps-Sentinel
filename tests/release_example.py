"""A tiny model with its manifest, shared by the unit and integration tests."""

import json
from datetime import UTC, datetime

from services.inference import CauseModel
from services.releases import Manifest, Reference

FEATURES = ["duration_ms", "cpu_ms", "database_ms", "memory_mb", "failed"]


def release(votes=(4, 1), **changes) -> tuple[bytes, Manifest]:
    """The model is a single leaf: the same answer for everything."""
    leaf = {"feature": [-2], "threshold": [-2.0], "left": [-1], "right": [-1]}
    trees = [leaf | {"votes": [list(votes)]}]
    model = {"features": FEATURES, "classes": ["cpu", "error"], "trees": trees}
    content = json.dumps(model).encode()
    reference = Reference(
        ranges={"duration_ms": (30, 2500), "cpu_ms": (0, 1700), "database_ms": (30, 1900)},
        durations={"Users": [float(80 + i % 10) for i in range(60)]},
        messages=[
            ("Users", "info", "work completed"),
            ("Users", "warning", "work exceeded its time budget"),
        ],
    )
    values = {
        "version": CauseModel(content).version,
        "created": datetime.now(UTC),
        "method": "One leaf",
        "approved": False,
        "scores": {"macro_f1": 0.4},
        "simple_method": "Rule",
        "simple_scores": {"macro_f1": 1.0},
        "incidents": 10,
        "data_md5": "0" * 32,
        "git_commit": "unknown",
        "uncommitted_changes": False,
        "reference": reference,
    }
    return content, Manifest(**(values | changes))
