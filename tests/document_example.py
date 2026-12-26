"""Small documents, and a stand-in for the embedding model."""

import math
import re
import zlib


def pdf(*pages: str) -> bytes:
    """A minimal PDF with one line of text on each page."""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 700 Td ({text}) Tj ET"
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>"
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    content, places = b"%PDF-1.4\n", []
    for number, value in enumerate(objects, 1):
        places.append(len(content))
        content += f"{number} 0 obj\n{value}\nendobj\n".encode()
    start = len(content)
    content += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    content += b"".join(f"{place:010} 00000 n \n".encode() for place in places)
    size = len(objects) + 1
    content += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF".encode()
    return content


class WordReranker:
    """Judges a passage by the share of the question's words it contains."""

    def score(self, question, passages):
        wanted = set(re.findall(r"\w+", question.lower()))
        return [len(wanted & set(re.findall(r"\w+", p.lower()))) / len(wanted) for p in passages]


class WordEmbedder:
    """Texts that share words get similar vectors. Fast, and needs no model file."""

    def __init__(self, version: str = "words-1"):
        self.version = version
        self.embedded = 0

    def embed(self, texts):
        found = []
        for text in texts:
            vector = [1e-6] * 384
            for word in re.findall(r"\w+", text.lower()):
                vector[zlib.crc32(word.encode()) % 384] += 1.0
            length = math.sqrt(sum(v * v for v in vector))
            found.append([v / length for v in vector])
        self.embedded += len(texts)
        return found
