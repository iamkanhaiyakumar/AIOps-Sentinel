import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("sklearn")

from ai import classify  # noqa: E402
from ai.classify import bgl_texts, by_hand, compare_texts, incident_table, simulated  # noqa: E402
from ai.incidents import collect  # noqa: E402
from services.faults import FAULTS  # noqa: E402


def log(message="work exceeded its time budget", level="warning", **values):
    usual = {"duration_ms": 1820, "cpu_ms": 0, "database_ms": 30, "memory_mb": 0}
    return {"level": level, "message": message, "attributes": usual | values}


def incidents():
    healthy = log("work completed", "info", duration_ms=80)
    problems = {
        "latency": log(),
        "cpu": log(cpu_ms=1200),
        "memory": log(memory_mb=64),
        "database": log(database_ms=1700),
        "connection": log("connection to dependency failed", "error", error="TimeoutError"),
        "error": log("unhandled error", "error", duration_ms=30, error="ValueError"),
    }
    return [
        {"service": service, "cause": cause, "logs": [healthy, problem]}
        for service in ("Users", "Payments")
        for cause, problem in problems.items()
        for _ in range(5)
    ]


def test_table_uses_the_log_that_shows_the_problem():
    table = incident_table(incidents())
    assert table.apply(by_hand, axis=1).tolist() == table["cause"].tolist()
    # A failure counts even when the healthy request took longer.
    assert table.loc[table["cause"] == "error", "duration_ms"].eq(30).all()


def test_text_alone_cannot_separate_slow_faults():
    report = simulated(incident_table(incidents()))
    methods = report["methods"]
    assert methods["Random Forest, measurements"]["accuracy"] == 1
    # Four causes share one message, so at most one of the four is right.
    assert report["most_any_text_model_can_reach"] == 0.5
    assert methods["Embedding, text"]["accuracy"] <= 0.5
    assert methods["Random Forest, text"]["accuracy"] <= 0.5


def test_collected_incidents_never_name_the_cause():
    rows = collect(per_cause=1, services=("Users",), causes=("connection", "error"))
    assert [row["cause"] for row in rows] == ["connection", "error"]
    for row in rows:
        assert [entry["level"] for entry in row["logs"]] == ["info", "error"]
        values = [entry["attributes"].get("error") for entry in row["logs"]]
        assert not set(FAULTS) & {value for value in values if value}


def bgl(at, category, message):
    return f"{category} {at} d R t R RAS KERNEL FATAL {message}\n".encode()


def test_alerts_are_split_by_time_and_counted_once():
    lines = [bgl(1, "A", "disk 1 lost"), bgl(2, "A", "disk 2 lost"), bgl(3, "-", "fine")]
    lines += [bgl(4, "B", "cache 7 broken"), bgl(10, "A", "disk 9 lost"), bgl(20, "C", "fan off")]
    table, severities = bgl_texts([*lines, b"broken line"], 10, 20)
    assert table.loc[0].tolist() == ["train", "A", "disk <num> lost", 2]
    assert table["split"].tolist() == ["train", "train", "validation", "test"]
    # Severity covers the healthy lines too.
    assert severities["lines"].sum() == 6
    assert set(severities["label"]) == {"FATAL"}


def test_unknown_labels_count_as_wrong(monkeypatch):
    rows = [("train", "A", f"disk {word} lost", 1) for word in ("one", "two", "three")]
    rows += [("train", "B", f"cache {word} broken", 1) for word in ("one", "two", "three")]
    rows += [("validation", "A", "disk one lost", 1), ("test", "C", "fan stopped", 9)]
    rows += [("test", "B", "cache four broken", 1)]
    table = pd.DataFrame(rows, columns=["split", "label", "text", "lines"])
    build = classify.text_embedding
    monkeypatch.setattr(classify, "text_embedding", lambda: build(3))
    report = compare_texts(table)
    assert report["test"]["texts_of_unknown_label"] == 1
    result = report["test"]["methods"]["Random Forest, text"]
    assert (result["accuracy"], result["accuracy_by_lines"]) == (0.5, 0.1)
