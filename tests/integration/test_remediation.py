"""A person decides, the action runs once, and a change that does not help is undone."""

import json
import threading
import time

import pytest
from conftest import HEADERS, OWNER
from document_example import WordReranker
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_agents import investigate, store
from test_alerts import TOKEN, failed, fine, log
from test_demo import Demo

from apps.api import main
from apps.api.main import create_app
from services import remediation
from services.demo_client import DemoUnavailable, Measurement
from services.remediation import NotOpen


@pytest.fixture
def api(settings):
    app = create_app(main.Settings(**(settings.model_dump() | {"ingest_token": TOKEN})))
    app.state.knowledge.reranker = WordReranker()
    with TestClient(app, headers=HEADERS) as client:
        assert client.post("/api/auth/signup", json=OWNER).status_code == 201
        client.workspace = client.get("/api/auth/me").json()["tenant"]
        yield client
    app.state.store.engine.dispose()


def broken(api, kind="database", service="Users"):
    """A fault with the logs that it would cause, and the finished investigation."""
    assert api.put(f"/api/simulation/{service}", json={"fault": kind}).is_success
    store(api, fine(api, 30, service=service), log(api, 1, service=service))
    return investigate(api, service)


def is_broken(api, service="Users"):
    found = api.get("/api/overview").json()["services"]
    return next(s["fault"] for s in found if s["name"] == service)


def decide(api, proposal, decision="approve"):
    return api.post(f"/api/remediations/{proposal['id']}/{decision}")


def history(api):
    return api.get("/api/remediations").json()["remediations"]


def test_nothing_changes_before_the_approval(api):
    report = broken(api)
    proposal = report["remediation"]
    assert proposal["status"] == "proposed" and proposal["title"] == "Restore service"
    assert proposal["confidence"] == report["root"]["confidence"] == "high"
    assert "Users" in proposal["plan"][0] and "previous setting" in proposal["plan"][-1]
    assert is_broken(api)
    done = decide(api, proposal)
    assert done.status_code == 200
    assert done.json()["status"] == "succeeded" and "83 ms and 83 ms" in done.json()["result"]
    assert done.json()["decided_by"] == "owner" and not is_broken(api)
    # Each decision counts once.
    assert decide(api, proposal).status_code == decide(api, proposal, "reject").status_code == 409


def test_the_agents_report_in_order(api):
    report = broken(api)
    agents = list(dict.fromkeys(s["agent"] for s in report["steps"]))
    assert agents == ["investigation", "root cause", "knowledge", "remediation"]
    assert "slow" in report["root"]["statement"]


def test_a_rejected_proposal_changes_nothing(api):
    proposal = broken(api)["remediation"]
    assert decide(api, proposal, "reject").json()["status"] == "rejected"
    assert decide(api, proposal).status_code == 409 and is_broken(api)
    assert [row["status"] for row in history(api)] == ["rejected"]


@pytest.mark.parametrize("measured", [Measurement(1900), Measurement(40, failed=True)])
def test_a_change_that_does_not_help_is_undone(api, monkeypatch, measured):
    proposal = broken(api)["remediation"]
    sandbox = api.app.state.remediations.sandbox
    changes = []
    monkeypatch.setattr(sandbox, "set", lambda tenant, service, fault: changes.append(fault))
    monkeypatch.setattr(sandbox, "measure", lambda *_: measured)
    done = decide(api, proposal).json()
    assert done["status"] == "rolled_back" and "put back" in done["result"]
    assert changes == [None, "database"]


def test_the_injected_fault_stays_secret(api, monkeypatch):
    # The logs say "slow", the injected fault is another one.
    report = broken(api, "memory")
    sandbox = api.app.state.remediations.sandbox
    monkeypatch.setattr(sandbox, "measure", lambda *_: Measurement(1900))
    done = decide(api, report["remediation"]).json()
    assert done["status"] == "rolled_back"
    assert "memory" not in json.dumps([report["root"], done])


def test_an_unreachable_service_is_reported(api, monkeypatch):
    sandbox = api.app.state.remediations.sandbox

    def gone(*_):
        raise DemoUnavailable("Users")

    proposal = broken(api)["remediation"]
    with monkeypatch.context() as patch:
        patch.setattr(sandbox, "setting", gone)
        done = decide(api, proposal).json()
        assert done["status"] == "failed" and "Nothing was changed" in done["result"]
        assert investigate(api)["remediation"]["status"] == "failed"
    proposal = investigate(api)["remediation"]
    monkeypatch.setattr(sandbox, "measure", gone)
    done = decide(api, proposal).json()
    assert done["status"] == "failed" and "could not be put back" in done["result"]


def test_a_service_that_recovered_is_left_alone(api):
    proposal = broken(api)["remediation"]
    api.put("/api/simulation/Users", json={"fault": False})
    done = decide(api, proposal).json()
    assert done["status"] == "not_needed" and "Nothing was changed" in done["result"]


def test_no_proposal_without_a_fault_or_a_cause(api):
    store(api, log(api, 1))
    report = investigate(api)
    assert report["remediation"] is None
    assert report["steps"][-1] == {"agent": "remediation", "action": "nothing to propose"}
    api.put("/api/simulation/Payments", json={"fault": True})
    store(api, log(api, 1, service="Payments", attributes={"duration_ms": 1800}))
    report = investigate(api, "Payments")
    assert report["root"]["confidence"] == "none" and report["remediation"] is None


def test_old_proposals_are_replaced_or_expire(api, monkeypatch):
    first = broken(api)["remediation"]
    second = investigate(api)["remediation"]
    assert decide(api, first).status_code == 409
    assert [row["status"] for row in history(api)] == ["proposed", "replaced"]
    monkeypatch.setattr(remediation, "VALID_MS", -1)
    assert decide(api, second).status_code == 409 and is_broken(api)
    assert history(api)[0]["status"] == "expired"


def test_an_interrupted_action_does_not_block_the_service(api):
    proposal = broken(api)["remediation"]
    engine = api.app.state.store.engine
    with engine.begin() as db:
        db.execute(text("UPDATE remediations SET status='running', decided=1"))
    assert history(api)[0]["status"] == "failed" and "Interrupted" in history(api)[0]["result"]
    again = investigate(api)["remediation"]
    assert again["id"] != proposal["id"] and decide(api, again).json()["status"] == "succeeded"


def test_simultaneous_approvals_run_the_action_once(api, monkeypatch):
    proposal = broken(api)["remediation"]
    store_, runs, results = api.app.state.remediations, [], []
    original = store_._run

    def slow(tenant, row):
        runs.append(row["id"])
        time.sleep(0.1)
        return original(tenant, row)

    monkeypatch.setattr(store_, "_run", slow)

    def approve():
        try:
            results.append(store_.approve(api.workspace, proposal["id"], "owner")["status"])
        except NotOpen:
            results.append("refused")

    threads = [threading.Thread(target=approve) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert runs == [proposal["id"]] and sorted(results) == ["refused"] * 3 + ["succeeded"]


def test_workspaces_and_roles(api):
    proposal = broken(api)["remediation"]
    guest = TestClient(api.app, headers=HEADERS)
    assert guest.get("/api/remediations").status_code == 401
    assert decide(guest, proposal).status_code == 401
    api.post("/api/members", json=OWNER | {"username": "viewer", "role": "viewer"})
    viewer = TestClient(api.app, headers=HEADERS)
    viewer.post("/api/auth/login", json=OWNER | {"username": "viewer"})
    assert len(history(viewer)) == 1
    assert (
        decide(viewer, proposal).status_code
        == decide(viewer, proposal, "reject").status_code
        == 403
    )
    stranger = TestClient(api.app, headers=HEADERS)
    stranger.post("/api/auth/signup", json=OWNER | {"username": "stranger"})
    assert history(stranger) == [] and decide(stranger, proposal).status_code == 404
    assert api.post("/api/remediations/0/approve").status_code == 422
    assert is_broken(api)


def test_a_failing_agent_does_not_stop_the_others(api, monkeypatch):
    def fail(*_, **__):
        raise RuntimeError

    monkeypatch.setattr(api.app.state.knowledge, "search", fail)
    report = broken(api)
    assert {"agent": "knowledge", "action": "failed"} in report["steps"]
    assert report["advice"] == [] and report["root"]["cause"] and report["remediation"]


def test_the_origin_of_a_failed_request(api):
    trace = "b" * 32
    store(
        api,
        failed(api, 3, service="Payments", trace_id=trace),
        failed(api, 2, service="Users", trace_id=trace),
    )
    assert investigate(api, "Users")["root"]["service"] == "Payments"
    assert investigate(api, "Payments")["root"]["service"] == "Payments"


def test_with_a_real_service(settings):
    demo = Demo("Users")
    urls = {name: demo.url for name in ("Payments", "Authentication", "Users")}
    changes = {"ingest_token": TOKEN, "demo_urls": urls}
    app = create_app(main.Settings(**(settings.model_dump() | changes)))
    try:
        with TestClient(app, headers=HEADERS) as client:
            client.post("/api/auth/signup", json=OWNER)
            client.workspace = client.get("/api/auth/me").json()["tenant"]
            proposal = broken(client, "connection")["remediation"]
            sandbox = app.state.remediations.sandbox
            assert sandbox.setting(client.workspace, "Users") == "connection"
            assert decide(client, proposal).json()["status"] == "succeeded"
            assert sandbox.setting(client.workspace, "Users") is None

            proposal = broken(client, "error")["remediation"]
            threshold, app.state.store.threshold = app.state.store.threshold, 1
            done = decide(client, proposal).json()
            app.state.store.threshold = threshold
            assert done["status"] == "rolled_back"
            assert sandbox.setting(client.workspace, "Users") == "error"

            proposal = investigate(client)["remediation"]
            demo.stop()
            assert decide(client, proposal).json()["status"] == "failed"
            report = investigate(client)
            assert report["root"]["cause"] and report["remediation"]["status"] == "failed"
    finally:
        demo.stop()
        app.state.store.engine.dispose()
