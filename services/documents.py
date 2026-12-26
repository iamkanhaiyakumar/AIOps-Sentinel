"""The documents of each workspace. The database is the original; the search index is a copy."""

import hashlib
import time
from collections import Counter
from pathlib import Path
from uuid import uuid4

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from services.document_text import read, split, title_of
from services.keywords import QUESTION_WORDS, rank, terms
from services.schema import schema_change

DOCUMENTS = 200
DOCUMENT_LOCK = 7_215_003
RUNBOOKS = Path(__file__).parents[1] / "knowledge" / "runbooks"


class TooManyDocuments(Exception):
    """The workspace is full."""


class DocumentStore:
    def __init__(self, engine: Engine, limit: int = DOCUMENTS):
        self.engine = engine
        self.limit = limit
        key = "SERIAL" if engine.dialect.name == "postgresql" else "INTEGER"
        with schema_change(engine) as db:
            # A deleted document keeps an empty row until the index has forgotten it too.
            db.execute(
                text(f"""CREATE TABLE IF NOT EXISTS documents(
                    id {key} PRIMARY KEY, tenant TEXT NOT NULL, title TEXT NOT NULL,
                    format TEXT NOT NULL, checksum TEXT NOT NULL, version INTEGER NOT NULL,
                    updated BIGINT NOT NULL, updated_by TEXT NOT NULL,
                    indexed TEXT, deleted BIGINT)""")
            )
            db.execute(
                text("""CREATE UNIQUE INDEX IF NOT EXISTS document_title
                    ON documents(tenant,title) WHERE deleted IS NULL""")
            )
            db.execute(
                text("""CREATE TABLE IF NOT EXISTS document_parts(
                    id TEXT PRIMARY KEY, tenant TEXT NOT NULL,
                    document BIGINT NOT NULL REFERENCES documents(id),
                    position INTEGER NOT NULL, heading TEXT NOT NULL, page INTEGER,
                    content TEXT NOT NULL, words INTEGER, UNIQUE(document,position))""")
            )
            # Documents from before the keyword search get their terms from add_terms().
            columns = {column["name"] for column in inspect(db).get_columns("document_parts")}
            if "words" not in columns:
                db.execute(text("ALTER TABLE document_parts ADD COLUMN words INTEGER"))
            db.execute(
                text("""CREATE TABLE IF NOT EXISTS part_terms(
                    tenant TEXT NOT NULL, term TEXT NOT NULL, part TEXT NOT NULL
                    REFERENCES document_parts(id), count INTEGER NOT NULL,
                    PRIMARY KEY(tenant,term,part))""")
            )
            db.execute(text("CREATE INDEX IF NOT EXISTS terms_by_part ON part_terms(part)"))

    def _lock(self, db: Connection, tenant: str) -> None:
        """One change of a workspace's documents at a time."""
        if self.engine.dialect.name == "postgresql":
            db.execute(
                text("SELECT pg_advisory_xact_lock(:key, hashtext(:t))"),
                dict(key=DOCUMENT_LOCK, t=tenant),
            )
        else:
            # SQLite takes its write lock at the first change, even if that changes nothing.
            db.execute(text("UPDATE documents SET version=version WHERE id=-1"))

    def add(self, tenant: str, filename: str, content: bytes, user: str) -> dict:
        """Store a file. The same title replaces the older version; the same content does nothing.

        Raises DocumentError if the file cannot be used.
        """
        title, kind = title_of(filename)
        checksum = hashlib.sha256(kind.encode() + content).hexdigest()
        parts = split(kind, read(kind, content))
        values = dict(t=tenant, title=title, kind=kind, sum=checksum, user=user)
        values["now"] = round(time.time() * 1000)
        with self.engine.begin() as db:
            self._lock(db, tenant)
            known = (
                db.execute(
                    text("""SELECT id,checksum FROM documents
                        WHERE tenant=:t AND title=:title AND deleted IS NULL"""),
                    values,
                )
                .mappings()
                .first()
            )
            if known and known["checksum"] == checksum:
                return {"id": known["id"], "title": title, "changed": False}
            if known:
                number = known["id"]
                self._drop_parts(db, tenant, number)
                db.execute(
                    text("""UPDATE documents SET format=:kind, checksum=:sum, version=version+1,
                        updated=:now, updated_by=:user, indexed=NULL WHERE id=:id"""),
                    values | {"id": number},
                )
            else:
                count = db.scalar(
                    text("SELECT COUNT(*) FROM documents WHERE tenant=:t AND deleted IS NULL"),
                    values,
                )
                if count >= self.limit:
                    raise TooManyDocuments
                number = db.scalar(
                    text("""INSERT INTO documents
                        (tenant,title,format,checksum,version,updated,updated_by)
                        VALUES(:t,:title,:kind,:sum,1,:now,:user) RETURNING id"""),
                    values,
                )
            db.execute(
                text("""INSERT INTO document_parts(id,tenant,document,position,heading,page,content)
                    VALUES(:id,:t,:document,:position,:heading,:page,:content)"""),
                [
                    dict(
                        id=str(uuid4()),
                        t=tenant,
                        document=number,
                        position=position,
                        heading=part.heading,
                        page=part.page,
                        content=part.text,
                    )
                    for position, part in enumerate(parts)
                ],
            )
            self._store_terms(db, tenant, number, title)
        return {"id": number, "title": title, "changed": True}

    def _drop_parts(self, db: Connection, tenant: str, number: int) -> None:
        values = dict(t=tenant, id=number)
        db.execute(
            text("""DELETE FROM part_terms WHERE part IN (
                SELECT id FROM document_parts WHERE tenant=:t AND document=:id)"""),
            values,
        )
        db.execute(text("DELETE FROM document_parts WHERE tenant=:t AND document=:id"), values)

    def _store_terms(self, db: Connection, tenant: str, number: int, title: str) -> None:
        """Note which words occur in each part, including its title and headings."""
        parts = db.execute(
            text("""SELECT id,heading,content FROM document_parts
                WHERE tenant=:t AND document=:id AND words IS NULL"""),
            dict(t=tenant, id=number),
        ).all()
        for part, heading, content in parts:
            counts = Counter(terms(f"{title} {heading} {content}"))
            if counts:
                db.execute(
                    text("INSERT INTO part_terms(tenant,term,part,count) VALUES(:t,:term,:p,:n)"),
                    [dict(t=tenant, term=term, p=part, n=n) for term, n in counts.items()],
                )
            db.execute(
                text("UPDATE document_parts SET words=:n WHERE id=:p"),
                dict(n=counts.total(), p=part),
            )

    def add_terms(self) -> int:
        """Prepare documents that were stored before the keyword search existed."""
        with self.engine.connect() as db:
            rows = db.execute(
                text("""SELECT DISTINCT d.id,d.tenant FROM documents d
                    JOIN document_parts p ON p.document=d.id WHERE words IS NULL""")
            ).all()
        for number, tenant in rows:
            with self.engine.begin() as db:
                self._lock(db, tenant)
                title = db.scalar(
                    text("SELECT title FROM documents WHERE id=:id AND deleted IS NULL"),
                    dict(id=number),
                )
                if title is not None:
                    self._store_terms(db, tenant, number, title)
        return len(rows)

    def with_words(self, tenant: str, question: str, limit: int) -> list[str]:
        """Parts that share words with the question, best first."""
        wanted = list(dict.fromkeys(terms(question)))[:QUESTION_WORDS]
        if not wanted:
            return []
        values = {"t": tenant} | {f"w{i}": term for i, term in enumerate(wanted)}
        places = ",".join(f":w{i}" for i in range(len(wanted)))
        with self.engine.connect() as db:
            size, average = db.execute(
                text("SELECT COUNT(*),AVG(words) FROM document_parts WHERE tenant=:t"), values
            ).one()
            found = db.execute(
                text(f"""SELECT part,term,count,words FROM part_terms
                    JOIN document_parts p ON p.id=part
                    WHERE part_terms.tenant=:t AND term IN ({places})"""),  # noqa: S608
                values,
            ).all()
        return rank(found, size, float(average or 1), limit)

    def add_starters(self, tenant: str, user: str) -> int:
        """Add the runbooks of this project. Titles that exist already are left alone."""
        existing = {row["title"] for row in self.titles(tenant)}
        added = 0
        for file in sorted(RUNBOOKS.glob("*.md")):
            if title_of(file.name)[0] not in existing:
                self.add(tenant, file.name, file.read_bytes(), user)
                added += 1
        return added

    def titles(self, tenant: str) -> list[dict]:
        with self.engine.connect() as db:
            rows = db.execute(
                text("""SELECT d.id,title,format,version,updated,updated_by,indexed,
                    (SELECT COUNT(*) FROM document_parts p WHERE p.document=d.id) AS parts
                    FROM documents d WHERE tenant=:t AND deleted IS NULL ORDER BY title"""),
                dict(t=tenant),
            ).mappings()
            return [dict(row) for row in rows]

    def get(self, tenant: str, number: int) -> dict | None:
        """One document with its parts in order."""
        with self.engine.connect() as db:
            row = (
                db.execute(
                    text("""SELECT id,title,format,version,updated,updated_by FROM documents
                        WHERE tenant=:t AND id=:id AND deleted IS NULL"""),
                    dict(t=tenant, id=number),
                )
                .mappings()
                .first()
            )
            if not row:
                return None
            parts = db.execute(
                text("""SELECT heading,page,content FROM document_parts
                    WHERE tenant=:t AND document=:id ORDER BY position"""),
                dict(t=tenant, id=number),
            ).mappings()
            return dict(row) | {"parts": [dict(part) for part in parts]}

    def delete(self, tenant: str, number: int) -> bool:
        """Remove the content at once. The indexer removes the rest."""
        with self.engine.begin() as db:
            self._lock(db, tenant)
            found = db.execute(
                text("""UPDATE documents SET deleted=:now, checksum='', title='', updated_by=''
                    WHERE tenant=:t AND id=:id AND deleted IS NULL"""),
                dict(t=tenant, id=number, now=round(time.time() * 1000)),
            ).rowcount
            self._drop_parts(db, tenant, number)
            return found == 1

    def passages(self, tenant: str, ids: list[str]) -> dict[str, dict]:
        """Parts by id, only from this workspace's current documents."""
        found = {}
        with self.engine.connect() as db:
            for part in ids:
                row = (
                    db.execute(
                        text("""SELECT d.id AS document,title,version,heading,page,content
                            FROM document_parts p JOIN documents d ON d.id=p.document
                            WHERE p.id=:id AND p.tenant=:t AND d.tenant=:t
                            AND d.deleted IS NULL"""),
                        dict(id=part, t=tenant),
                    )
                    .mappings()
                    .first()
                )
                if row:
                    found[part] = dict(row)
        return found

    # The rest is for the indexer, which works for all workspaces.

    def waiting(self, index: str) -> list[dict]:
        """Documents that the index does not know in their current state, oldest first."""
        with self.engine.connect() as db:
            rows = db.execute(
                text("""SELECT id,tenant,version,title,deleted FROM documents
                    WHERE deleted IS NOT NULL OR indexed IS NULL OR indexed<>:index
                    ORDER BY id"""),
                dict(index=index),
            ).mappings()
            return [dict(row) for row in rows]

    def parts(self, number: int, version: int) -> list[dict]:
        with self.engine.connect() as db:
            rows = db.execute(
                text("""SELECT p.id,heading,content FROM document_parts p
                    JOIN documents d ON d.id=p.document
                    WHERE d.id=:id AND version=:v AND deleted IS NULL ORDER BY position"""),
                dict(id=number, v=version),
            ).mappings()
            return [dict(row) for row in rows]

    def mark_indexed(self, number: int, version: int, index: str) -> None:
        """Only if the document is still the version that was indexed."""
        with self.engine.begin() as db:
            db.execute(
                text("""UPDATE documents SET indexed=:index
                    WHERE id=:id AND version=:v AND deleted IS NULL"""),
                dict(index=index, id=number, v=version),
            )

    def forget_index(self, index: str) -> None:
        """The index was lost, so every document has to be added to it again."""
        with self.engine.begin() as db:
            db.execute(
                text("UPDATE documents SET indexed=NULL WHERE indexed=:index"), dict(index=index)
            )

    def drop_deleted(self, number: int) -> None:
        with self.engine.begin() as db:
            db.execute(
                text("DELETE FROM documents WHERE id=:id AND deleted IS NOT NULL"), dict(id=number)
            )
