import json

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

    def __init__(self, engine: Engine, retained: int = RETAINED, patterns: int = PATTERNS):
        self.engine = engine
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

    def search(
        self,
        tenant: str,
        service: str | None = None,
        level: str | None = None,
        contains: str | None = None,
        trace: str | None = None,
        before: int | None = None,
        limit: int = PAGE,
        pattern: int | None = None,
    ) -> dict:
        """Return one page, newest first, and the cursor for the next page."""
        like = None
        if contains:
            escaped = contains.lower()
            for special in ("\\", "%", "_"):
                escaped = escaped.replace(special, "\\" + special)
            like = f"%{escaped}%"
        filters = {
            "service=:service": service,
            "level=:level": level,
            "trace=:trace": trace,
            "seq<:before": before,
            "LOWER(message) LIKE :contains ESCAPE '\\'": like,
            "pattern=:pattern": pattern,
        }
        names = ("service", "level", "trace", "before", "contains", "pattern")
        # Only the fixed fragments above are joined; every value is a bound parameter.
        where = " AND ".join(["tenant=:tenant", *(k for k, v in filters.items() if v is not None)])
        values = dict(zip(names, filters.values(), strict=True))
        with self.engine.connect() as db:
            rows = [
                dict(row)
                for row in db.execute(
                    text(f"""SELECT seq,service,level,message,trace,attributes,at,pattern FROM logs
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
