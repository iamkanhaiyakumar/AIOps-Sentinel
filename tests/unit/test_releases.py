import json

import pytest
from release_example import release

from services import releases as module
from services.releases import Releases, load_active


@pytest.fixture
def store(tmp_path):
    return Releases(tmp_path / "releases")


def two(store):
    versions = []
    for votes in ((4, 1), (1, 4)):
        content, manifest = release(votes)
        assert store.publish(content, manifest)
        versions.append(manifest.version)
    return versions


def test_select_and_roll_back(store):
    first, second = two(store)
    assert store.selected() is None and load_active(store.folder) == (None, "NothingSelected")
    store.use(first)
    store.use(second)
    store.use(second)
    assert load_active(store.folder)[0].model.version == second
    assert store.rollback() == first
    active, problem = load_active(store.folder)
    assert active.model.version == first and problem is None
    # Selecting a version twice in a row is not a step to go back to.
    with pytest.raises(ValueError, match="no earlier"):
        store.rollback()
    assert store.selected() == first


def test_a_published_version_never_changes(store):
    content, manifest = release()
    assert store.publish(content, manifest)
    assert not store.publish(content, manifest.model_copy(update={"incidents": 99}))
    assert store.manifest(manifest.version).incidents == 10
    with pytest.raises(ValueError, match="another model"):
        store.publish(release((1, 4))[0], manifest)
    assert store.names() == [manifest.version]


def test_changed_files_are_refused_and_the_selection_stays(store):
    first, second = two(store)
    store.use(first)
    store.use(second)
    # Valid content, but not what was published.
    (store.folder / first / "model.json").write_bytes(release((2, 3))[0])
    with pytest.raises(ValueError, match="changed"):
        store.rollback()
    with pytest.raises(ValueError, match="changed"):
        store.use(first)
    assert store.selected() == second
    (store.folder / second / "model.json").write_bytes(b"{}")
    assert load_active(store.folder) == (None, "KeyError")
    (store.folder / second / "manifest.json").write_text("{}")
    assert [row.get("damaged", False) for row in store.summaries()] == [False, True]


def test_versions_cannot_leave_the_folder(store):
    two(store)
    for name in ("../releases", "forest-000000000000", "", "forest-*", "C:/"):
        with pytest.raises(ValueError):
            store.use(name)
    for content in ('{"selected": [{"version": "../x", "since": "2026-01-01T00:00:00Z"}]}', "x"):
        store.pointer.write_text(content)
        assert load_active(store.folder)[0] is None


def test_an_interrupted_write_keeps_the_old_state(store, monkeypatch):
    first, second = two(store)
    store.use(first)
    with monkeypatch.context() as patch:
        patch.setattr(module.os, "replace", lambda *_: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            store.use(second)
        with pytest.raises(ZeroDivisionError):
            store.publish(*release((3, 2)))
    assert store.selected() == first and store.names() == sorted((first, second))
    assert not list(store.folder.glob(".new-*"))


def test_nothing_configured_or_missing(tmp_path):
    assert load_active(None) == (None, None)
    assert load_active(tmp_path / "none") == (None, "NothingSelected")


def test_command_line(store, capsys):
    pytest.importorskip("sklearn")
    pytest.importorskip("xgboost")
    from ai.release import describe, main

    first, second = two(store)
    main(["use", first], store)
    main(["use", second], store)
    capsys.readouterr()
    main(["rollback"], store)
    assert f"* {first}" in capsys.readouterr().out
    for wrong in (["use", "forest-1"], ["rollback"]):
        with pytest.raises(SystemExit) as stopped:
            main(wrong, store)
        assert stopped.value.code == 1
    assert store.selected() == first

    values = {"cpu_ms": 0, "database_ms": 30, "memory_mb": 0}
    logs = [
        {"level": "info", "message": "done", "attributes": values | {"duration_ms": 80}},
        {"level": "warning", "message": "slow", "attributes": values | {"duration_ms": 1800}},
    ]
    data = json.dumps({"service": "Users", "cause": "latency", "logs": logs}).encode()
    methods = {
        "Random Forest, measurements": {"validation": {"macro_f1": 0.9}},
        "Rule": {"validation": {"macro_f1": 1.0}},
    }
    judged = {"best_simple_method": "Rule", "best_model": "Other", "methods": methods}
    manifest = describe(release()[0], data, judged | {"approved": True})
    # The approval belongs to another model.
    assert not manifest.approved
    assert manifest.reference.durations == {"Users": [80.0]}
    assert manifest.reference.ranges["duration_ms"] == (1800, 1800)
