from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

SCHEMA_LOCK = 7_215_001  # Any fixed number, as long as every worker uses the same one.


@contextmanager
def schema_change(engine: Engine) -> Iterator[Connection]:
    """One transaction for creating tables, one worker at a time.

    PostgreSQL can fail CREATE TABLE IF NOT EXISTS when two workers run it at once.
    """
    with engine.begin() as db:
        if engine.dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), dict(key=SCHEMA_LOCK))
        yield db
