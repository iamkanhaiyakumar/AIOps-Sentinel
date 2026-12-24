import random

import pytest
from release_example import release

from services.drift import check, compare
from services.inference import Analyst, CauseModel

CONTENT, MANIFEST = release()
ANALYST = Analyst(500, CauseModel(CONTENT))


def log(duration=85, level="info", message="work completed", service="Users", **values):
    usual = {"duration_ms": duration, "cpu_ms": 0, "database_ms": 33, "memory_mb": 0}
    return {"service": service, "level": level, "message": message, "attributes": usual | values}


def slow(**values):
    return log(1800, "warning", "work exceeded its time budget", **({"cpu_ms": 900} | values))


def states(logs):
    report = check(MANIFEST.reference, ANALYST, logs)
    return report["status"], {r["service"] or r["check"]: r["status"] for r in report["checks"]}


def test_distance_agrees_with_scipy():
    stats = pytest.importorskip("scipy.stats")
    numbers = random.Random(0)  # noqa: S311 - test data
    for size in (5, 40, 300):
        a = [numbers.randint(0, 30) for _ in range(size)]
        b = [numbers.randint(5, 40) for _ in range(size + 7)]
        assert compare(a, b).distance == pytest.approx(stats.ks_2samp(a, b).statistic)
        assert compare(b, a).distance == pytest.approx(compare(a, b).distance)


def test_a_change_must_be_certain_and_large():
    usual = [float(100 + i % 10) for i in range(500)]
    assert not compare(usual, usual[:50]).shifted
    # Certain with this many values, but too small to matter.
    small = compare(usual, [v * 1.1 for v in usual])
    assert small.distance > small.limit and not small.shifted
    assert compare(usual, [v * 1.5 for v in usual]).shifted
    assert compare(usual, [v / 2 for v in usual]).shifted
    with pytest.raises(ValueError):
        compare(usual, [])


def test_usual_logs_are_fine():
    status, found = states([log(80 + i % 10) for i in range(30)] + [slow() for _ in range(20)])
    assert status == "ok" and set(found.values()) == {"ok"}


def test_few_logs_are_not_judged():
    assert states([]) == (
        "unknown",
        {"messages": "unknown", "inputs": "unknown", "agreement": "unknown", "Users": "unknown"},
    )
    assert states([log(400) for _ in range(19)])[0] == "unknown"


@pytest.mark.parametrize(
    ("logs", "place"),
    [
        ([log(130) for _ in range(20)], "Users"),
        ([log(message="cache was refreshed today") for _ in range(20)], "messages"),
        ([slow(duration_ms=9000) for _ in range(20)], "inputs"),
        # The model always says cpu, and the rules see a slow database.
        ([slow(cpu_ms=0, database_ms=1700) for _ in range(20)], "agreement"),
    ],
)
def test_every_kind_of_change_is_noticed(logs, place):
    status, found = states(logs)
    assert status == "drift" and found[place] == "drift"


def test_a_tenth_may_be_unusual():
    logs = [log(message="cache was refreshed today") for _ in range(2)] + [log() for _ in range(18)]
    assert states(logs)[1]["messages"] == "ok"


def test_strange_logs_do_no_harm():
    logs = [log(service="Unknown") for _ in range(30)]
    logs += [slow(duration_ms="x"), slow(cpu_ms=None), slow(duration_ms=float("nan"))]
    assert states(logs)[1]["Unknown"] == "unknown"
