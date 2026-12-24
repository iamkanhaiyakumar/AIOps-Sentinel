"""Turn the all-MiniLM-L6-v2 sentence model into a file for the application.

Run from the project folder: python -m ai.embedder
The application then needs only onnxruntime and tokenizers, not torch, which would take several
hundred megabytes more memory. The answers of both are compared before the files are kept. The
model must already be in the Hugging Face folder of this computer; nothing is downloaded.
"""

import json
import os
import shutil
import tempfile
from pathlib import Path

# TensorFlow would be loaded too if it is installed, which takes a minute and is not used.
os.environ["USE_TF"] = os.environ["USE_FLAX"] = "0"

import numpy as np  # noqa: E402
import torch  # noqa: E402
from sentence_transformers import SentenceTransformer  # noqa: E402
from torch.onnx._internal.torchscript_exporter import onnx_proto_utils  # noqa: E402

from ai.anomaly import MODELS  # noqa: E402
from ai.datasets import ROOT  # noqa: E402
from services.embeddings import FILES, Embedder  # noqa: E402

# This step needs another package and only matters for custom operators, which are not used here.
onnx_proto_utils._add_onnxscript_fn = lambda content, custom_operators: content

NAME = "sentence-transformers/all-MiniLM-L6-v2"
FOLDER = MODELS / "embedder"
RUNBOOKS = ROOT / "knowledge" / "runbooks"


class Words(torch.nn.Module):
    """The network without pooling, which services/embeddings.py does itself."""

    def __init__(self, network: torch.nn.Module):
        super().__init__()
        self.network = network

    def forward(self, input_ids, attention_mask, token_type_ids):
        return self.network(
            input_ids=input_ids, attention_mask=attention_mask, token_type_ids=token_type_ids
        ).last_hidden_state


def export(original: SentenceTransformer, folder: Path) -> None:
    network = original[0].auto_model.eval()
    sample = original.tokenize(["one example", "another example that is longer"])
    names = ["input_ids", "attention_mask", "token_type_ids"]
    torch.onnx.export(
        Words(network),
        tuple(sample[name] for name in names),
        str(folder / "model.onnx"),
        input_names=names,
        output_names=["words"],
        dynamic_axes={name: {0: "texts", 1: "tokens"} for name in [*names, "words"]},
        opset_version=17,
        dynamo=False,
    )
    original.tokenizer.backend_tokenizer.save(str(folder / "tokenizer.json"))


def texts() -> list[str]:
    parts = [p for file in RUNBOOKS.glob("*.md") for p in file.read_text("utf-8").split("\n\n")]
    # Short, long, foreign and strange texts must agree too.
    return [*parts, "a", "CPU?", "word " * 600, "सेवा धीमी है", "Größe 😀 \t\n x", "0x7f " * 40]


def difference(original: SentenceTransformer, exported: Embedder, samples: list[str]) -> float:
    ours = np.array(exported.embed(samples))
    theirs = original.encode(samples, normalize_embeddings=True)
    return float(np.abs(ours - theirs).max())


def main() -> None:
    original = SentenceTransformer(NAME, device="cpu", local_files_only=True)
    FOLDER.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=FOLDER.parent) as draft:
        export(original, Path(draft))
        exported = Embedder(Path(draft))
        largest = difference(original, exported, texts())
        if largest > 1e-4:
            raise ValueError(f"the exported model differs by {largest}")
        version = exported.version
        del exported
        FOLDER.mkdir(exist_ok=True)
        for name in FILES:
            shutil.move(Path(draft) / name, FOLDER / name)
    print(json.dumps({"version": version, "largest_difference": largest}))


if __name__ == "__main__":
    main()
