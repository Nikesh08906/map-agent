"""Checking that a quoted passage really appears in the source text."""

from __future__ import annotations

import re

_SPACE = re.compile(r"\s+")
_QUOTES = str.maketrans(
    {"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u2013": "-", "\u2014": "-"}
)


def normalise(text: str) -> str:
    return _SPACE.sub(" ", text.translate(_QUOTES)).strip().casefold()


def quote_found(quote: str, source_text: str) -> bool:
    q = normalise(quote).strip(" .…\"'")
    return len(q) >= 3 and q in normalise(source_text)
