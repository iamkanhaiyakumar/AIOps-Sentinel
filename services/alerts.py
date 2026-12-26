"""Live alerts from the logs of a workspace.

Every new log is judged while it is stored, in the same transaction. A service has at most one
open alert per symptom, however many logs show it, and a healthy log closes it again.
"""

import json
import time

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from services.inference import Analyst, Verdict
from services.schema import schema_change

RETAINED = 500
# Older logs are history, for example when Kafka is replayed. Newer ones have a wrong clock.
LIVE_MS = 15 * 60 * 1000
AHEAD_MS = 60 * 1000


class AlertStore:
    def __init__(self, engine: Engine, analyst: Analyst, retained: int = RETAINED):
        self.engine = engine
        self.analyst = analyst
        self.retained = retained
        key = "SERIAL" if engine.dialect.name == "postgresql" else "INTEGER"
        with schema_change(engine) as db:
            db.execute(
                text(f"""CREATE TABLE IF NOT EXISTS alerts(
                    id {key} PRIMARY KEY, tenant TEXT NOT NULL, service TEXT NOT NULL,
                    symptom TEXT NOT NULL, cause TEXT, reason TEXT NOT NULL, method TEXT NOT NULL,
                    observed_cause TEXT, observed_confidence REAL, observed_method TEXT,
                    count BIGINT NOT NULL, first_at BIGINT NOT NULL, last_at BIGINT NOT NULL,
                    raised BIGINT NOT NULL, acknowledged BIGINT, acknowledged_by TEXT,
                    resolved BIGINT, resolved_by TEXT)""")
            )
            db.execute(
                text("""CREATE UNIQUE INDEX IF NOT EXISTS open_alert
                    ON alerts(tenant,service,symptom) WHERE resolved IS NULL""")
            )

    def observe(self, db: Connection, tenant: str, entries: list[dict]) -> None:
        """Judge logs that were just stored. LogStore.add calls this with its transaction."""
        now = round(time.time() * 1000)
        live = [e for e in entries if now - LIVE_MS <= e["at"] <= now + AHEAD_MS]
        opened = False
        for entry in sorted(live, key=lambda e: e["at"]):
            verdict = self.analyst.judge(entry["level"], entry["message"], entry["attributes"])
            if verdict.symptom:
                opened |= self._raise(db, tenant, entry, verdict, now)
            elif self.analyst.healthy(entry["level"], entry["attributes"]):
                # At once, so that a later problem in the same batch opens a new alert.
                self._close(db, tenant, entry["service"], entry["at"])
        for service in sorted({entry["service"] for entry in live}):
            self._recover(db, tenant, service, now)
        if opened:
            db.execute(
                text("""DELETE FROM alerts WHERE tenant=:t AND resolved IS NOT NULL AND id<=(
                    SELECT id FROM alerts WHERE tenant=:t
                    ORDER BY id DESC LIMIT 1 OFFSET :keep)"""),
                dict(t=tenant, keep=self.retained),
            )

    def _raise(self, db: Connection, tenant: str, entry: dict, verdict: Verdict, now: int) -> bool:
        """Count the log on its alert, or open a new one. Returns whether one was opened."""
        model = self.analyst.model
        values = dict(
            t=tenant,
            service=entry["service"],
            symptom=verdict.symptom,
            cause=verdict.cause,
            reason=verdict.reason,
            method=self.analyst.methods()[0]["version"],
            observed=verdict.observed_cause,
            confidence=verdict.observed_confidence,
            model=model.version if model and verdict.observed_cause else None,
            at=entry["at"],
            now=now,
        )
        # Also finds a closed alert whose time includes this log, which then arrived late.
        found = db.scalar(
            text("""SELECT id FROM alerts WHERE tenant=:t AND service=:service
                AND symptom=:symptom AND (resolved IS NULL OR resolved>=:at)
                ORDER BY (resolved IS NULL) DESC, id DESC LIMIT 1"""),
            values,
        )
        if found:
            db.execute(
                text("""UPDATE alerts SET count=count+1,
                    cause=CASE WHEN :at>=last_at THEN COALESCE(:cause,cause) ELSE cause END,
                    first_at=CASE WHEN :at<first_at THEN :at ELSE first_at END,
                    last_at=CASE WHEN :at>last_at THEN :at ELSE last_at END
                    WHERE tenant=:t AND id=:id"""),
                values | {"id": found},
            )
            return False
        db.execute(
            text("""INSERT INTO alerts(tenant,service,symptom,cause,reason,method,
                observed_cause,observed_confidence,observed_method,count,first_at,last_at,raised)
                VALUES(:t,:service,:symptom,:cause,:reason,:method,
                :observed,:confidence,:model,1,:at,:at,:now)"""),
            values,
        )
        return True

    def _recover(self, db: Connection, tenant: str, service: str, now: int) -> None:
        """Close alerts whose recovery was stored before the problem arrived."""
        last = db.scalar(
            text("""SELECT MIN(last_at) FROM alerts
                WHERE tenant=:t AND service=:s AND resolved IS NULL"""),
            dict(t=tenant, s=service),
        )
        if last is None:
            return
        rows = db.execute(
            text("""SELECT level,attributes,at FROM logs WHERE tenant=:t AND service=:s
                AND at>:last AND at<=:limit ORDER BY at DESC, seq DESC LIMIT 100"""),
            dict(t=tenant, s=service, last=last, limit=now + AHEAD_MS),
        )
        for level, attributes, at in rows:
            if self.analyst.healthy(level, json.loads(attributes)):
                self._close(db, tenant, service, at)
                return

    def _close(self, db: Connection, tenant: str, service: str, at: int) -> None:
        db.execute(
            text("""UPDATE alerts SET resolved=:at WHERE tenant=:t AND service=:s
                AND resolved IS NULL AND last_at<:at"""),
            dict(t=tenant, s=service, at=at),
        )

    def get(self, tenant: str, number: int) -> dict | None:
        with self.engine.connect() as db:
            row = (
                db.execute(
                    text("""SELECT id,service,symptom,cause,observed_cause,first_at,last_at,resolved
                        FROM alerts
                        WHERE tenant=:t AND id=:id"""),
                    dict(t=tenant, id=number),
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def recent(self, tenant: str, limit: int, only_open: bool = False) -> list[dict]:
        """Open alerts first, then the newest."""
        condition = "AND resolved IS NULL" if only_open else ""
        with self.engine.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    text(f"""SELECT id,service,symptom,cause,reason,method,observed_cause,
                        observed_confidence,observed_method,count,first_at,last_at,raised,
                        acknowledged,acknowledged_by,resolved,resolved_by FROM alerts
                        WHERE tenant=:t {condition}
                        ORDER BY (resolved IS NULL) DESC, id DESC LIMIT :limit"""),  # noqa: S608
                    dict(t=tenant, limit=limit),
                ).mappings()
            ]

    def acknowledge(self, tenant: str, number: int, user: str) -> bool:
        """Note who looks after an alert. The first one stays."""
        return self._mark(
            """UPDATE alerts SET acknowledged=COALESCE(acknowledged,:now),
            acknowledged_by=COALESCE(acknowledged_by,:user)
            WHERE tenant=:t AND id=:id AND resolved IS NULL""",
            tenant,
            number,
            user,
        )

    def resolve(self, tenant: str, number: int, user: str) -> bool:
        """Close an alert by hand. The next log with a problem opens a new one."""
        return self._mark(
            """UPDATE alerts SET resolved=:now, resolved_by=:user
            WHERE tenant=:t AND id=:id AND resolved IS NULL""",
            tenant,
            number,
            user,
        )

    def _mark(self, sql: str, tenant: str, number: int, user: str) -> bool:
        values = dict(now=round(time.time() * 1000), user=user, t=tenant, id=number)
        with self.engine.begin() as db:
            return db.execute(text(sql), values).rowcount == 1
