import time
from dataclasses import dataclass

import httpx
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.trace import TracerProvider

from services.faults import FaultChange
from services.monitor import SERVICES


class DemoUnavailable(Exception):
    """A demo service did not answer correctly, so there is no measurement."""


@dataclass(frozen=True)
class Measurement:
    latency: int
    failed: bool = False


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
    ):
        self.urls = urls
        self.http = httpx.Client(timeout=timeout, trust_env=False)
        if tracing:
            # Sends traceparent, so the demo service joins the caller's trace.
            HTTPXClientInstrumentor.instrument_client(self.http, tracer_provider=tracing)

    def set_fault(self, service: str, tenant: str, fault: str | None) -> None:
        response = self._send("PUT", service, "/fault", tenant, json={"fault": fault or False})
        if not response.is_success:
            raise DemoUnavailable(service)

    def fault(self, service: str, tenant: str) -> str | None:
        """The fault that is set now."""
        response = self._send("GET", service, "/fault", tenant)
        try:
            return FaultChange.model_validate({"fault": response.json()["fault"] or False}).kind
        except (KeyError, TypeError, ValueError) as exc:
            raise DemoUnavailable(service) from exc

    def probe(self, service: str, tenant: str) -> Measurement:
        """Time one unit of work. Work that the service reports as failed is a measurement too."""
        started = time.perf_counter()
        response = self._send("GET", service, "/work", tenant)
        latency = round((time.perf_counter() - started) * 1000)
        if response.is_success:
            return Measurement(latency)
        try:
            answered = response.json() == {"service": service, "status": "failed"}
        except ValueError:
            answered = False
        if not answered:
            raise DemoUnavailable(service)
        return Measurement(latency, failed=True)

    def _send(self, method: str, service: str, path: str, tenant: str, **kwargs) -> httpx.Response:
        try:
            return self.http.request(
                method, self.urls[service] + path, headers={"X-Workspace": tenant}, **kwargs
            )
        except httpx.HTTPError as exc:
            raise DemoUnavailable(service) from exc

    def close(self) -> None:
        self.http.close()
