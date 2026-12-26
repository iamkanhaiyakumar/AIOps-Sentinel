"""Which code produced a model."""

import subprocess

from ai.datasets import ROOT


def code_version() -> tuple[str, bool]:
    """The current Git commit, and whether files differ from it."""
    git = ["git", "-C", str(ROOT)]
    commit = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True)  # noqa: S603
    changes = subprocess.run([*git, "status", "--porcelain"], capture_output=True, text=True)  # noqa: S603
    return commit.stdout.strip() or "unknown", bool(changes.stdout.strip())
