import socket
import time
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

from services.monitor import Monitor


def test_silent_postgres_fails_quickly():
    # Accepts the connection but never answers, like a stopped database behind a proxy.
    with socket.create_server(("127.0.0.1", 0)) as silent:
        url = f"postgresql+psycopg://user@127.0.0.1:{silent.getsockname()[1]}/db"
        started = time.monotonic()
        with pytest.raises(OperationalError):
            Monitor(Path("unused.db"), 500, url)
        assert time.monotonic() - started < 30
