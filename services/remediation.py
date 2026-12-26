"""Changes to the sandbox that the agents may propose and a person has to approve.

The only actions are those in ACTIONS. A proposal says what would happen (dry run) and changes
nothing. After the approval the action runs once, the service is checked, and if it does not work
normally again, the previous setting comes back. Every decision stays on record.
"""

import json
import time
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Engine

from services.alerts import AlertStore
from services.demo_client import DemoUnavailable
from services.sandbox import Sandbox
from services.schema import schema_change

# A later approval would rest on an old picture of the service.
VALID_MS = 15 * 60 * 1000
# An action takes seconds. If one is still marked as running after this, its process has died.
STUCK_MS = 2 * 60 * 1000
CHECKS = 2
RETAINED = 500
PAGE = 20


@dataclass(frozen=True)
class Action:
    title: str
    plan: tuple[str, ...]


ACTIONS = {
    "restore_service": Action(
        "Restore service",
        (
            "End the simulated fault of {service} in this workspace.",
            "Check the service {checks} times.",
            "If it does not work normally, put the previous setting back.",
        ),
    )
}

COLUMNS = """id,alert,service,action,cause,confidence,status,plan,requested_by,created,
    decided_by,decided,finished,result"""


class NotOpen(Exception):
    """The proposal was decided already, has expired or was replaced."""


class Remediations:
    def __init__(self, engine: Engine, alerts: AlertStore, sandbox: Sandbox):
        self.engine = engine
        self.alerts = alerts
        self.sandbox = sandbox
        key = "SERIAL" if engine.dialect.name == "postgresql" else "INTEGER"
        with schema_change(engine) as db:
            db.execute(
                text(f"""CREATE TABLE IF NOT EXISTS remediations(
                    id {key} PRIMARY KEY, tenant TEXT NOT NULL, alert INTEGER NOT NULL,
                    service TEXT NOT NULL, action TEXT NOT NULL, cause TEXT, confidence TEXT,
                    status TEXT NOT NULL CHECK(status IN ('proposed','rejected','replaced',
                    'expired','running','succeeded','not_needed','rolled_back','failed')),
                    plan TEXT NOT NULL, requested_by TEXT NOT NULL, created BIGINT NOT NULL,
                    decided_by TEXT, decided BIGINT, finished BIGINT, result TEXT)""")
            )
            # Two proposals for one service could undo each other.
            db.execute(
                text("""CREATE UNIQUE INDEX IF NOT EXISTS open_remediation
                    ON remediations(tenant,service) WHERE status IN ('proposed','running')""")
            )

    def propose(
        self, tenant: str, alert: dict, cause: str | None, confidence: str, user: str
    ) -> dict | None:
        """Write down what could be done about an alert. None if no action would help.

        The proposal takes the place of an older one for the same service.
        """
        service = alert["service"]
        self._tidy(tenant)
        if alert["resolved"] or not self.sandbox.setting(tenant, service):
            return None
        plan = [
            step.format(service=service, checks=CHECKS) for step in ACTIONS["restore_service"].plan
        ]
        values = dict(
            t=tenant,
            alert=alert["id"],
            service=service,
            action="restore_service",
            cause=cause,
            confidence=confidence,
            plan=json.dumps(plan),
            user=user,
            now=now(),
        )
        with self.engine.begin() as db:
            db.execute(
                text("""UPDATE remediations SET status='replaced', finished=:now
                    WHERE tenant=:t AND service=:service AND status='proposed'"""),
                values,
            )
            number = db.scalar(
                text("""INSERT INTO remediations(tenant,alert,service,action,cause,confidence,
                    status,plan,requested_by,created) VALUES(:t,:alert,:service,:action,:cause,
                    :confidence,'proposed',:plan,:user,:now)
                    ON CONFLICT DO NOTHING RETURNING id"""),
                values,
            )
            db.execute(
                text("""DELETE FROM remediations WHERE tenant=:t
                    AND status NOT IN ('proposed','running') AND id<=(
                    SELECT id FROM remediations WHERE tenant=:t
                    ORDER BY id DESC LIMIT 1 OFFSET :keep)"""),
                values | {"keep": RETAINED},
            )
        # Nothing was added if an approved action is running for this service right now.
        return self.get(tenant, number) if number else None

    def reject(self, tenant: str, number: int, user: str) -> dict | None:
        self._decide(tenant, number, user, "rejected")
        return self.get(tenant, number)

    def approve(self, tenant: str, number: int, user: str) -> dict | None:
        """Run the action, check the service, and undo the action if that did not help."""
        self._decide(tenant, number, user, "running")
        proposal = self.get(tenant, number)
        if not proposal:
            return None
        try:
            status, result = self._run(tenant, proposal)
        except Exception:
            self._finish(
                tenant, number, "failed", "Stopped by an internal error. Check the service."
            )
            raise
        self._finish(tenant, number, status, result)
        return self.get(tenant, number)

    def _run(self, tenant: str, proposal: dict) -> tuple[str, str]:
        service = proposal["service"]
        with self.sandbox.hold(tenant, service):
            alert = self.alerts.get(tenant, proposal["alert"])
            try:
                before = self.sandbox.setting(tenant, service)
            except DemoUnavailable:
                return "failed", "The service did not answer. Nothing was changed."
            if not alert or alert["resolved"] or not before:
                return "not_needed", "The alert or the fault is over already. Nothing was changed."
            try:
                self.sandbox.set(tenant, service, None)
                healthy, seen = self._check(tenant, service)
            except DemoUnavailable:
                healthy, seen = False, "The service did not answer."
            if healthy:
                return "succeeded", f"The service works normally again. {seen}"
            try:
                self.sandbox.set(tenant, service, before)
                self.sandbox.measure(tenant, service, before)
            except DemoUnavailable:
                return "failed", f"{seen} The previous setting could not be put back either."
            return "rolled_back", f"{seen} The previous setting was put back."

    def _check(self, tenant: str, service: str) -> tuple[bool, str]:
        """Several checks, because a single good answer can be luck."""
        times = []
        for _ in range(CHECKS):
            measured = self.sandbox.measure(tenant, service, None)
            if measured.failed:
                return False, "The service still fails."
            if measured.latency >= self.sandbox.store.threshold:
                return False, f"The service is still slow ({measured.latency} ms)."
            times.append(f"{measured.latency} ms")
        return True, f"It took {' and '.join(times)}."

    def _decide(self, tenant: str, number: int, user: str, status: str) -> None:
        """Only one decision can win, also with several processes."""
        self._tidy(tenant)
        with self.engine.begin() as db:
            changed = db.execute(
                text("""UPDATE remediations SET status=:status, decided_by=:user, decided=:now
                    WHERE tenant=:t AND id=:id AND status='proposed'"""),
                dict(status=status, user=user, now=now(), t=tenant, id=number),
            ).rowcount
        if not changed and self.get(tenant, number):
            raise NotOpen

    def _finish(self, tenant: str, number: int, status: str, result: str) -> None:
        with self.engine.begin() as db:
            db.execute(
                text("""UPDATE remediations SET status=:status, result=:result, finished=:now
                    WHERE tenant=:t AND id=:id AND status='running'"""),
                dict(status=status, result=result, now=now(), t=tenant, id=number),
            )

    def _tidy(self, tenant: str) -> None:
        """Close proposals that nobody decided, and actions whose process has died."""
        with self.engine.begin() as db:
            db.execute(
                text("""UPDATE remediations SET status='expired', finished=:now
                    WHERE tenant=:t AND status='proposed' AND created<:limit"""),
                dict(t=tenant, now=now(), limit=now() - VALID_MS),
            )
            db.execute(
                text("""UPDATE remediations SET status='failed', finished=:now, result=:result
                    WHERE tenant=:t AND status='running' AND decided<:limit"""),
                dict(
                    t=tenant,
                    now=now(),
                    limit=now() - STUCK_MS,
                    result="Interrupted. It is not known what was changed. Check the service.",
                ),
            )

    def get(self, tenant: str, number: int) -> dict | None:
        return next(iter(self._select("id=:id", tenant, id=number)), None)

    def of_alert(self, tenant: str, alert: int) -> dict | None:
        """The latest proposal for an alert."""
        self._tidy(tenant)
        return next(iter(self._select("alert=:alert", tenant, alert=alert)), None)

    def recent(self, tenant: str, limit: int = PAGE) -> list[dict]:
        self._tidy(tenant)
        return self._select("1=1", tenant, limit)

    def _select(self, condition: str, tenant: str, limit: int = 1, **values) -> list[dict]:
        with self.engine.connect() as db:
            rows = db.execute(
                text(f"""SELECT {COLUMNS} FROM remediations
                    WHERE tenant=:t AND {condition} ORDER BY id DESC LIMIT :limit"""),  # noqa: S608
                values | dict(t=tenant, limit=limit),
            ).mappings()
            return [
                dict(row)
                | {"plan": json.loads(row["plan"]), "title": ACTIONS[row["action"]].title}
                | {"valid_until": row["created"] + VALID_MS}
                for row in rows
            ]


def now() -> int:
    return round(time.time() * 1000)
