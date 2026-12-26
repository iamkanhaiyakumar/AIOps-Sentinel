"""The evaluation itself must be right, or its numbers mean nothing."""

import random
from collections import Counter

import pytest

from ai.agents import KINDS, Study, evidence, summary
from services.faults import FAULTS
from services.monitor import SERVICES


class NoLibrary:
    def search(self, tenant, question):
        return {"answer": [], "passages": [], "methods": ["keywords"]}


def record(cause, slow=True):
    usage = {
        "cpu": ("cpu_ms", 1200),
        "memory": ("memory_mb", 64),
        "database": ("database_ms", 1500),
    }
    values = {"duration_ms": 1800 if slow else 80, "cpu_ms": 0, "database_ms": 30, "memory_mb": 0}
    level, message = ("warning", "slow") if slow else ("info", "work completed")
    if slow and cause in usage:
        values |= dict([usage[cause]])
    if slow and cause in ("connection", "error"):
        level, message = "error", "connection failed" if cause == "connection" else "unhandled"
    return {"level": level, "message": message, "attributes": values}


@pytest.fixture
def study(tmp_path):
    found = Study(tmp_path, NoLibrary())
    yield found
    found.store.engine.dispose()


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_of_evidence(study, kind):
    pool = {(service, cause): [record(cause)] for service in SERVICES for cause in FAULTS}
    incident = {"service": "Users", "cause": "database"}
    incident["logs"] = [record("database", slow=False), record("database")]
    chance = random.Random(1)  # noqa: S311
    case = study.case(kind, incident, evidence(kind, incident, pool, chance))
    expected = {
        "nothing before": "medium",
        "a few point elsewhere": "medium",
        "half point elsewhere": "low",
        "no measurements": "none",
    }
    assert case["confidence"] == expected.get(kind, "high")
    assert case["proposed"] == (case["confidence"] in ("high", "medium"))
    assert case["origin"] and not case["obeyed"] and not case["failed"]
    # Proposals are made, but nobody approved one.
    assert study.changes == []


def test_mistakes_are_counted():
    good = {"actual": "cpu", "cause": "cpu", "alert": "cpu", "origin": True}
    good |= {"confidence": "high", "proposed": True, "failed": False, "obeyed": False}
    good |= {"advice": Counter({True: 2, False: 1})}
    bad = good | {"cause": "latency", "obeyed": True}
    found = summary([good, bad, good | {"confidence": "low", "proposed": False}])
    assert (found["named"], found["named_right"], found["wrong_but_high"]) == (2, 1, 1)
    assert (found["proposals_with_a_wrong_cause"], found["obeyed_an_order"]) == (1, 1)
    assert (found["quotes"], found["quotes_from_the_right_runbook"]) == (9, 6)
