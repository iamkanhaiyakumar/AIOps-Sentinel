"""The colours of the dashboard must be readable in both themes (WCAG 2.2, level AA)."""

import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "apps" / "web"
CSS = (WEB / "app" / "style.css").read_text("utf-8")
TEXT = ["foreground", "muted-foreground", "primary", "success", "warning", "destructive"]
FIXED = r"#[0-9a-fA-F]{3,8}\b(?=['\"])|\b(?:slate|gray|red|green|blue|teal)-\d{2,3}\b"


def tokens(selector):
    block = re.search(re.escape(selector) + r"\{(.*?)\}", CSS, re.DOTALL).group(1)
    found = re.findall(r"--([\w-]+):(\d+) (\d+) (\d+);", block)
    return {name: tuple(map(int, rgb)) for name, *rgb in found}


DARK = tokens(":root")
LIGHT = tokens("[data-theme=light]")


def luminance(rgb):
    parts = [v / 255 for v in rgb]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in parts]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first, second):
    bright, dim = sorted((luminance(first), luminance(second)), reverse=True)
    return (bright + 0.05) / (dim + 0.05)


def test_contrast_formula():
    assert contrast((0, 0, 0), (255, 255, 255)) == pytest.approx(21)


def test_themes_define_the_same_colours():
    assert DARK.keys() == LIGHT.keys()


@pytest.mark.parametrize("theme", [DARK, LIGHT], ids=["dark", "light"])
def test_readable(theme):
    pairs = [(text, back) for text in TEXT for back in ("background", "glow", "card")]
    pairs += [("primary-foreground", "primary"), ("secondary-foreground", "secondary")]
    # Log patterns show quiet text and states on a button.
    pairs += [(text, "secondary") for text in TEXT]
    found = {pair: contrast(theme[pair[0]], theme[pair[1]]) for pair in pairs}
    assert {pair: value for pair, value in found.items() if value < 4.5} == {}
    # Edges of controls and the focus ring need 3 to 1.
    edges = [(edge, back) for edge in ("input", "ring") for back in ("background", "card")]
    found = {pair: contrast(theme[pair[0]], theme[pair[1]]) for pair in edges}
    assert {pair: value for pair, value in found.items() if value < 3} == {}


def test_screens_use_only_the_tokens():
    files = [*WEB.glob("app/**/*.tsx"), *WEB.glob("components/**/*.tsx")]
    assert len(files) > 10
    found = {file.name: re.findall(FIXED, file.read_text("utf-8")) for file in files}
    assert {name: colours for name, colours in found.items() if colours} == {}
