"""Readable text from HTML with the standard library parser (no scripts run, nothing fetched).

Script, style, template, SVG and form contents are dropped; block elements become line
breaks; whitespace is collapsed. Good enough for citing, not a full readability engine.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

SKIP = frozenset({"script", "style", "noscript", "template", "svg", "iframe", "object", "head"})
BLOCK = frozenset(
    {
        "p", "div", "section", "article", "main", "header", "footer", "aside", "nav", "br",
        "li", "ul", "ol", "table", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre",
        "blockquote", "figcaption", "dt", "dd", "hr",
    }
)  # fmt: skip
VOID = frozenset({"br", "hr", "img", "meta", "link", "input", "source", "wbr", "area", "base"})
_SPACES = re.compile("[ \\t\\r\\f\\v\\u00a0]+")
_BLANKS = re.compile(r"\n\s*\n+")


class _Extractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        elif tag in SKIP and tag not in VOID:
            self._skip_depth += 1
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in SKIP and self._skip_depth:
            self._skip_depth -= 1
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        elif not self._skip_depth:
            self.parts.append(data)


def normalise_text(text: str) -> str:
    lines = (_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    return _BLANKS.sub("\n\n", "\n".join(lines)).strip()


def html_to_text(html: str) -> tuple[str | None, str]:
    """Returns (title, text)."""
    parser = _Extractor()
    parser.feed(html)
    parser.close()
    title = normalise_text("".join(parser.title_parts)) or None
    return title, normalise_text("".join(parser.parts))
