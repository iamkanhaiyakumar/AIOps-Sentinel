"""Runs the agents for an alert and keeps the latest report of each alert."""

import json
import time

from sqlalchemy import text
from sqlalchemy.engine import Engine

from services.alerts import AlertStore
from services.schema import schema_change
from services.supervisor import Supervisor


class Investigations:
    def __init__(self, engine: Engine, alerts: AlertStore, supervisor: Supervisor):
        self.engine = engine
        self.alerts = alerts
        self.supervisor = supervisor
        with schema_change(engine) as db:
            db.execute(
                text("""CREATE TABLE IF NOT EXISTS investigations(
                    tenant TEXT NOT NULL, alert INTEGER NOT NULL, at BIGINT NOT NULL,
                    requested_by TEXT NOT NULL, report TEXT NOT NULL,
                    PRIMARY KEY(tenant,alert))""")
            )

    def run(self, tenant: str, number: int, user: str) -> dict | None:
        """Look into an alert now. The report replaces an earlier one."""
        alert = self.alerts.get(tenant, number)
        if not alert:
            return None
        started = time.perf_counter()
        found = self.supervisor.run(tenant, alert, user)
        report = {
            "cause": alert["cause"],
            "logs_until": alert["last_at"],
            "findings": found["findings"],
            "root": found["root"],
            **found["advice"],
            "steps": found["steps"],
            "duration_ms": round((time.perf_counter() - started) * 1000),
        }
        values = dict(
            t=tenant,
            alert=number,
            at=round(time.time() * 1000),
            user=user,
            report=json.dumps(report),
        )
        with self.engine.begin() as db:
            db.execute(
                text("""INSERT INTO investigations(tenant,alert,at,requested_by,report)
                    VALUES(:t,:alert,:at,:user,:report)
                    ON CONFLICT(tenant,alert) DO UPDATE SET at=excluded.at,
                    requested_by=excluded.requested_by, report=excluded.report"""),
                values,
            )
            # Old alerts are deleted, and their reports with them.
            db.execute(
                text("""DELETE FROM investigations WHERE tenant=:t
                    AND alert NOT IN (SELECT id FROM alerts WHERE tenant=:t)"""),
                values,
            )
        return {"alert": number, "at": values["at"], "requested_by": user} | report

    def get(self, tenant: str, number: int) -> dict | None:
        with self.engine.connect() as db:
            row = (
                db.execute(
                    text("""SELECT i.alert,i.at,i.requested_by,i.report FROM investigations i
                        JOIN alerts a ON a.id=i.alert AND a.tenant=i.tenant
                        WHERE i.tenant=:t AND i.alert=:id"""),
                    dict(t=tenant, id=number),
                )
                .mappings()
                .first()
            )
        if not row:
            return None
        found = dict(row)
        report = json.loads(found.pop("report"))
        return found | report
