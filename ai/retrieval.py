"""How well does the search find the right runbook, and does it notice when there is no answer?

Run from the project folder: python -m ai.retrieval
Uses the search of the application itself, with its own database and index in a temporary folder.
Every question in knowledge/questions.json belongs to one starter runbook, or to none. The limits
for a relevant passage were chosen on the first set only; the second set checks them. Each question
also lists phrases from the runbooks. An answer counts as correct if a quote contains one.
"""

import json
import tempfile
import time
from pathlib import Path

import numpy as np
from sqlalchemy import create_engine

from ai.datasets import REPORTS, ROOT
from services.documents import DocumentStore
from services.embeddings import Embedder, Reranker
from services.knowledge import (
    CANDIDATES,
    RELEVANT,
    SIMILAR,
    Knowledge,
    KnowledgeIndex,
    connect,
    join,
    passage_text,
)

MODELS = ROOT / "data" / "models"
QUESTIONS = ROOT / "knowledge" / "questions.json"
TENANT = "study"
SETS = ("first", "second")


def place(owners: list[str], wanted: str) -> int:
    """Position of the first passage of the wanted runbook."""
    return owners.index(wanted) + 1 if wanted in owners else 999


def summary(places: list[int]) -> dict:
    found = {f"recall_at_{k}": round(float(np.mean([p <= k for p in places])), 3) for k in (1, 3)}
    return found | {"mean_reciprocal_rank": round(float(np.mean([1 / p for p in places])), 3)}


def study(knowledge: Knowledge, rows: list[dict]) -> dict:
    documents = knowledge.documents
    places: dict[str, list[int]] = {k: [] for k in ("keywords", "meaning", "joined", "reranked")}
    times, best, quoted, misses = [], [], [], []
    correct, first_correct, quotes, fitting = 0, 0, 0, 0
    for row in rows:
        question, wanted = row["question"], row["runbook"]
        started = time.perf_counter()
        answer = knowledge.search(TENANT, question, 10)
        times.append((time.perf_counter() - started) * 1000)
        if answer["methods"] != ["keywords", "meaning", "reranking"]:
            raise RuntimeError("A part of the search is not available")
        passages = answer["passages"]
        best.append(round(passages[0]["relevance"], 3))
        sources = [passages[quote["source"] - 1]["title"] for quote in answer["answer"]]
        quoted.append(sources)
        if not wanted:
            continue
        hits = [any(p in quote["text"] for p in row["answers"]) for quote in answer["answer"]]
        found_in = [any(p in one["content"] for p in row["answers"]) for one in passages]
        correct += any(hits)
        first_correct += found_in[0]
        quotes += len(hits)
        fitting += sum(source == wanted for source in sources)
        words = documents.with_words(TENANT, question, CANDIDATES)
        near = [part for part, _ in knowledge.index.nearest(TENANT, question, CANDIDATES)]
        for name, parts in (
            ("keywords", words),
            ("meaning", near),
            ("joined", join([words, near])),
        ):
            titles = documents.passages(TENANT, parts)
            places[name].append(place([titles[part]["title"] for part in parts], wanted))
        places["reranked"].append(place([p["title"] for p in passages], wanted))
        if not any(hits):
            row = {"question": question} | {name: found[-1] for name, found in places.items()}
            misses.append(
                row | {"relevance": best[-1], "answer": [q["text"] for q in answer["answer"]]}
            )
    known = np.array([row["runbook"] is not None for row in rows])
    right = [row["runbook"] in q for row, q in zip(rows, quoted, strict=True) if row["runbook"]]
    return {
        "with_answer": int(known.sum()),
        "without_answer": int((~known).sum()),
        **{name: summary(found) for name, found in places.items()},
        "quotes_the_right_runbook": int(sum(right)),
        "first_passage_has_the_answer": first_correct,
        "answered_correctly": correct,
        "quotes": quotes,
        "quotes_from_the_right_runbook": fitting,
        "silent_without_answer": sum(
            not q for row, q in zip(rows, quoted, strict=True) if not row["runbook"]
        ),
        "search_ms_median": round(float(np.median(times))),
        "search_ms_slowest": round(max(times)),
        "misses": misses,
    }


def main() -> None:
    rows = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    embedder, reranker = Embedder(MODELS / "embedder"), Reranker(MODELS / "reranker")
    with tempfile.TemporaryDirectory() as folder:
        engine = create_engine(f"sqlite:///{Path(folder) / 'study.db'}")
        client = connect(None, None, Path(folder) / "index")
        documents = DocumentStore(engine)
        documents.add_starters(TENANT, "study")
        knowledge = Knowledge(documents, KnowledgeIndex(client, embedder), reranker)
        knowledge.update()
        passages = [
            passage_text(row["title"], part["heading"], part["content"])
            for row in documents.titles(TENANT)
            for part in documents.get(TENANT, row["id"])["parts"]
        ]
        knowledge.search(TENANT, "Load the models before the first measurement")
        report = {
            "embedder": embedder.version,
            "reranker": reranker.version,
            "limits": {"reranker": RELEVANT, "similarity": SIMILAR},
            "passages": len(passages),
            "passages_cut_by_the_model": sum(
                len(c.ids) >= embedder.tokens for c in embedder.tokenizer.encode_batch(passages)
            ),
        } | {name: study(knowledge, [r for r in rows if r["set"] == name]) for name in SETS}
        client.close()
        engine.dispose()
    text = json.dumps(report, indent=2) + "\n"
    (REPORTS / "retrieval.json").write_text(text, encoding="utf-8", newline="\n")
    print(text)


if __name__ == "__main__":
    main()
