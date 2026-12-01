"""The report as a Word document. Charts are converted from our SVG to PNG first."""

from __future__ import annotations

import io
from typing import Any

import cairosvg
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor

from app.tools.export.assets import ChartAsset, check_svg

BLACK = RGBColor(0, 0, 0)


def svg_to_png(svg: str, *, width_px: int = 1600) -> bytes:
    # unsafe=False (the default) refuses external files and XML entities.
    png: bytes = cairosvg.svg2png(
        bytestring=check_svg(svg).encode(), output_width=width_px, unsafe=False
    )
    return png


def _monochrome(document: Any) -> None:
    for name in ("Normal", "Title", "Heading 1", "Heading 2", "List Bullet", "List Number"):
        style = document.styles[name]
        style.font.color.rgb = BLACK
        style.font.name = "Arial"
    document.styles["Normal"].font.size = Pt(10.5)


def _paragraph(document: Any, p: dict[str, Any], style: str | None = None) -> None:
    para = document.add_paragraph(style=style)
    para.add_run(str(p.get("text", "")))
    for claim in p.get("claims", []):
        run = para.add_run(f"[{claim}]")
        run.font.superscript = True


def build_docx(doc: dict[str, Any], charts: dict[str, ChartAsset], *, meta_line: str) -> bytes:
    document = Document()
    _monochrome(document)
    document.core_properties.title = str(doc.get("title", "Report"))[:255]
    document.add_heading(str(doc.get("title", "Report")), level=0)
    meta = document.add_paragraph(meta_line)
    meta.runs[0].font.size = Pt(8.5)
    if not doc.get("verified"):
        warn = document.add_paragraph()
        run = warn.add_run("Not verified. These results did not pass verification.")
        run.bold = True
    document.add_heading("Summary", level=1)
    for p in doc.get("executive_summary", []):
        _paragraph(document, p)
    for section in doc.get("sections", []):
        document.add_heading(str(section.get("heading", "")), level=1)
        for p in section.get("paragraphs", []):
            _paragraph(document, p)
        for chart_id in section.get("charts", []):
            chart = charts.get(str(chart_id))
            if chart is None:
                continue
            document.add_picture(io.BytesIO(svg_to_png(chart.svg)), width=Inches(6.2))
            caption = document.add_paragraph(chart.title or "Chart")
            caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
            caption.runs[0].italic = True
            caption.runs[0].font.size = Pt(8.5)
    if doc.get("recommendations"):
        document.add_heading("Recommendations", level=1)
        for p in doc["recommendations"]:
            _paragraph(document, p, style="List Bullet")
    if doc.get("limitations"):
        document.add_heading("Limitations", level=1)
        for item in doc["limitations"]:
            document.add_paragraph(str(item), style="List Bullet")
    if doc.get("sources"):
        document.add_heading("Sources", level=1)
        for src in doc["sources"]:
            para = document.add_paragraph()
            para.add_run(f"[{src.get('claim', '')}] ").bold = True
            para.add_run(f"{src.get('text', '')} ({src.get('confidence', '')})")
            for ev in src.get("evidence", []):
                ref = para.add_run(f" {ev.get('kind', '')}: {ev.get('ref', '')}")
                ref.font.size = Pt(7.5)
            for run in para.runs:
                run.font.size = run.font.size or Pt(8.5)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()
