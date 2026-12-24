"""How well does the search find the right runbook?

Run from the project folder: python -m ai.retrieval
Every question in knowledge/questions.json belongs to one starter runbook. Search by meaning is
compared with a plain keyword search (BM25), on the same passages the application would store.
"""

import json
import math
import re
import time
from collections import Counter

import numpy as np

from ai.datasets import REPORTS, ROOT
from services.document_text import read, split
from services.documents import RUNBOOKS
from services.embeddings import TOKENS, Embedder
from services.knowledge import passage_text

FOLDER = ROOT / "data" / "models" / "embedder"
QUESTIONS = ROOT / "knowledge" / "questions.json"


def words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def keyword_scores(passages: list[str], question: str) -> np.ndarray:
    """BM25 with the usual constants."""
    counts = [Counter(words(p)) for p in passages]
    lengths = np.array([sum(c.values()) for c in counts])
    scores = np.zeros(len(passages))
    for word in set(words(question)):
        found = np.array([c[word] for c in counts])
        seen = (found > 0).sum()
        rarity = math.log(1 + (len(passages) - seen + 0.5) / (seen + 0.5))
        scores += rarity * found * 2.5 / (found + 1.5 * (0.25 + 0.75 * lengths / lengths.mean()))
    return scores


def place(scores: np.ndarray, owners: list[str], wanted: str) -> int:
    """Position of the first passage of the wanted runbook. Ties count against the search."""
    best = max(s for s, owner in zip(scores, owners, strict=True) if owner == wanted)
    others = [s for s, owner in zip(scores, owners, strict=True) if owner != wanted]
    return 1 + sum(bool(s >= best) for s in others)


def summary(places: list[int]) -> dict:
    return {f"recall_at_{k}": round(float(np.mean([p <= k for p in places])), 3) for k in (1, 3, 5)}


def main() -> None:
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    owners, passages = [], []
    for file in sorted(RUNBOOKS.glob("*.md")):
        for part in split("markdown", read("markdown", file.read_bytes())):
            owners.append(file.stem)
            passages.append(passage_text(file.stem, part.heading, part.text))
    embedder = Embedder(FOLDER)
    vectors = np.array(embedder.embed(passages))
    tokens = [len(c.ids) for c in embedder.tokenizer.encode_batch(passages)]
    meaning, keywords, times = [], [], []
    for row in questions:
        started = time.perf_counter()
        vector = np.array(embedder.embed([row["question"]])[0])
        times.append((time.perf_counter() - started) * 1000)
        meaning.append(place(vectors @ vector, owners, row["runbook"]))
        keywords.append(place(keyword_scores(passages, row["question"]), owners, row["runbook"]))
    report = {
        "embedder": embedder.version,
        "questions": len(questions),
        "passages": len(passages),
        "passages_cut_by_the_model": sum(t >= TOKENS for t in tokens),
        "meaning": summary(meaning),
        "keywords": summary(keywords),
        "question_ms_median": round(float(np.median(times)), 1),
        "not_first": [
            {"question": q["question"], "meaning": m, "keywords": k}
            for q, m, k in zip(questions, meaning, keywords, strict=True)
            if m > 1 or k > 1
        ],
    }
    text = json.dumps(report, indent=2) + "\n"
    (REPORTS / "retrieval.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
