import json
from collections.abc import Callable

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from services.log_parser import Pattern, PatternSet
from services.schema import schema_change

RETAINED = 5000
PAGE = 100
PATTERNS = 500
PATTERN_LOCK = 7_215_002


class LogStore:
    """Recent logs per workspace. Bounded, so telemetry cannot fill the main database."""

    def __init__(
        self,
        engine: Engine,
        retained: int = RETAINED,
        patterns: int = PATTERNS,
        observe: Callable[[Connection, str, list[dict]], None] | None = None,
    ):
        """`observe` sees every new log of a workspace, inside the storing transaction."""
        self.engine = engine
        self.observe = observe
        self.retained = retained
        self.patterns = patterns
        key = "SERIAL" if engine.dialect.name == "postgresql" else "INTEGER"
        with schema_change(engine) as db:
            db.execute(
                text(f"""CREATE TABLE IF NOT EXISTS logs(
                    seq {key} PRIMARY KEY, id TEXT NOT NULL, tenant TEXT NOT NULL,
                    service TEXT NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL,
                    trace TEXT, attributes TEXT NOT NULL, at BIGINT NOT NULL,
                    UNIQUE(tenant,id))""")
            )
            # Databases created before log parsing. Their existing logs keep no pattern.
            if "pattern" not in {column["name"] for column in inspect(db).get_columns("logs")}:
                db.execute(text("ALTER TABLE logs ADD COLUMN pattern BIGINT"))
            db.execute(text("CREATE INDEX IF NOT EXISTS logs_by_tenant ON logs(tenant,seq)"))
            db.execute(
                text(f"""CREATE TABLE IF NOT EXISTS log_patterns(
                    id {key} PRIMARY KEY, tenant TEXT NOT NULL, service TEXT NOT NULL,
                    level TEXT NOT NULL, template TEXT NOT NULL, count BIGINT NOT NULL,
                    first_at BIGINT NOT NULL, last_at BIGINT NOT NULL)""")
            )
            db.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS patterns_by_tenant ON log_patterns(tenant,last_at)"
                )
            )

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
                if self.engine.dialect.name == "postgresql":
                    # Two processes must not add the same new pattern. SQLite allows one writer.
                    db.execute(
                        text("SELECT pg_advisory_xact_lock(:key, hashtext(:t))"),
                        dict(key=PATTERN_LOCK, t=tenant),
                    )
                fresh = []
                for entry in entries:
                    if entry["tenant"] != tenant:
                        continue
                    new = db.execute(
                        text("""INSERT INTO logs
                            (id,tenant,service,level,message,trace,attributes,at)
                            VALUES(:id,:tenant,:service,:level,:message,:trace,:attributes,:at)
                            ON CONFLICT DO NOTHING"""),
                        {**entry, "attributes": json.dumps(entry["attributes"])},
                    ).rowcount
                    if new:
                        fresh.append(entry)
                if fresh:
                    self._parse(db, tenant, fresh)
                    if self.observe:
                        self.observe(db, tenant, fresh)
                    added += len(fresh)
                db.execute(
                    text("""DELETE FROM logs WHERE tenant=:t AND seq<=(
                        SELECT seq FROM logs WHERE tenant=:t
                        ORDER BY seq DESC LIMIT 1 OFFSET :keep)"""),
                    dict(t=tenant, keep=self.retained),
                )
        return added

    def _parse(self, db: Connection, tenant: str, entries: list[dict]) -> None:
        """Give new logs their pattern. The caller's transaction already holds the write lock."""
        known = PatternSet(
            Pattern(
                row["service"],
                row["level"],
                row["template"].split(),
                row["count"],
                row["first_at"],
                row["last_at"],
                row["id"],
            )
            for row in db.execute(
                text("SELECT * FROM log_patterns WHERE tenant=:t ORDER BY id"), dict(t=tenant)
            ).mappings()
        )
        assigned = [
            (entry, known.assign(entry["service"], entry["level"], entry["message"], entry["at"]))
            for entry in entries
        ]
        for pattern in known.changed():
            values = dict(
                t=tenant,
                id=pattern.id,
                service=pattern.service,
                level=pattern.level,
                template=pattern.template,
                count=pattern.count,
                first=pattern.first,
                last=pattern.last,
            )
            if pattern.id is None:
                pattern.id = db.scalar(
                    text("""INSERT INTO log_patterns
                        (tenant,service,level,template,count,first_at,last_at)
                        VALUES(:t,:service,:level,:template,:count,:first,:last) RETURNING id"""),
                    values,
                )
            else:
                db.execute(
                    text("""UPDATE log_patterns SET template=:template,count=:count,
                        first_at=:first,last_at=:last WHERE tenant=:t AND id=:id"""),
                    values,
                )
        db.execute(
            text("UPDATE logs SET pattern=:pattern WHERE tenant=:t AND id=:id"),
            [dict(pattern=pattern.id, t=tenant, id=entry["id"]) for entry, pattern in assigned],
        )
        # Drops the patterns seen longest ago, so new symptoms always get one.
        db.execute(
            text("""DELETE FROM log_patterns WHERE tenant=:t AND id NOT IN (
                SELECT id FROM log_patterns WHERE tenant=:t
                ORDER BY last_at DESC, id DESC LIMIT :keep)"""),
            dict(t=tenant, keep=self.patterns),
        )

    def between(self, tenant: str, service: str, start: int, end: int) -> list[dict]:
        """The newest logs of a service in a period, given in milliseconds."""
        with self.engine.connect() as db:
            rows = db.execute(
                text("""SELECT seq,level,message,trace,attributes,at FROM logs
                    WHERE tenant=:t AND service=:s AND at>:start AND at<=:end
                    ORDER BY at DESC, seq DESC LIMIT 1000"""),
                dict(t=tenant, s=service, start=start, end=end),
            ).mappings()
            return [dict(row) | {"attributes": json.loads(row["attributes"])} for row in rows]

    def during(self, tenant: str, start: int, end: int) -> list[dict]:
        """The newest logs of all services in a period, given in milliseconds."""
        with self.engine.connect() as db:
            rows = db.execute(
                text("""SELECT seq,service,level,message,trace,attributes,at FROM logs
                    WHERE tenant=:t AND at>=:start AND at<=:end
                    ORDER BY at DESC, seq DESC LIMIT 1000"""),
                dict(t=tenant, start=start, end=end),
            ).mappings()
            return [dict(row) | {"attributes": json.loads(row["attributes"])} for row in rows]

    def recent(self, tenant: str, since: int, limit: int) -> list[dict]:
        """The newest logs of a workspace since a time in milliseconds."""
        with self.engine.connect() as db:
            rows = db.execute(
                text("""SELECT service,level,message,attributes FROM logs
                    WHERE tenant=:t AND at>=:since ORDER BY seq DESC LIMIT :limit"""),
                dict(t=tenant, since=since, limit=limit),
            ).mappings()
            return [dict(row) | {"attributes": json.loads(row["attributes"])} for row in rows]

    def top_patterns(self, tenant: str, limit: int = PAGE) -> list[dict]:
        """Return the most frequent patterns of a workspace."""
        with self.engine.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    text("""SELECT id,service,level,template,count,first_at,last_at
                        FROM log_patterns WHERE tenant=:t
                        ORDER BY count DESC, id LIMIT :limit"""),
                    dict(t=tenant, limit=limit),
                ).mappings()
            ]

    def window(self, tenant: str, start: int, end: int) -> list[dict]:
        """Every stored log of a period, oldest first. `end` is not included."""
        with self.engine.connect() as db:
            rows = db.execute(
                text("""SELECT service,level,message,trace,attributes,at FROM logs
                    WHERE tenant=:t AND at>=:start AND at<:end ORDER BY at, seq"""),
                dict(t=tenant, start=start, end=end),
            ).mappings()
            return [dict(row) | {"attributes": json.loads(row["attributes"])} for row in rows]

    def reaches(self, tenant: str, start: int) -> bool:
        """Whether logs since `start` are still there, or some may already be removed."""
        with self.engine.connect() as db:
            count, oldest = db.execute(
                text("SELECT COUNT(*),MIN(at) FROM logs WHERE tenant=:t"), dict(t=tenant)
            ).one()
        return count < self.retained or oldest <= start

    def histogram(self, tenant: str, start: int, step: int, buckets: int, **filters) -> list[dict]:
        """How many logs of each level fall into each step of a period."""
        where, values = self._where(tenant, since=start, until=start + step * buckets, **filters)
        points = [{"at": start + place * step, "levels": {}} for place in range(buckets)]
        with self.engine.connect() as db:
            for place, level, count in db.execute(
                text(f"""SELECT (at-:origin)/:step, level, COUNT(*) FROM logs
                    WHERE {where} GROUP BY 1,2"""),  # noqa: S608
                values | {"origin": start, "step": step},
            ):
                points[place]["levels"][level] = count
        return points

    @staticmethod
    def _where(tenant: str, **filters) -> tuple[str, dict]:
        """Conditions and their values. A filter that is None is left out."""
        conditions = {
            "service": "service=:service",
            "level": "level=:level",
            "trace": "trace=:trace",
            "before": "seq<:before",
            "contains": "LOWER(message) LIKE :contains ESCAPE '\\'",
            "pattern": "pattern=:pattern",
            "since": "at>=:since",
            "until": "at<:until",
        }
        values = {name: value for name, value in filters.items() if value not in (None, "")}
        if "contains" in values:
            escaped = values["contains"].lower()
            for special in ("\\", "%", "_"):
                escaped = escaped.replace(special, "\\" + special)
            values["contains"] = f"%{escaped}%"
        # Only the fixed conditions above are joined; every value is a bound parameter.
        where = " AND ".join(["tenant=:tenant", *(conditions[name] for name in values)])
        return where, values | {"tenant": tenant}

    def search(self, tenant: str, limit: int = PAGE, **filters) -> dict:
        """Return one page, newest first, and the cursor for the next page.

        Filters: service, level, contains, trace, pattern, since, until, and before as cursor.
        """
        where, values = self._where(tenant, **filters)
        with self.engine.connect() as db:
            rows = [
                dict(row)
                for row in db.execute(
                    text(f"""SELECT seq,service,level,message,trace,attributes,at,pattern FROM logs
                        WHERE {where} ORDER BY seq DESC LIMIT :limit"""),  # noqa: S608
                    values | {"limit": limit + 1},
                ).mappings()
            ]
        more = len(rows) > limit
        rows = rows[:limit]
        for row in rows:
            row["attributes"] = json.loads(row["attributes"])
        return {"logs": rows, "next": rows[-1]["seq"] if more else None}
