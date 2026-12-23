import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from apps.api.main import Settings, create_app

PG = os.getenv("SENTINEL_TEST_URL")
HEADERS = {"X-Sentinel": "1"}
OWNER = {"username": "owner", "password": "testing-only-password"}


@pytest.fixture(params=["sqlite"] + (["postgres"] if PG else []))
def settings(request, tmp_path):
    if request.param == "sqlite":
        yield Settings(database=tmp_path / "test.db")
        return
    schema = "test_" + uuid4().hex
    engine = create_engine(PG)
    with engine.begin() as db:
        db.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        url = make_url(PG).update_query_dict({"options": "-csearch_path=" + schema})
        yield Settings(database_url=url.render_as_string(hide_password=False))
    finally:
        with engine.begin() as db:
            db.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        engine.dispose()


@pytest.fixture
def client(settings):
    app = create_app(settings)
    with TestClient(app, headers=HEADERS) as c:
        assert c.post("/api/auth/signup", json=OWNER).status_code == 201
        yield c
    app.state.store.engine.dispose()
