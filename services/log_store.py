import json

from sqlalchemy import text
from sqlalchemy.engine import Engine

from services.schema import schema_change

RETAINED = 5000
PAGE = 100


class LogStore:
    """Recent logs per workspace. Bounded, so telemetry cannot fill the main database."""

    def __init__(self, engine: Engine, retained: int = RETAINED):
        self.engine = engine
        self.retained = retained
        key = "SERIAL" if engine.dialect.name == "postgresql" else "INTEGER"
        with schema_change(engine) as db:
            db.execute(
                text(f"""CREATE TABLE IF NOT EXISTS logs(
                    seq {key} PRIMARY KEY, id TEXT NOT NULL, tenant TEXT NOT NULL,
                    service TEXT NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL,
                    trace TEXT, attributes TEXT NOT NULL, at BIGINT NOT NULL,
                    UNIQUE(tenant,id))""")
            )
            db.execute(text("CREATE INDEX IF NOT EXISTS logs_by_tenant ON logs(tenant,seq)"))

    def add(self, entries: list[dict]) -> int:
        """Store new entries and return how many. Repeats and unknown workspaces are skipped."""
        added = 0
        with self.engine.begin() as db:
            for tenant in sorted({entry["tenant"] for entry in entries}):
                found = db.scalar(
                    text("SELECT 1 FROM accounts WHERE tenant=:t LIMIT 1"), dict(t=tenant)
                )
                if not found:
                    continue
                for entry in entries:
                    if entry["tenant"] != tenant:
                        continue
                    added += db.execute(
                        text("""INSERT INTO logs
                            (id,tenant,service,level,message,trace,attributes,at)
                            VALUES(:id,:tenant,:service,:level,:message,:trace,:attributes,:at)
                            ON CONFLICT DO NOTHING"""),
                        {**entry, "attributes": json.dumps(entry["attributes"])},
                    ).rowcount
                db.execute(
                    text("""DELETE FROM logs WHERE tenant=:t AND seq<=(
                        SELECT seq FROM logs WHERE tenant=:t
                        ORDER BY seq DESC LIMIT 1 OFFSET :keep)"""),
                    dict(t=tenant, keep=self.retained),
                )
        return added

    def search(
        self,
        tenant: str,
        service: str | None = None,
        level: str | None = None,
        contains: str | None = None,
        trace: str | None = None,
        before: int | None = None,
        limit: int = PAGE,
    ) -> dict:
        """Return one page, newest first, and the cursor for the next page."""
        pattern = None
        if contains:
            escaped = contains.lower()
            for special in ("\\", "%", "_"):
                escaped = escaped.replace(special, "\\" + special)
            pattern = f"%{escaped}%"
        filters = {
            "service=:service": service,
            "level=:level": level,
            "trace=:trace": trace,
            "seq<:before": before,
            "LOWER(message) LIKE :contains ESCAPE '\\'": pattern,
        }
        names = ("service", "level", "trace", "before", "contains")
        # Only the fixed fragments above are joined; every value is a bound parameter.
        where = " AND ".join(["tenant=:tenant", *(k for k, v in filters.items() if v is not None)])
        values = dict(zip(names, filters.values(), strict=True))
        with self.engine.connect() as db:
            rows = [
                dict(row)
                for row in db.execute(
                    text(f"""SELECT seq,service,level,message,trace,attributes,at FROM logs
                        WHERE {where} ORDER BY seq DESC LIMIT :limit"""),  # noqa: S608
                    {k: v for k, v in values.items() if v is not None}
                    | {"tenant": tenant, "limit": limit + 1},
                ).mappings()
            ]
        more = len(rows) > limit
        rows = rows[:limit]
        for row in rows:
            row["attributes"] = json.loads(row["attributes"])
        return {"logs": rows, "next": rows[-1]["seq"] if more else None}
