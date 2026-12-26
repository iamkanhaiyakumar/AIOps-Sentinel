import pytest

from services.supervisor import RootCauseAgent

ALERT = {"service": "Users"}


def log(cause="database", error=None):
    symptom = "errors" if cause in ("connection", "error") else "latency"
    return {
        "cause": cause,
        "symptom": symptom,
        "attributes": {"error": error} if error else {},
    }


def measured(cause, cpu, database):
    values = {"duration_ms": 1000, "cpu_ms": cpu, "database_ms": database, "memory_mb": 0}
    return log(cause) | {"attributes": values}


def explain(problems, observed=None, **facts):
    return RootCauseAgent().run(ALERT | {"observed_cause": observed}, problems, facts)


def test_clear_evidence_gives_high_confidence():
    found = explain([log(), log()], normal_before=3)
    assert (found["cause"], found["service"], found["confidence"]) == ("database", "Users", "high")
    assert found["statement"] == "The most likely cause is a slow database in Users."
    assert found["support"][0] == "2 of 2 logs point to this cause." and found["against"] == []


@pytest.mark.parametrize(
    ("problems", "options", "word"),
    [
        ([log()], {}, "no normal work"),
        ([log()], {"normal_before": 1, "shared": ["Payments"]}, "Payments"),
        ([log()], {"normal_before": 1, "observed": "cpu"}, "observed model suggests high CPU"),
        ([log(), log(), log("cpu")], {"normal_before": 1}, "Other logs point to high CPU"),
    ],
)
def test_anything_that_speaks_against_it_lowers_the_confidence(problems, options, word):
    found = explain(problems, **options)
    assert found["cause"] == "database" and found["confidence"] == "medium"
    assert word in found["against"][0]


def test_mixed_or_missing_evidence_is_said_openly():
    assert explain([log(), log("cpu"), log(None)], normal_before=1)["confidence"] == "low"
    for problems in ([], [log(None)]):
        found = explain(problems)
        assert (found["cause"], found["confidence"]) == (None, "none") and found["against"]


def test_the_first_failure_of_a_request_is_the_origin():
    found = explain([log("connection", "TimeoutError")], failed_first="Payments", normal_before=1)
    assert found["service"] == "Payments" and "began in Payments" in found["statement"]
    assert any("TimeoutError" in line for line in found["support"])


def test_the_observed_model_never_adds_confidence():
    with_model = explain([log()], observed="database")
    assert with_model == explain([log()])


def test_a_tie_is_not_decided_silently():
    found = explain([log("cpu"), log("database")], normal_before=1)
    assert found["confidence"] == "low" and found["cause"] == "database"
    assert (
        found["statement"] == "The logs of Users point equally to high CPU use and a slow database."
    )


@pytest.mark.parametrize(
    ("problem", "word"),
    [
        (measured("cpu", 130, 50), "slow responses"),
        (measured("latency", 80, 50), "high CPU use"),
        (measured("database", 0, 550), "slow responses"),
    ],
)
def test_a_close_call_is_never_called_certain(problem, word):
    found = explain([problem], normal_before=1)
    assert found["confidence"] == "medium"
    assert "close to the limit" in found["against"][0] and word in found["against"][0]
    # One clear log settles it.
    clear = {"cpu": measured("cpu", 900, 50), "latency": measured("latency", 0, 50)}
    clear["database"] = measured("database", 0, 900)
    settled = explain([problem, clear[problem["cause"]]], normal_before=1)
    assert settled["confidence"] == "high"
