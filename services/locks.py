import threading
from contextlib import AbstractContextManager
from typing import Protocol

from redis import Redis


class Locks(Protocol):
    def hold(self, name: str) -> AbstractContextManager: ...

    def check(self) -> None: ...

    def close(self) -> None: ...


class ProcessLocks:
    """Locks inside one process. Enough for a single API worker."""

    def __init__(self) -> None:
        self._locks: dict[str, threading.Lock] = {}

    def hold(self, name: str) -> AbstractContextManager:
        return self._locks.setdefault(name, threading.Lock())

    def check(self) -> None:
        pass

    def close(self) -> None:
        pass


class RedisLocks:
    """Locks shared by every API worker that uses the same Redis.

    A lock expires after `ttl` seconds, so a worker that dies cannot block a service for good.
    Failures raise RedisError; callers must not continue without the lock.
    """

    def __init__(self, url: str, ttl: float = 30, wait: float = 15):
        self.redis = Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
        self.ttl = ttl
        self.wait = wait

    def hold(self, name: str) -> AbstractContextManager:
        return self.redis.lock(
            "sentinel:lock:" + name, timeout=self.ttl, blocking_timeout=self.wait
        )

    def check(self) -> None:
        self.redis.ping()

    def close(self) -> None:
        self.redis.close()
