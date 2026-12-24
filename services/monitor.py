import hashlib
import secrets
import time
from pathlib import Path
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url

from services.schema import schema_change

SERVICES = {"Payments": 124, "Authentication": 62, "Users": 83}
passwords = PasswordHasher()
dummy = passwords.hash(secrets.token_urlsafe())


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Monitor:
    def __init__(self, path: Path, threshold: int, url: str | None = None):
        target = make_url(url) if url else URL.create("sqlite", database=str(path))
        postgres = target.get_backend_name() == "postgresql"
        self.engine = create_engine(
            target,
            # Without a limit, requests hang instead of failing while PostgreSQL is down.
            connect_args={"connect_timeout": 10} if postgres else {},
            pool_pre_ping=True,
            hide_parameters=True,
        )
        self.threshold = threshold
        key = "SERIAL" if postgres else "INTEGER"
        with schema_change(self.engine) as db:
            for sql in [
                """CREATE TABLE IF NOT EXISTS accounts(
                    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL, role TEXT NOT NULL
                    CHECK(role IN ('admin','operator','viewer')))""",
                """CREATE TABLE IF NOT EXISTS sessions(
                    digest TEXT PRIMARY KEY, account TEXT NOT NULL REFERENCES accounts(id),
                    expires BIGINT NOT NULL)""",
                f"""CREATE TABLE IF NOT EXISTS tenant_incidents(
                    id {key} PRIMARY KEY, tenant TEXT NOT NULL, service TEXT NOT NULL,
                    latency INTEGER NOT NULL, opened BIGINT NOT NULL, resolved BIGINT)""",
                """CREATE UNIQUE INDEX IF NOT EXISTS active_per_tenant
                   ON tenant_incidents(tenant,service) WHERE resolved IS NULL""",
                """CREATE TABLE IF NOT EXISTS latest_latency(
                    tenant TEXT NOT NULL, service TEXT NOT NULL, latency INTEGER NOT NULL,
                    PRIMARY KEY(tenant,service))""",
            ]:
                db.execute(text(sql))

    def create_user(self, username: str, password: str, tenant: str, role: str) -> None:
        hashed = passwords.hash(password)
        with self.engine.begin() as db:
            db.execute(
                text("INSERT INTO accounts VALUES (:id,:tenant,:name,:hash,:role)"),
                dict(id=uuid4().hex, tenant=tenant, name=username, hash=hashed, role=role),
            )

    def login(self, username: str, password: str) -> str | None:
        with self.engine.connect() as db:
            row = (
                db.execute(text("SELECT * FROM accounts WHERE username=:name"), dict(name=username))
                .mappings()
                .first()
            )
        try:
            passwords.verify(row["password_hash"] if row else dummy, password)
        except VerifyMismatchError:
            return None
        if not row:
            return None
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.engine.begin() as db:
            db.execute(text("DELETE FROM sessions WHERE expires<=:now"), dict(now=now))
            db.execute(
                text("INSERT INTO sessions VALUES (:d,:id,:exp)"),
                dict(d=digest(token), id=row["id"], exp=now + 28800),
            )
        return token

    def identity(self, token: str) -> dict | None:
        with self.engine.connect() as db:
            row = (
                db.execute(
                    text("""SELECT id,tenant,username,role FROM accounts
                JOIN sessions ON account=id WHERE digest=:d AND expires>:now"""),
                    dict(d=digest(token), now=int(time.time())),
                )
                .mappings()
                .first()
            )
            return dict(row) if row else None

    def logout(self, token: str) -> None:
        with self.engine.begin() as db:
            db.execute(text("DELETE FROM sessions WHERE digest=:d"), dict(d=digest(token)))

    def members(self, tenant: str) -> list[dict]:
        with self.engine.connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    text("SELECT id,username,role FROM accounts WHERE tenant=:t ORDER BY username"),
                    dict(t=tenant),
                ).mappings()
            ]

    def change_role(self, tenant: str, uid: str, role: str) -> bool:
        with self.engine.begin() as db:
            return (
                db.execute(
                    text("""UPDATE accounts SET role=:role
                WHERE tenant=:t AND id=:id AND role!='admin'"""),
                    dict(t=tenant, id=uid, role=role),
                ).rowcount
                == 1
            )

    def sample(self, service: str, latency: int, tenant: str) -> None:
        with self.engine.begin() as db:
            sql = (
                """INSERT INTO tenant_incidents(tenant,service,latency,opened)
                    VALUES(:t,:s,:ms,:now) ON CONFLICT DO NOTHING"""
                if latency >= self.threshold
                else """UPDATE tenant_incidents SET resolved=:now
                    WHERE tenant=:t AND service=:s AND resolved IS NULL"""
            )
            db.execute(text(sql), dict(t=tenant, s=service, ms=latency, now=int(time.time())))
            db.execute(
                text("""INSERT INTO latest_latency VALUES(:t,:s,:ms)
                ON CONFLICT(tenant,service) DO UPDATE SET latency=excluded.latency"""),
                dict(t=tenant, s=service, ms=latency),
            )

    def snapshot(self, tenant: str) -> dict:
        with self.engine.connect() as db:
            rows = [
                dict(r)
                for r in db.execute(
                    text("""
                SELECT id,service,latency,opened,resolved FROM tenant_incidents
                WHERE tenant=:t ORDER BY (resolved IS NULL) DESC,id DESC LIMIT 50"""),
                    dict(t=tenant),
                ).mappings()
            ]
            latest = {
                r.service: r.latency
                for r in db.execute(
                    text("SELECT service,latency FROM latest_latency WHERE tenant=:t"),
                    dict(t=tenant),
                )
            }
        active = {r["service"]: r["latency"] for r in rows if r["resolved"] is None}
        return {
            "threshold": self.threshold,
            "incidents": rows,
            "services": [
                {
                    "name": name,
                    "latency": latest.get(name, active.get(name, ms)),
                    "fault": name in active,
                }
                for name, ms in SERVICES.items()
            ],
        }
