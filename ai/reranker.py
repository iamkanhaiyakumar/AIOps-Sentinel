"""Fetch the model that puts search results into their final order.

Run from the project folder: python -m ai.reranker --download
Downloads cross-encoder/ms-marco-MiniLM-L6-v2 (91 MB, Apache 2.0) from Hugging Face into
data/models/reranker. The version is fixed and every file must have the known checksum.
"""

import argparse
import hashlib
import tempfile
from pathlib import Path

import httpx

from ai.datasets import ROOT

FOLDER = ROOT / "data" / "models" / "reranker"
SOURCE = (
    "https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/resolve/"
    "233902d25c440f23af6f7d6e94d2946bac0bee0a/"
)
# Name here, name there, largest acceptable size and checksum.
FILES = (
    (
        "model.onnx",
        "onnx/model.onnx",
        92_000_000,
        "5d3e70fd0c9ff14b9b5169a51e957b7a9c74897afd0a35ce4bd318150c1d4d4a",
    ),
    (
        "tokenizer.json",
        "tokenizer.json",
        1_000_000,
        "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    ),
)


def digest(file: Path) -> str:
    with file.open("rb") as content:
        return hashlib.file_digest(content, "sha256").hexdigest()


def fetch(client: httpx.Client, url: str, target: Path, limit: int, checksum: str) -> None:
    size = 0
    with client.stream("GET", url) as response, target.open("wb") as file:
        response.raise_for_status()
        for block in response.iter_bytes():
            size += len(block)
            if size > limit:
                raise ValueError(f"{target.name} is larger than expected")
            file.write(block)
    if digest(target) != checksum:
        raise ValueError(f"{target.name} has another checksum than expected")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m ai.reranker")
    parser.add_argument("--download", action="store_true")
    wanted = parser.parse_args().download
    FOLDER.mkdir(parents=True, exist_ok=True)
    missing = [f for f in FILES if not (FOLDER / f[0]).exists() or digest(FOLDER / f[0]) != f[3]]
    if missing and not wanted:
        parser.exit(1, "The model is missing. Add --download to fetch 92 MB.\n")
    with (
        httpx.Client(follow_redirects=True, timeout=60) as client,
        tempfile.TemporaryDirectory(dir=FOLDER) as draft,
    ):
        for name, path, limit, checksum in missing:
            fetch(client, SOURCE + path, Path(draft) / name, limit, checksum)
            (Path(draft) / name).replace(FOLDER / name)
    print("The model is complete.")


if __name__ == "__main__":
    main()
