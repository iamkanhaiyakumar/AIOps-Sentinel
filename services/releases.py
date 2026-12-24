"""Versions of the model that the application uses, and which one is active.

Each version is a folder with the model and its manifest, and never changes once published. Its
name comes from the content of the model, so a changed or damaged file is noticed and refused.
"""

import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from services.inference import CauseModel

Version = Annotated[str, StringConstraints(pattern=r"^forest-[0-9a-f]{12}$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Reference(Strict):
    """What the logs looked like in training. services/drift.py compares new logs with it."""

    # Smallest and largest value of each input.
    ranges: dict[str, tuple[float, float]]
    # Duration of healthy work for each service, in milliseconds.
    durations: dict[str, list[float]]
    # Service, level and text of every kind of message.
    messages: list[tuple[str, str, str]]


class Manifest(Strict):
    version: Version
    created: AwareDatetime
    method: str
    approved: bool
    scores: dict[str, float]
    simple_method: str
    simple_scores: dict[str, float]
    incidents: int
    data_md5: str
    git_commit: str
    uncommitted_changes: bool
    reference: Reference

    def summary(self) -> dict:
        """Everything except the long lists of the reference."""
        return self.model_dump(mode="json", exclude={"reference"})


class Selection(Strict):
    version: Version
    since: AwareDatetime


class History(Strict):
    """The selected versions, oldest first. The last one is active."""

    selected: list[Selection] = Field(min_length=1)


@dataclass(frozen=True)
class Release:
    model: CauseModel
    manifest: Manifest


def replace(path: Path, content: bytes) -> None:
    """Write a file so that a reader sees the old or the new content, never a part."""
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".new-")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


class Releases:
    def __init__(self, folder: Path):
        self.folder = folder
        self.pointer = folder / "active.json"

    def publish(self, content: bytes, manifest: Manifest) -> bool:
        """Add a version. Returns False if it exists already, which then stays as it is."""
        if CauseModel(content).version != manifest.version:
            raise ValueError("the manifest belongs to another model")
        target = self.folder / manifest.version
        if target.exists():
            self.load(manifest.version)
            return False
        self.folder.mkdir(parents=True, exist_ok=True)
        draft = Path(tempfile.mkdtemp(dir=self.folder, prefix=".new-"))
        try:
            (draft / "model.json").write_bytes(content)
            (draft / "manifest.json").write_text(manifest.model_dump_json(indent=1), "utf-8")
            os.replace(draft, target)
        except BaseException:
            shutil.rmtree(draft, ignore_errors=True)
            raise
        return True

    def manifest(self, version: str) -> Manifest:
        # Only names that exist as folders here are accepted, never a path.
        if version not in self.names():
            raise ValueError("unknown version")
        file = self.folder / version / "manifest.json"
        manifest = Manifest.model_validate_json(file.read_bytes())
        if manifest.version != version:
            raise ValueError("the manifest belongs to another model")
        return manifest

    def load(self, version: str) -> Release:
        manifest = self.manifest(version)
        model = CauseModel((self.folder / version / "model.json").read_bytes())
        if model.version != version:
            raise ValueError("the model was changed after it was published")
        return Release(model, manifest)

    def names(self) -> list[str]:
        if not self.folder.is_dir():
            return []
        return sorted(p.name for p in self.folder.glob("forest-*") if p.is_dir())

    def summaries(self) -> list[dict]:
        """Every readable version, newest first."""
        found = []
        for name in self.names():
            try:
                found.append(self.manifest(name).summary())
            except (OSError, ValueError):
                found.append({"version": name, "created": None, "damaged": True})
        return sorted(found, key=lambda row: row["created"] or "", reverse=True)

    def history(self) -> list[Selection]:
        try:
            content = self.pointer.read_bytes()
        except FileNotFoundError:
            return []
        return History.model_validate_json(content).selected

    def selected(self) -> str | None:
        chosen = self.history()
        return chosen[-1].version if chosen else None

    def use(self, version: str) -> None:
        """Select a version, after checking that it can be loaded."""
        self.load(version)
        chosen = self.history()
        if not chosen or chosen[-1].version != version:
            self._save([*chosen, Selection(version=version, since=datetime.now(UTC))])

    def rollback(self) -> str:
        """Go back to the version selected before the current one."""
        chosen = self.history()
        if len(chosen) < 2:
            raise ValueError("there is no earlier version")
        self.load(chosen[-2].version)
        self._save(chosen[:-1])
        return chosen[-2].version

    def _save(self, chosen: list[Selection]) -> None:
        content = History(selected=chosen).model_dump(mode="json")
        replace(self.pointer, json.dumps(content, indent=1).encode())


def load_active(folder: Path | None) -> tuple[Release | None, str | None]:
    """The active release, or why there is none. A damaged one must not stop the application."""
    if not folder:
        return None, None
    try:
        releases = Releases(folder)
        version = releases.selected()
        return (releases.load(version), None) if version else (None, "NothingSelected")
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        return None, type(exc).__name__
