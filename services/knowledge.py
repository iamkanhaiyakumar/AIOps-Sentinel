"""Finds passages of a workspace's documents by words and by meaning.

Qdrant holds only vectors and ids. Every hit is looked up in the database again, so a deleted
document or one of another workspace can never appear, even if the index is behind.
"""

import re
import threading
import warnings
from pathlib import Path

from services.documents import DocumentStore
from services.embeddings import SIZE, Embedder, Reranker
from services.logs import logger

RETRY = 30.0
BATCH = 32
# How many passages each search may suggest, and how many of them are read closely.
CANDIDATES = 20
RERANKED = 12
# A passage counts as an answer if one of the two models is sure enough. The reranker misses
# questions in other words than the text, the vectors miss short ones. See ai/RETRIEVAL.md.
RELEVANT = 0.01
SIMILAR = 0.35
SENTENCES = 24
QUOTES = 3
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")
MARK = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


class SearchUnavailable(Exception):
    """Search is not set up, or Qdrant does not answer."""


def passage_text(title: str, heading: str, content: str) -> str:
    """What gets embedded. The headings often say best what a passage is about."""
    return f"{title}. {heading}\n{content}"


def whole(passage: dict) -> str:
    return passage_text(passage["title"], passage["heading"], passage["content"])


def join(lists: list[list[str]]) -> list[str]:
    """Reciprocal rank fusion: a part that several lists place high comes first."""
    scores: dict[str, float] = {}
    for found in lists:
        for place, part in enumerate(found, 1):
            scores[part] = scores.get(part, 0) + 1 / (60 + place)
    return sorted(scores, key=lambda part: (-scores[part], part))


def sentences(content: str) -> list[str]:
    """Sentences and list items, exactly as written but without the mark of the list."""
    found = []
    for line in content.split("\n"):
        found += [s.strip() for s in SENTENCE.split(MARK.sub("", line))]
    return [s for s in found if len(s) > 3]


def connect(url: str | None, key: str | None, path: Path | None):
    """A Qdrant server, or for one local process a folder without a server."""
    from qdrant_client import QdrantClient

    if url:
        return QdrantClient(url=url, api_key=key, timeout=10, check_compatibility=False)
    # Known, and harmless for the small amount of data in local mode.
    warnings.filterwarnings("ignore", message="Payload indexes have no effect")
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
    """Keeps the index up to date in the background and answers questions.

    A question is searched by words and by meaning. Both lists are joined, and the reranker puts
    the best candidates in order. Whatever is not available is left out.
    """

    def __init__(
        self,
        documents: DocumentStore,
        index: KnowledgeIndex | None,
        reranker: Reranker | None = None,
    ):
        self.documents = documents
        self.index = index
        self.reranker = reranker
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.working = threading.Lock()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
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
                self._report("knowledge index not updated", exc)
            self.wake.wait(RETRY)

    def _report(self, message: str, exc: Exception) -> None:
        reason = str(exc) if isinstance(exc, SearchUnavailable) else type(exc).__name__
        logger.warning(message, extra={"fields": {"error": reason}})

    def update(self) -> int:
        """Bring the index up to date and return how many documents changed."""
        with self.working:
            self.documents.add_terms()
            if not self.index:
                return 0
            name, done = self.index.collection, 0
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
                    self._report("document not indexed", exc)
        return done

    def search(self, tenant: str, question: str, limit: int = 5) -> dict:
        """The best passages with their sources, and quotes that answer the question."""
        lists, methods = [self.documents.with_words(tenant, question, CANDIDATES)], ["keywords"]
        near: dict[str, float] = {}
        if self.index:
            try:
                near = dict(self.index.nearest(tenant, question, CANDIDATES))
                lists.append(list(near))
                methods.append("meaning")
            except SearchUnavailable as exc:
                self._report("search by meaning failed", exc)
        order = join(lists)[: RERANKED if self.reranker else limit]
        passages = self.documents.passages(tenant, order)
        found = [
            passages[part] | {"similarity": near.get(part), "relevance": None, "relevant": None}
            for part in order
            if part in passages
        ]
        answer: list[dict] = []
        if self.reranker and found:
            try:
                found, answer = self._read_closely(question, found, limit)
                methods.append("reranking")
            except Exception as exc:  # The joined order is still useful.
                self._report("reranking failed", exc)
        found = [passage | {"number": n} for n, passage in enumerate(found[:limit], 1)]
        return {"answer": answer, "passages": found, "methods": methods}

    def _read_closely(self, question: str, passages: list[dict], limit: int):
        """The best passages in their final order, and the sentences that answer best.

        The sentences are quoted word for word, each with the number of its passage.
        """
        scores = self.reranker.score(question, [whole(p) for p in passages])
        order = sorted(range(len(passages)), key=lambda i: -scores[i])[:limit]
        found = [
            passages[i]
            | {
                "relevance": scores[i],
                "relevant": scores[i] >= RELEVANT or (passages[i]["similarity"] or 0) >= SIMILAR,
            }
            for i in order
        ]
        options = [
            (number, sentence)
            for number, passage in enumerate(found, 1)
            if passage["relevant"]
            for sentence in sentences(passage["content"])
        ][:SENTENCES]
        if not options:
            return found, []
        # With its headings, a short sentence is easier to judge.
        heads = [f"{found[n - 1]['title']}. {found[n - 1]['heading']}: {s}" for n, s in options]
        fit = self.reranker.score(question, heads)
        best = sorted(range(len(options)), key=lambda i: -fit[i])[:QUOTES]
        # In the order of the passages. The best is always kept, others only if they fit too.
        chosen = sorted(i for i in best if i == best[0] or fit[i] >= RELEVANT)
        return found, [{"source": options[i][0], "text": options[i][1]} for i in chosen]

    def overview(self, tenant: str) -> dict:
        name = self.index.collection if self.index else None
        rows = self.documents.titles(tenant)
        for row in rows:
            row["searchable"] = row.pop("indexed") == name and name is not None
        return {"documents": rows, "meaning": self.index is not None}
