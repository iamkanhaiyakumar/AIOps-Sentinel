from pathlib import Path

import pytest

from ai.reranker import fetch
from services.embeddings import Embedder, Reranker
from services.keywords import rank, terms
from services.knowledge import join, sentences

MODELS = Path("data/models")


def test_terms_are_simple_word_forms():
    assert terms("Why are the Queries slow?") == ["query", "slow"]
    assert terms("cpu_ms status class analysis") == [
        "cpu_ms",
        "cpu",
        "ms",
        "status",
        "class",
        "analysis",
    ]
    assert terms("What should I do?") == [] and terms("x" * 65) == []


def test_rare_words_and_short_passages_count_more():
    found = [("a", "gateway", 1, 10), ("b", "gateway", 1, 10), ("b", "restart", 1, 10)]
    assert rank(found, 5, 10, 5) == ["b", "a"]
    assert rank([("long", "x", 1, 90), ("short", "x", 1, 5)], 9, 20, 5) == ["short", "long"]
    assert rank(found, 5, 10, 1) == ["b"] and rank([], 0, 1, 5) == []


def test_parts_in_both_lists_come_first():
    assert join([["a", "b"], ["b", "c"]]) == ["b", "a", "c"]
    assert join([[], []]) == []


def test_sentences_stay_as_written():
    written = (
        "1. Check port 5432. Then e.g. the disk.\n- Never delete data!\n\nVersion 1.2 is fine."
    )
    assert sentences(written) == [
        "Check port 5432.",
        "Then e.g. the disk.",
        "Never delete data!",
        "Version 1.2 is fine.",
    ]


class Response:
    def __init__(self, content):
        self.content = content

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def raise_for_status(self):
        pass

    def iter_bytes(self):
        yield self.content


class Client:
    def stream(self, method, url):
        return Response(b"model")


def test_downloads_with_another_size_or_content_are_refused(tmp_path):
    with pytest.raises(ValueError, match="larger"):
        fetch(Client(), "", tmp_path / "x", 4, "")
    with pytest.raises(ValueError, match="checksum"):
        fetch(Client(), "", tmp_path / "x", 5, "0" * 64)


@pytest.mark.skipif(not (MODELS / "reranker/model.onnx").exists(), reason="needs the model files")
def test_the_real_models_agree_on_an_easy_question():
    question = "How do I free memory?"
    passages = [
        "Bread needs flour.",
        "Restart the service to free memory after a leak.",
        "Hello " * 900,
    ]
    scores = Reranker(MODELS / "reranker").score(question, passages)
    assert scores[1] > 0.5 > max(scores[0], scores[2]) and min(scores) >= 0
    if (MODELS / "embedder/model.onnx").exists():
        first, *others = Embedder(MODELS / "embedder").embed([question, *passages])
        near = [sum(a * b for a, b in zip(first, other, strict=True)) for other in others]
        assert max(near) == near[1] and abs(sum(a * a for a in first) - 1) < 1e-5
