import pytest
from document_example import pdf

from services.document_text import MAX_TEXT, PART, DocumentError, cut, read, split, title_of
from services.documents import RUNBOOKS


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("high-cpu.md", ("high-cpu", "markdown")),
        ("C:\\Users\\me\\Plan B.TXT", ("Plan B", "text")),
        ("../../etc/notes.markdown", ("notes", "markdown")),
        ("a\tb\n c.pdf", ("a b c", "pdf")),
        ("सेवा.md", ("सेवा", "markdown")),
    ],
)
def test_titles(name, expected):
    assert title_of(name) == expected


@pytest.mark.parametrize("name", ["", "x", "x.exe", ".md", "/", "\u200b.txt", "a" * 121 + ".md"])
def test_unusable_names(name):
    with pytest.raises(DocumentError):
        title_of(name)


def test_markdown_parts_know_their_headings():
    text = "Intro\n# CPU\n## Fix\nStop it.\n```\n# not a heading\n```\n"
    text += "## Check ##\nLook.\n# Disk\nFull."
    found = [(p.heading, p.text) for p in split("markdown", read("markdown", text.encode()))]
    assert found == [
        ("", "Intro"),
        ("CPU > Fix", "Stop it.\n```\n# not a heading\n```"),
        ("CPU > Check", "Look."),
        ("Disk", "Full."),
    ]
    assert split("text", ["# plain"])[0].text == "# plain"


def test_long_text_is_cut_without_losing_a_word():
    words = [f"word{i}" + ("." if i % 9 == 0 else "") for i in range(3000)]
    parts = list(cut(" ".join(words)))
    assert all(0 < len(p) <= PART for p in parts)
    assert " ".join(parts).split() == words
    # Even without any break.
    assert "".join(cut("x" * 5000)) == "x" * 5000


def test_text_is_cleaned():
    assert read("text", b"\xef\xbb\xbfa\r\nb\x07c\td") == ["a\nbc\td"]


@pytest.mark.parametrize(
    ("kind", "content"),
    [
        ("text", b""),
        ("text", b" \n\t "),
        ("text", b"\xff\xfe\x00"),
        ("markdown", b"a\x00b"),
        ("text", b"x" * (MAX_TEXT + 1)),
        ("pdf", b"plain text"),
        ("pdf", b"%PDF-1.4 broken"),
        ("pdf", b""),
    ],
    ids=range(8),
)
def test_unusable_files(kind, content):
    with pytest.raises(DocumentError):
        read(kind, content)


def test_only_headings_are_not_enough():
    with pytest.raises(DocumentError):
        split("markdown", ["# One\n## Two"])


def test_pdf_parts_know_their_page():
    pages = read("pdf", pdf("Restart the gateway", "Then check the queue"))
    parts = split("pdf", pages)
    assert [(p.page, p.text) for p in parts] == [
        (1, "Restart the gateway"),
        (2, "Then check the queue"),
    ]
    with pytest.raises(DocumentError, match="no text"):
        read("pdf", pdf(""))


def test_starter_runbooks_are_usable():
    files = sorted(RUNBOOKS.glob("*.md"))
    assert len(files) == 8
    for file in files:
        parts = split("markdown", read("markdown", file.read_bytes()))
        assert len(parts) >= 5 and all(p.heading for p in parts)
