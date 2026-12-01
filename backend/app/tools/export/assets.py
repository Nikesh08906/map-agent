from __future__ import annotations

import re
from dataclasses import dataclass

# Our chart renderer emits plain shapes and text. Anything that can load or run something is
# refused, so a corrupted or tampered file in storage can't reach the PDF/DOCX renderers.
_FORBIDDEN = re.compile(
    r"<\s*(script|foreignObject|iframe|image|use|style)\b|\bon\w+\s*=|href\s*=|url\s*\(|<!",
    re.IGNORECASE,
)


class UnsafeAssetError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ChartAsset:
    id: str
    title: str
    svg: str


def check_svg(svg: str) -> str:
    body = svg.lstrip()
    if not body.startswith("<svg") or _FORBIDDEN.search(body):
        raise UnsafeAssetError("Chart file is not a plain SVG drawing.")
    return body
