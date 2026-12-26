"""The simulated services: which fault is set, how to change it, and what that does."""

from contextlib import AbstractContextManager

from services.demo_client import DemoClient, Measurement
from services.faults import FAILING_FAULTS, SLOW_FAULTS
from services.locks import ProcessLocks, RedisLocks
from services.monitor import SERVICES, Monitor


class Sandbox:
    def __init__(self, store: Monitor, locks: ProcessLocks | RedisLocks, demo: DemoClient | None):
        self.store = store
        self.locks = locks
        self.demo = demo

    def hold(self, tenant: str, service: str) -> AbstractContextManager:
        """Setting, probe and record belong together: a slow probe must not reopen a service
        that someone has restored in the meantime. Callers hold this around the calls below."""
        return self.locks.hold(f"{tenant}:{service}")

    def setting(self, tenant: str, service: str) -> str | None:
        """The fault that is set now. It is the answer to the simulation, so it must not be
        stored, logged or shown."""
        if self.demo:
            return self.demo.fault(service, tenant)
        return self.store.active_cause(tenant, service)

    def set(self, tenant: str, service: str, fault: str | None) -> None:
        if self.demo:
            self.demo.set_fault(service, tenant, fault)

    def check(self, tenant: str, service: str) -> Measurement:
        """Measure a service as it is now."""
        with self.hold(tenant, service):
            return self.measure(tenant, service, self.setting(tenant, service))

    def measure(self, tenant: str, service: str, fault: str | None) -> Measurement:
        """Do one unit of work and record the result. Without demo services it is made up."""
        if self.demo:
            measured = self.demo.probe(service, tenant)
        else:
            measured = Measurement(
                SLOW_FAULTS.get(fault, SERVICES[service]), failed=fault in FAILING_FAULTS
            )
        self.store.sample(service, measured.latency, tenant, measured.failed, fault)
        return measured
