"""Turns texts into vectors: texts with a similar meaning get vectors that point the same way."""

import hashlib
import threading
from collections.abc import Sequence
from pathlib import Path

FILES = ("model.onnx", "tokenizer.json")
SIZE = 384
# The model was trained on texts of up to 256 tokens and ignores the rest.
TOKENS = 256
BATCH = 16


class Embedder:
    """all-MiniLM-L6-v2, exported by ai/embedder.py. Loaded only when it is first needed."""

    def __init__(self, folder: Path):
        digest = hashlib.sha256()
        for name in FILES:
            with (folder / name).open("rb") as file:
                while block := file.read(1024 * 1024):
                    digest.update(block)
        # Vectors of different versions must never be compared, so each has its own name.
        self.version = "minilm-" + digest.hexdigest()[:12]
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
        tokenizer.enable_truncation(TOKENS)
        tokenizer.enable_padding()
        self.session = onnxruntime.InferenceSession(
            str(self.folder / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = tokenizer

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        import numpy as np

        found: list[list[float]] = []
        for start in range(0, len(texts), BATCH):
            # One batch at a time, so a question waits only briefly while documents are indexed.
            with self.guard:
                if self.session is None:
                    self._load()
                coded = self.tokenizer.encode_batch(list(texts[start : start + BATCH]))
                mask = np.array([c.attention_mask for c in coded], np.int64)
                (words,) = self.session.run(
                    ["words"],
                    {
                        "input_ids": np.array([c.ids for c in coded], np.int64),
                        "attention_mask": mask,
                        "token_type_ids": np.array([c.type_ids for c in coded], np.int64),
                    },
                )
            # The average of all words, scaled to length 1.
            total = (words * mask[:, :, None]).sum(axis=1)
            found += (total / np.linalg.norm(total, axis=1, keepdims=True)).tolist()
        return found
