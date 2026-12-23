import time
from contextlib import AbstractContextManager

import httpx
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.trace import TracerProvider

from services.locks import Locks, ProcessLocks
from services.monitor import SERVICES


class DemoUnavailable(Exception):
    """A demo service did not answer correctly, so there is no measurement."""


def parse_urls(value: str) -> dict[str, str]:
    """Parse 'Payments=http://host:port,...'. Every known service must be listed once."""
    pairs = [item.strip().partition("=") for item in value.split(",") if item.strip()]
    urls = {name.strip(): url.strip().rstrip("/") for name, _, url in pairs}
    if (
        len(pairs) != len(urls)
        or set(urls) != set(SERVICES)
        or not all(u.startswith(("http://", "https://")) for u in urls.values())
    ):
        raise ValueError("Demo URLs must map each of: " + ", ".join(SERVICES))
    return urls


class DemoClient:
    def __init__(
        self,
        urls: dict[str, str],
        timeout: float = 5,
        tracing: TracerProvider | None = None,
        locks: Locks | None = None,
    ):
        self.urls = urls
        self.http = httpx.Client(timeout=timeout, trust_env=False)
        if tracing:
            # Sends traceparent, so the demo service joins the caller's trace.
            HTTPXClientInstrumentor.instrument_client(self.http, tracer_provider=tracing)
        self.locks = locks or ProcessLocks()

    def lock(self, service: str, tenant: str) -> AbstractContextManager:
        """Serialise fault, probe and record, so a slow probe cannot reopen a restored service."""
        return self.locks.hold(f"{tenant}:{service}")

    def set_fault(self, service: str, tenant: str, fault: bool) -> None:
        self._send("PUT", service, "/fault", tenant, json={"fault": fault})

    def probe(self, service: str, tenant: str) -> int:
        """Return the observed round-trip time of one unit of work in milliseconds."""
        started = time.perf_counter()
        self._send("GET", service, "/work", tenant)
        return round((time.perf_counter() - started) * 1000)

    def _send(self, method: str, service: str, path: str, tenant: str, **kwargs) -> None:
        try:
            self.http.request(
                method, self.urls[service] + path, headers={"X-Workspace": tenant}, **kwargs
            ).raise_for_status()
        except httpx.HTTPError as exc:
            raise DemoUnavailable(service) from exc

    def close(self) -> None:
        self.http.close()
