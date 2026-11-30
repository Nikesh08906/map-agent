"""The report as one self-contained, strictly monochrome HTML page (the PDF source)."""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Any

from app.tools.export.assets import ChartAsset, check_svg

CSS = """
@page { size: A4; margin: 22mm 20mm 24mm;
  @bottom-center { content: counter(page) " / " counter(pages); font-size: 8pt; } }
* { color: #000; background: transparent; }
body { font-family: "Inter", "DejaVu Sans", sans-serif; font-size: 10.5pt; line-height: 1.5; }
header { border-bottom: 1.5pt solid #000; margin-bottom: 14pt; padding-bottom: 8pt; }
h1 { font-size: 20pt; margin: 0 0 4pt; }
.meta { font-size: 8.5pt; }
.banner { border: 1.5pt solid #000; padding: 6pt 8pt; font-weight: 700; margin: 10pt 0; }
h2 { font-size: 13pt; margin: 18pt 0 6pt; border-bottom: 0.5pt solid #000; }
p { margin: 0 0 7pt; }
sup { font-size: 7pt; }
figure { margin: 10pt 0 14pt; page-break-inside: avoid; }
figure svg { width: 100%; height: auto; }
figcaption { font-size: 8.5pt; font-style: italic; }
ul { margin: 0 0 8pt 14pt; padding: 0; }
.sources li { font-size: 8.5pt; margin-bottom: 3pt; }
.ref { font-family: "DejaVu Sans Mono", monospace; font-size: 7.5pt; }
"""


def _e(text: Any) -> str:
    return escape(str(text), quote=True)


def _cite(claims: list[str]) -> str:
    return "".join(f'<sup><a href="#src-{_e(c)}">[{_e(c)}]</a></sup>' for c in claims)


def _paragraph(p: dict[str, Any]) -> str:
    return f"<p>{_e(p.get('text', ''))}{_cite(p.get('claims', []))}</p>"


def render_report_html(
    doc: dict[str, Any],
    charts: dict[str, ChartAsset],
    *,
    domain: str | None,
    generated_at: datetime,
) -> str:
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        f"<title>{_e(doc.get('title', 'Report'))}</title><style>{CSS}</style></head><body>",
        "<header>",
        f"<h1>{_e(doc.get('title', 'Report'))}</h1>",
        "<div class='meta'>"
        + " · ".join(
            x
            for x in (
                _e(domain.replace("_", " ").title()) if domain else "",
                f"Generated {_e(generated_at.strftime('%Y-%m-%d %H:%M UTC'))}",
                "Verified" if doc.get("verified") else "Not verified",
            )
            if x
        )
        + "</div></header>",
    ]
    if not doc.get("verified"):
        parts.append(
            "<div class='banner'>Not verified. These results did not pass verification.</div>"
        )
    parts.append("<h2>Summary</h2>")
    parts += [_paragraph(p) for p in doc.get("executive_summary", [])]
    for section in doc.get("sections", []):
        parts.append(f"<h2>{_e(section.get('heading', ''))}</h2>")
        parts += [_paragraph(p) for p in section.get("paragraphs", [])]
        for chart_id in section.get("charts", []):
            chart = charts.get(str(chart_id))
            if chart is None:
                continue
            parts.append(
                f"<figure>{check_svg(chart.svg)}"
                f"<figcaption>{_e(chart.title or 'Chart')}</figcaption></figure>"
            )
    if doc.get("recommendations"):
        parts.append("<h2>Recommendations</h2><ul>")
        parts += [f"<li>{_paragraph(p)}</li>" for p in doc["recommendations"]]
        parts.append("</ul>")
    if doc.get("limitations"):
        parts.append("<h2>Limitations</h2><ul>")
        parts += [f"<li>{_e(x)}</li>" for x in doc["limitations"]]
        parts.append("</ul>")
    if doc.get("sources"):
        parts.append("<h2>Sources</h2><ol class='sources'>")
        for src in doc["sources"]:
            evidence = "; ".join(
                f"{_e(ev.get('kind', ''))} <span class='ref'>{_e(ev.get('ref', ''))}</span>"
                + (f" “{_e(str(ev['excerpt'])[:200])}”" if ev.get("excerpt") else "")
                for ev in src.get("evidence", [])
            )
            parts.append(
                f"<li id='src-{_e(src.get('claim', ''))}'><strong>[{_e(src.get('claim', ''))}]"
                f"</strong> {_e(src.get('text', ''))} ({_e(src.get('confidence', ''))})"
                + (f". Evidence: {evidence}" if evidence else "")
                + "</li>"
            )
        parts.append("</ol>")
    parts.append("</body></html>")
    return "".join(parts)
