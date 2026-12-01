"""Evidence checks: quoted passages appear in the source; numbers appear in the evidence."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_SPACE = re.compile(r"\s+")
_QUOTES = str.maketrans(
    {"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u2013": "-", "\u2014": "-"}
)


def normalise(text: str) -> str:
    return _SPACE.sub(" ", text.translate(_QUOTES)).strip().casefold()


def quote_found(quote: str, source_text: str) -> bool:
    q = normalise(quote).strip(" .…\"'")
    return len(q) >= 3 and q in normalise(source_text)


_NUMBER = re.compile(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?%?")
# Identifiers are not quantities: UUIDs and long hex digests are removed before reading numbers.
_IDENTIFIER = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
    r"|\b(?=[0-9a-fA-F]*[a-fA-F])(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{16,}\b"
)


def _canon(token: str) -> str | None:
    try:
        value = Decimal(token.replace(",", "").rstrip("%").lstrip("+"))
    except InvalidOperation:
        return None
    text = f"{value.normalize():f}"
    return "0" if text in ("-0", "") else text


def numbers_in(text: str) -> set[str]:
    """Numbers written in a text, canonical: '1,590' and '1590.0' are both '1590'."""
    text = _IDENTIFIER.sub(" ", text)
    return {c for t in _NUMBER.findall(text) if (c := _canon(t)) is not None}


def number_supported(number: str, pool: set[str]) -> bool:
    """True if ``number`` equals a pool value, allowing the pool value to be rounded to the
    number's precision ('33.3' is supported by '33.3333')."""
    if number in pool:
        return True
    target = Decimal(number)
    step = Decimal(1).scaleb(target.as_tuple().exponent)  # type: ignore[arg-type]
    for candidate in pool:
        value = Decimal(candidate)
        if abs(value) < Decimal("1e15") and value.quantize(step, ROUND_HALF_UP) == target:
            return True
    return False


def unsupported_numbers(text: str, evidence_texts: list[str]) -> list[str]:
    pool = set().union(*(numbers_in(t) for t in evidence_texts)) if evidence_texts else set()
    return sorted(n for n in numbers_in(text) if not number_supported(n, pool))
