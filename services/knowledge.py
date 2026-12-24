"""Finds passages of a workspace's documents by meaning, with Qdrant.

Qdrant holds only vectors and ids. Every hit is looked up in the database again, so a deleted
document or one of another workspace can never appear, even if the index is behind.
"""

import threading
from pathlib import Path

from services.documents import DocumentStore
from services.embeddings import SIZE, Embedder
from services.logs import logger

RETRY = 30.0
BATCH = 32


class SearchUnavailable(Exception):
    """Search is not set up, or Qdrant does not answer."""


def passage_text(title: str, heading: str, content: str) -> str:
    """What gets embedded. The headings often say best what a passage is about."""
    return f"{title}. {heading}\n{content}"


def connect(url: str | None, key: str | None, path: Path | None):
    """A Qdrant server, or for one local process a folder without a server."""
    from qdrant_client import QdrantClient

    if url:
        return QdrantClient(url=url, api_key=key, timeout=10, check_compatibility=False)
    return QdrantClient(path=str(path), force_disable_check_same_thread=True)


class KnowledgeIndex:
    def __init__(self, client, embedder: Embedder, name: str = "knowledge"):
        self.client = client
        self.embedder = embedder
        # Another model needs another collection. Documents then move over by themselves.
        self.collection = f"{name}-{embedder.version}"
        # The local mode of Qdrant is not made for several threads.
        self.guard = threading.RLock()

    def _call(self, action: str, **options):
        with self.guard:
            try:
                return getattr(self.client, action)(collection_name=self.collection, **options)
            except Exception as exc:  # The library raises many unrelated types.
                raise SearchUnavailable(type(exc).__name__) from exc

    def prepare(self) -> bool:
        """Create the collection. Returns whether it was missing."""
        from qdrant_client import models

        if self._call("collection_exists"):
            return False
        vectors = models.VectorParams(size=SIZE, distance=models.Distance.COSINE)
        try:
            self._call(
                "create_collection",
                vectors_config=vectors,
                # Searches always stay inside one workspace, so each gets its own graph.
                hnsw_config=models.HnswConfigDiff(payload_m=16, m=0),
            )
        except SearchUnavailable:
            # Another process may have been faster.
            if not self._call("collection_exists"):
                raise
        for field, schema in (
            ("tenant", models.KeywordIndexParams(type="keyword", is_tenant=True)),
            ("document", models.PayloadSchemaType.INTEGER),
        ):
            self._call("create_payload_index", field_name=field, field_schema=schema)
        return True

    def store(self, document: dict, parts: list[dict]) -> None:
        """Add the parts of one version and remove those of older ones."""
        from qdrant_client import models

        for start in range(0, len(parts), BATCH):
            some = parts[start : start + BATCH]
            vectors = self.embedder.embed(
                [passage_text(document["title"], p["heading"], p["content"]) for p in some]
            )
            payload = {k: document[k] for k in ("tenant", "version")} | {"document": document["id"]}
            points = [
                models.PointStruct(id=part["id"], vector=vector, payload=payload)
                for part, vector in zip(some, vectors, strict=True)
            ]
            self._call("upsert", points=points, wait=True)
        self.remove(document["id"], before=document["version"])

    def remove(self, document: int, before: int | None = None) -> None:
        from qdrant_client import models

        conditions = [
            models.FieldCondition(key="document", match=models.MatchValue(value=document))
        ]
        if before is not None:
            conditions.append(models.FieldCondition(key="version", range=models.Range(lt=before)))
        chosen = models.FilterSelector(filter=models.Filter(must=conditions))
        self._call("delete", points_selector=chosen, wait=True)

    def nearest(self, tenant: str, question: str, limit: int) -> list[tuple[str, float]]:
        from qdrant_client import models

        own = models.FieldCondition(key="tenant", match=models.MatchValue(value=tenant))
        found = self._call(
            "query_points",
            query=self.embedder.embed([question])[0],
            query_filter=models.Filter(must=[own]),
            limit=limit,
            with_payload=False,
        )
        return [(str(point.id), point.score) for point in found.points]


class Knowledge:
    """Keeps the index up to date in the background and answers questions."""

    def __init__(self, documents: DocumentStore, index: KnowledgeIndex | None):
        self.documents = documents
        self.index = index
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.working = threading.Lock()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.index:
            self.thread = threading.Thread(target=self._run, name="knowledge", daemon=True)
            self.thread.start()

    def stop(self) -> None:
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(15)

    def changed(self) -> None:
        self.wake.set()

    def _run(self) -> None:
        while not self.stopping.is_set():
            self.wake.clear()
            try:
                self.update()
            except Exception as exc:  # Anything: this thread must survive to try again.
                self._report(exc)
            self.wake.wait(RETRY)

    def _report(self, exc: Exception) -> None:
        reason = str(exc) if isinstance(exc, SearchUnavailable) else type(exc).__name__
        logger.warning("knowledge index not updated", extra={"fields": {"error": reason}})

    def update(self) -> int:
        """Bring the index up to date and return how many documents changed."""
        if not self.index:
            return 0
        name, done = self.index.collection, 0
        with self.working:
            if self.index.prepare():
                self.documents.forget_index(name)
            for document in self.documents.waiting(name):
                if self.stopping.is_set():
                    break
                number, version = document["id"], document["version"]
                if document["deleted"]:
                    self.index.remove(number)
                    self.documents.drop_deleted(number)
                    done += 1
                    continue
                try:
                    parts = self.documents.parts(number, version)
                    if parts:
                        self.index.store(document, parts)
                        self.documents.mark_indexed(number, version, name)
                        done += 1
                except SearchUnavailable:
                    raise
                except Exception as exc:  # One bad document must not stop the others.
                    self._report(exc)
        return done

    def search(self, tenant: str, question: str, limit: int) -> list[dict]:
        """The passages closest in meaning, best first."""
        if not self.index:
            raise SearchUnavailable("NotConfigured")
        hits = self.index.nearest(tenant, question, limit)
        passages = self.documents.passages(tenant, [part for part, _ in hits])
        return [
            passages[part] | {"score": round(score, 3)} for part, score in hits if part in passages
        ]

    def overview(self, tenant: str) -> dict:
        name = self.index.collection if self.index else None
        rows = self.documents.titles(tenant)
        for row in rows:
            row["searchable"] = name is not None and row.pop("indexed") == name
            row.pop("indexed", None)
        return {"documents": rows, "search": self.index is not None}
