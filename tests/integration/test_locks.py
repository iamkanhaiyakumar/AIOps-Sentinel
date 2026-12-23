import os
import socket
import threading
import time
from uuid import uuid4

import pytest
from conftest import HEADERS, OWNER
from fastapi.testclient import TestClient
from redis.exceptions import LockError, LockNotOwnedError

from apps.api.main import create_app
from services.locks import RedisLocks

REDIS = os.getenv("SENTINEL_TEST_REDIS_URL")
needs_redis = pytest.mark.skipif(not REDIS, reason="SENTINEL_TEST_REDIS_URL is not set")
URLS = {name: "http://127.0.0.1:1" for name in ("Payments", "Authentication", "Users")}


@pytest.fixture
def closed_url():
    # Bound but not listening, so connections are refused and nothing else can take the port.
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        yield f"redis://:private-value@127.0.0.1:{taken.getsockname()[1]}/0"


def test_redis_outage_is_reported_and_records_nothing(settings, closed_url, caplog):
    app = create_app(
        type(settings).model_validate(
            {**settings.model_dump(), "demo_urls": URLS, "redis_url": closed_url}
        )
    )
    with TestClient(app, headers=HEADERS) as c:
        assert c.get("/health/live").status_code == 200
        ready = c.get("/health/ready")
        assert ready.status_code == 503
        assert ready.json() == {"detail": "Coordination unavailable"}
        # Accounts and reads do not depend on Redis.
        assert c.post("/api/auth/signup", json=OWNER).status_code == 201
        before = c.get("/api/overview").json()
        assert c.put("/api/simulation/Users", json={"fault": True}).status_code == 503
        assert c.get("/api/overview").json() == before
    assert "private-value" not in caplog.text
    app.state.store.engine.dispose()


@needs_redis
def test_ready_with_redis(settings):
    app = create_app(type(settings).model_validate({**settings.model_dump(), "redis_url": REDIS}))
    with TestClient(app) as c:
        assert c.get("/health/ready").status_code == 200
    app.state.locks.close()
    app.state.store.engine.dispose()


@needs_redis
def test_lock_excludes_other_workers():
    name = uuid4().hex
    first, second = RedisLocks(REDIS), RedisLocks(REDIS, wait=0.3)
    with first.hold(name):
        with pytest.raises(LockError), second.hold(name):
            pytest.fail("both workers held the lock")
        with second.hold(name + ":other"):
            pass
    with second.hold(name):
        pass


@needs_redis
def test_waiting_worker_continues_after_release():
    name = uuid4().hex
    first, second = RedisLocks(REDIS), RedisLocks(REDIS, wait=5)
    order = []

    def wait():
        with second.hold(name):
            order.append("second")

    with first.hold(name):
        thread = threading.Thread(target=wait)
        thread.start()
        time.sleep(0.3)
        order.append("first")
    thread.join(5)
    assert order == ["first", "second"]


@needs_redis
def test_lock_of_a_dead_worker_expires():
    name = uuid4().hex
    dead, alive = RedisLocks(REDIS, ttl=0.5), RedisLocks(REDIS, wait=3)
    abandoned = dead.hold(name)
    abandoned.__enter__()
    with alive.hold(name):
        # The late worker cannot release a lock that someone else now holds.
        with pytest.raises(LockNotOwnedError):
            abandoned.release()
