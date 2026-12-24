"""Reads uploaded files and cuts their text into parts that can be found and quoted."""

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath, PureWindowsPath

FORMATS = {".md": "markdown", ".markdown": "markdown", ".txt": "text", ".pdf": "pdf"}
MAX_TEXT = 500_000
MAX_PAGES = 200
# About 200 words. The embedding model ignores everything after 256 tokens.
PART = 900
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
FENCE = re.compile(r"^\s*(```|~~~)")


class DocumentError(ValueError):
    """The file cannot be used. The message is safe to show."""


@dataclass(frozen=True)
class Part:
    heading: str
    page: int | None
    text: str


def title_of(filename: str) -> tuple[str, str]:
    """The title and format of an uploaded file. Browsers may send a full path."""
    name = PureWindowsPath(PurePosixPath(filename).name).name
    path = PurePosixPath(unicodedata.normalize("NFC", name))
    kind = FORMATS.get(path.suffix.lower())
    if not kind:
        raise DocumentError("Use a Markdown, text or PDF file")
    title = " ".join("".join(c if c.isprintable() else " " for c in path.stem).split())
    if not title or len(title) > 120:
        raise DocumentError("Use a file name of 1 to 120 characters")
    return title, kind


def clean(text: str) -> str:
    """Drop characters that cannot be stored or shown."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.encode("utf-8", "ignore").decode("utf-8")
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) != "Cc")


def read_pdf(content: bytes) -> list[str]:
    from pypdf import PdfReader

    if not content.startswith(b"%PDF-"):
        raise DocumentError("This is not a PDF file")
    try:
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            raise DocumentError("PDF files with a password cannot be read")
        if len(reader.pages) > MAX_PAGES:
            raise DocumentError(f"Use a PDF with at most {MAX_PAGES} pages")
        pages, size = [], 0
        for page in reader.pages:
            pages.append(clean(page.extract_text()))
            size += len(pages[-1])
            if size > MAX_TEXT:
                raise DocumentError("The text is too long")
        return pages
    except DocumentError:
        raise
    except Exception as exc:  # Damaged files fail in many ways inside the library.
        raise DocumentError("The PDF is damaged") from exc


def read(kind: str, content: bytes) -> list[str]:
    """The text of each page. Other formats have a single page."""
    if kind == "pdf":
        pages = read_pdf(content)
    else:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise DocumentError("Save the file as UTF-8 text") from None
        if "\x00" in text:
            raise DocumentError("This is not a text file")
        pages = [clean(text)]
    if not any(page.strip() for page in pages):
        raise DocumentError("The file contains no text")
    if sum(map(len, pages)) > MAX_TEXT:
        raise DocumentError("The text is too long")
    return pages


def sections(text: str, markdown: bool) -> Iterator[tuple[str, str]]:
    """Each part of a text with the headings above it, such as "High CPU > Symptoms"."""
    above: list[tuple[int, str]] = []
    lines: list[str] = []
    fenced = False
    for line in text.split("\n"):
        if markdown and FENCE.match(line):
            fenced = not fenced
        found = HEADING.match(line) if markdown and not fenced else None
        if not found:
            lines.append(line)
            continue
        yield " > ".join(name for _, name in above), "\n".join(lines)
        level, lines = len(found[1]), []
        above = [(at, name) for at, name in above if at < level] + [(level, found[2][:120])]
    yield " > ".join(name for _, name in above), "\n".join(lines)


def cut(text: str, size: int = PART) -> Iterator[str]:
    """Pieces of at most `size` characters, cut at the largest break that fits."""
    text = text.strip()
    while len(text) > size:
        window = text[: size + 1]
        for mark in ("\n\n", "\n", ". ", " "):
            at = window.rfind(mark, size // 3)
            if at > 0:
                at += len(mark.rstrip())
                break
        else:
            at = size
        yield text[:at].strip()
        text = text[at:].strip()
    if text:
        yield text


def split(kind: str, pages: list[str]) -> list[Part]:
    parts = []
    for number, page in enumerate(pages, 1):
        for heading, text in sections(page, kind == "markdown"):
            place = number if kind == "pdf" else None
            parts += [Part(heading[:300], place, piece) for piece in cut(text)]
    if not parts:
        raise DocumentError("The file contains only headings")
    return parts
