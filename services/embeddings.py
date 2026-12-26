"""Small language models that run inside the application: one for vectors, one for relevance."""

import hashlib
import threading
from collections.abc import Sequence
from pathlib import Path

FILES = ("model.onnx", "tokenizer.json")
SIZE = 384
BATCH = 16


class TextModel:
    """A model in ONNX format with its tokenizer. Loaded only when it is first needed."""

    name = "model"
    # Longer texts are cut.
    tokens = 256

    def __init__(self, folder: Path):
        digest = hashlib.sha256()
        for name in FILES:
            with (folder / name).open("rb") as file:
                while block := file.read(1024 * 1024):
                    digest.update(block)
        self.version = f"{self.name}-{digest.hexdigest()[:12]}"
        self.folder = folder
        self.guard = threading.Lock()
        self.session = None
        self.tokenizer = None

    def _load(self) -> None:
        import onnxruntime
        from tokenizers import Tokenizer

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        # Keeps memory from growing to the size of the largest batch ever seen.
        options.enable_cpu_mem_arena = False
        tokenizer = Tokenizer.from_file(str(self.folder / "tokenizer.json"))
        tokenizer.enable_truncation(self.tokens)
        tokenizer.enable_padding()
        self.session = onnxruntime.InferenceSession(
            str(self.folder / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = tokenizer

    def _run(self, texts: Sequence):
        """The answer of the network for one batch, and which tokens are real.

        One batch at a time, so a question waits only briefly while documents are indexed.
        """
        import numpy as np

        with self.guard:
            if self.session is None:
                self._load()
            coded = self.tokenizer.encode_batch(list(texts))
            mask = np.array([c.attention_mask for c in coded], np.int64)
            (found,) = self.session.run(
                None,
                {
                    "input_ids": np.array([c.ids for c in coded], np.int64),
                    "attention_mask": mask,
                    "token_type_ids": np.array([c.type_ids for c in coded], np.int64),
                },
            )
        return found, mask


class Embedder(TextModel):
    """all-MiniLM-L6-v2, exported by ai/embedder.py. Texts of similar meaning get vectors that
    point the same way. Vectors of different versions must never be compared."""

    name = "minilm"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        import numpy as np

        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH):
            words, mask = self._run(texts[start : start + BATCH])
            # The average of all words, scaled to length 1.
            total = (words * mask[:, :, None]).sum(axis=1)
            vectors += (total / np.linalg.norm(total, axis=1, keepdims=True)).tolist()
        return vectors


class Reranker(TextModel):
    """ms-marco-MiniLM-L6-v2, fetched by ai/reranker.py. It reads a question and a passage
    together, which is slower than comparing vectors but judges better."""

    name = "reranker"
    tokens = 384

    def score(self, question: str, passages: Sequence[str]) -> list[float]:
        """How well each passage answers the question, from 0 to 1."""
        import numpy as np

        # Similar lengths together, because each batch is filled up to its longest text.
        order = sorted(range(len(passages)), key=lambda i: len(passages[i]))
        scores = [0.0] * len(passages)
        for start in range(0, len(order), BATCH):
            chosen = order[start : start + BATCH]
            found, _ = self._run([(question, passages[i]) for i in chosen])
            for i, value in zip(chosen, found.reshape(-1), strict=True):
                scores[i] = float(1 / (1 + np.exp(-value)))
        return scores
