import os
import threading
import time
from uuid import uuid4

import pytest
from conftest import HEADERS, OWNER
from document_example import WordEmbedder, pdf
from fastapi.testclient import TestClient

from apps.api import main
from apps.api.main import create_app
from services.documents import DocumentStore, TooManyDocuments
from services.knowledge import KnowledgeIndex, SearchUnavailable, connect

QDRANT = os.getenv("SENTINEL_TEST_QDRANT")
GATEWAY = b"# Gateway\n## Restart\nRestart the payment gateway with care.\n## Contact\nAsk Priya."
QUEUE = b"# Queue\nEmpty the message queue slowly."


@pytest.fixture(params=["local"] + (["server"] if QDRANT else []))
def qdrant(request, tmp_path):
    if request.param == "server":
        client = connect(QDRANT, os.getenv("SENTINEL_QDRANT_KEY"), None)
    else:
        client = connect(None, None, tmp_path / "qdrant")
    client.prefix = "test-" + uuid4().hex
    yield client
    for found in client.get_collections().collections:
        if found.name.startswith(client.prefix):
            client.delete_collection(found.name)
    client.close()


def build(settings, client, embedder=None):
    """The application with a small model. Its background thread only starts inside `with`."""
    app = create_app(settings)
    if client:
        app.state.knowledge.index = KnowledgeIndex(
            client, embedder or WordEmbedder(), client.prefix
        )
    return app


@pytest.fixture
def api(settings, qdrant):
    app = build(settings, qdrant)
    with TestClient(app, headers=HEADERS) as client:
        assert client.post("/api/auth/signup", json=OWNER).status_code == 201
        yield client
    app.state.store.engine.dispose()


def upload(client, name="gateway.md", content=GATEWAY):
    return client.post("/api/documents", files={"file": (name, content)})


def listed(client):
    return client.get("/api/documents").json()["documents"]


def search(client, question="restart the payment gateway", **options):
    client.app.state.knowledge.update()
    answer = client.post("/api/documents/search", json={"question": question} | options)
    assert answer.status_code == 200, answer.text
    return answer.json()["passages"]


def newcomer(app, name="stranger"):
    client = TestClient(app, headers=HEADERS)
    assert client.post("/api/auth/signup", json=OWNER | {"username": name}).status_code == 201
    return client


def test_add_read_and_find(api):
    added = upload(api)
    assert added.status_code == 201 and added.json()["changed"]
    upload(api, "queue.md", QUEUE)
    first, second = search(api, limit=2)
    assert first["title"] == "gateway" and first["heading"] == "Gateway > Restart"
    assert first["content"] == "Restart the payment gateway with care."
    assert first["score"] > second["score"]
    (row, _) = listed(api)
    assert row["searchable"] and (row["parts"], row["version"]) == (2, 1)
    assert row["updated_by"] == "owner"
    found = api.get(f"/api/documents/{row['id']}").json()
    assert [part["heading"] for part in found["parts"]] == [
        "Gateway > Restart",
        "Gateway > Contact",
    ]


def test_pdf_passages_name_their_page(api):
    assert upload(api, "manual.pdf", pdf("Nothing here", "Drain the turbine first")).is_success
    assert search(api, "drain the turbine", limit=1)[0]["page"] == 2


def test_a_new_version_replaces_the_old_one(api):
    number = upload(api).json()["id"]
    again = upload(api).json()
    assert again == {"id": number, "title": "gateway", "changed": False}
    assert search(api)
    assert upload(api, content=b"Call the vendor hotline.").json()["id"] == number
    assert (listed(api)[0]["version"], listed(api)[0]["searchable"]) == (2, False)
    (only,) = search(api)
    assert (only["content"], only["version"]) == ("Call the vendor hotline.", 2)
    index = api.app.state.knowledge.index
    assert len(index.nearest(api.get("/api/auth/me").json()["tenant"], "gateway", 10)) == 1


def test_deleted_documents_disappear_at_once(api, monkeypatch):
    number = upload(api).json()["id"]
    assert search(api)
    knowledge = api.app.state.knowledge
    with monkeypatch.context() as patch:
        # The index has not heard of it yet.
        patch.setattr(knowledge, "update", lambda: 0)
        assert api.delete(f"/api/documents/{number}").status_code == 204
        assert api.post("/api/documents/search", json={"question": "gateway"}).json() == {
            "passages": []
        }
    assert listed(api) == [] and api.get(f"/api/documents/{number}").status_code == 404
    assert api.delete(f"/api/documents/{number}").status_code == 404
    knowledge.update()
    assert knowledge.documents.waiting(knowledge.index.collection) == []
    assert knowledge.index.nearest(api.get("/api/auth/me").json()["tenant"], "gateway", 5) == []
    # The title is free again.
    assert upload(api).json()["changed"]


def test_workspaces_and_roles(api):
    number = upload(api).json()["id"]
    assert search(api)
    other = newcomer(api.app)
    assert listed(other) == [] and search(other) == []
    assert other.get(f"/api/documents/{number}").status_code == 404
    assert other.delete(f"/api/documents/{number}").status_code == 404
    upload(other, content=b"Restart the payment gateway tomorrow.")
    assert [p["content"] for p in search(other)] == ["Restart the payment gateway tomorrow."]
    assert all("tomorrow" not in p["content"] for p in search(api))
    for role, allowed in (("viewer", False), ("operator", True)):
        member = OWNER | {"username": role, "role": role}
        assert api.post("/api/members", json=member).status_code == 201
        with TestClient(api.app, headers=HEADERS) as client:
            assert client.get("/api/documents").status_code == 401
            assert client.post("/api/documents/search", json={"question": "abc"}).status_code == 401
            client.post("/api/auth/login", json=OWNER | {"username": role})
            assert len(search(client)) == 2
            assert upload(client, f"{role}.md").status_code == (201 if allowed else 403)
            starter = client.post("/api/documents/starter").status_code
            assert starter == (200 if allowed else 403)
            assert client.delete(f"/api/documents/{number}").status_code == 403


def test_invalid_input(api):
    for name, content in (("x.exe", b"MZ"), ("x.pdf", b"text"), ("x.md", b""), ("x.md", b"\xff")):
        answer = upload(api, name, content)
        assert answer.status_code == 422 and answer.json()["detail"]
    assert api.post("/api/documents").status_code == 422
    assert upload(api, "big.txt", b"x" * 1_100_000).status_code == 413
    for wrong in ({"question": "a"}, {"question": "x" * 501}, {"question": "abc", "limit": 11}, {}):
        assert api.post("/api/documents/search", json=wrong).status_code == 422
    assert api.post("/api/documents/search", json={"question": "a\x00bc"}).status_code == 422
    assert listed(api) == []


def test_starter_runbooks_are_added_once(api):
    assert api.post("/api/documents/starter").json() == {"added": 8}
    upload(api, "high-cpu.md", b"Our own version.")
    assert api.post("/api/documents/starter").json() == {"added": 0}
    assert len(listed(api)) == 8
    assert search(api, "own version", limit=1)[0]["content"] == "Our own version."


def test_an_outage_only_delays_the_search(api, monkeypatch):
    knowledge = api.app.state.knowledge
    client = knowledge.index.client
    with monkeypatch.context() as patch:
        patch.setattr(knowledge.index, "client", None)
        assert upload(api).status_code == 201
        assert listed(api)[0]["searchable"] is False
        with pytest.raises(SearchUnavailable):
            knowledge.update()
        answer = api.post("/api/documents/search", json={"question": "gateway"})
        assert answer.status_code == 503
        assert answer.json() == {"detail": "Knowledge search unavailable"}
    assert knowledge.index.client is client
    assert search(api)


def test_a_lost_index_is_built_again(api):
    upload(api)
    assert search(api)
    knowledge = api.app.state.knowledge
    knowledge.index.client.delete_collection(knowledge.index.collection)
    assert search(api)


def test_a_broken_document_does_not_stop_the_others(api, monkeypatch):
    index = api.app.state.knowledge.index
    store = index.store

    def picky(document, parts):
        if document["title"] == "gateway":
            raise ValueError
        store(document, parts)

    monkeypatch.setattr(index, "store", picky)
    upload(api)
    upload(api, "queue.md", QUEUE)
    assert [p["title"] for p in search(api, "queue")] == ["queue"]
    assert [row["searchable"] for row in listed(api)] == [False, True]


def test_restart_and_change_of_model(settings, qdrant):
    first = build(settings, qdrant)
    client = TestClient(first, headers=HEADERS)
    client.post("/api/auth/signup", json=OWNER)
    upload(client)
    assert search(client)
    first.state.store.engine.dispose()

    same = WordEmbedder()
    again = build(settings, qdrant, same)
    client = TestClient(again, headers=HEADERS)
    client.post("/api/auth/login", json=OWNER)
    assert listed(client)[0]["searchable"] and search(client)
    # Only the question: known documents are not embedded again.
    assert same.embedded == 1
    again.state.store.engine.dispose()

    other = build(settings, qdrant, WordEmbedder("words-2"))
    client = TestClient(other, headers=HEADERS)
    client.post("/api/auth/login", json=OWNER)
    assert not listed(client)[0]["searchable"]
    assert search(client)
    other.state.store.engine.dispose()


def test_the_background_thread_does_the_work(api):
    upload(api)
    deadline = time.monotonic() + 20
    while not listed(api)[0]["searchable"]:
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_simultaneous_uploads_keep_one_document(api):
    store = api.app.state.knowledge.documents
    tenant, errors = api.get("/api/auth/me").json()["tenant"], []

    def add(number):
        try:
            store.add(tenant, "plan.md", f"Plan {number}".encode(), "owner")
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=add, args=(n,)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    (row,) = listed(api)
    assert errors == [] and (row["version"], row["parts"]) == (6, 1)


def test_the_number_of_documents_is_limited(api):
    store = DocumentStore(api.app.state.store.engine, limit=1)
    store.add("t", "one.md", b"One", "owner")
    with pytest.raises(TooManyDocuments):
        store.add("t", "two.md", b"Two", "owner")
    store.add("t", "one.md", b"One again", "owner")


def test_documents_work_without_search(settings, tmp_path):
    values = settings.model_dump() | {"embedder": tmp_path, "qdrant_path": tmp_path / "q"}
    for app in (create_app(settings), create_app(main.Settings(**values))):
        with TestClient(app, headers=HEADERS) as client:
            client.post("/api/auth/signup", json=OWNER | {"username": "u" + uuid4().hex[:8]})
            assert upload(client).status_code == 201
            overview = client.get("/api/documents").json()
            assert overview["search"] is False and not overview["documents"][0]["searchable"]
            answer = client.post("/api/documents/search", json={"question": "gateway"})
            assert answer.status_code == 503
        app.state.store.engine.dispose()
