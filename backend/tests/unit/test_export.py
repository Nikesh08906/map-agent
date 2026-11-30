"""Report exports: escaping, asset checks, CSV safety, and real PDF/DOCX files that open."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from pypdf import PdfReader

from app.tools.export.assets import ChartAsset, UnsafeAssetError, check_svg
from app.tools.export.data import computation_csv, computations_json
from app.tools.export.html import render_report_html
from app.tools.export.render import render_isolated
from app.tools.viz.render import ChartSpec, prepare, render_svg

DOC: dict[str, Any] = {
    "title": "Q3 <Sales> & Returns",
    "verified": True,
    "executive_summary": [{"text": "East led with 5,000 <b>revenue</b>.", "claims": ["C1"]}],
    "sections": [
        {
            "heading": "Regions",
            "paragraphs": [{"text": "Four regions reported.", "claims": ["C1", "C2"]}],
            "charts": ["ch1"],
        }
    ],
    "recommendations": [{"text": "Stock more Widgets.", "claims": ["C2"]}],
    "limitations": ["One duplicate row was removed."],
    "sources": [
        {
            "claim": "C1",
            "text": "sum of revenue by region: East 5,000",
            "confidence": "verified",
            "evidence": [{"kind": "computation", "ref": "abc", "excerpt": "sum of revenue"}],
        }
    ],
}
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def _chart() -> ChartAsset:
    spec = ChartSpec(type="bar", x="region", y=["revenue"], title="Revenue by region")
    rows = [{"region": "East", "revenue": 5000}, {"region": "West", "revenue": 3100}]
    return ChartAsset(
        "ch1", "Revenue by region", render_svg(spec, prepare(spec, ["region", "revenue"], rows))
    )


def test_html_escapes_every_text_and_embeds_the_chart() -> None:
    html = render_report_html(DOC, {"ch1": _chart()}, domain="ECOMMERCE", generated_at=NOW)
    assert "<b>revenue</b>" not in html and "&lt;b&gt;revenue&lt;/b&gt;" in html
    assert "Q3 &lt;Sales&gt; &amp; Returns" in html
    assert html.count("<svg") == 1 and "Revenue by region" in html
    assert "Ecommerce" in html and "Not verified" not in html
    unverified = render_report_html({**DOC, "verified": False}, {}, domain=None, generated_at=NOW)
    assert "did not pass verification" in unverified


@pytest.mark.parametrize(
    "svg",
    [
        "<svg><script>alert(1)</script></svg>",
        "<svg><image href='file:///etc/passwd'/></svg>",
        "<svg><rect onload='x()'/></svg>",
        "<svg><rect style='fill:url(http://evil/)'/></svg>",
        "<!DOCTYPE svg [<!ENTITY x SYSTEM 'file:///etc/passwd'>]><svg>&x;</svg>",
        "<html></html>",
    ],
)
def test_unsafe_svg_is_refused(svg: str) -> None:
    with pytest.raises(UnsafeAssetError):
        check_svg(svg)


def test_our_charts_pass_the_check() -> None:
    assert check_svg(_chart().svg).startswith("<svg")


def test_csv_defuses_formulas_and_keeps_values() -> None:
    comp = {
        "result": {
            "rows": [
                {"product": '=HYPERLINK("http://x")', "revenue": 6700, "note": None},
                {"product": "Gadget", "revenue": 1590.5, "note": "-ok"},
            ]
        }
    }
    data = computation_csv(comp)
    assert data is not None and data.startswith("﻿".encode())
    rows = list(csv.reader(io.StringIO(data.decode().lstrip("﻿"))))
    assert rows == [
        ["product", "revenue", "note"],
        ['\'=HYPERLINK("http://x")', "6700", ""],
        ["Gadget", "1590.5", "'-ok"],
    ]
    assert computation_csv({"result": {"outliers": 3}}) is None


def test_json_export_keeps_digests() -> None:
    body = json.loads(
        computations_json(
            [{"id": "c1", "op": "aggregate", "result": {"rows": []}, "result_sha256": "ab"}],
            result_id="r1",
        )
    )
    assert body["result_id"] == "r1" and body["computations"][0]["result_sha256"] == "ab"


async def test_pdf_renders_in_isolation(tmp_path: Path) -> None:
    pdf = await render_isolated(
        "pdf", DOC, {"ch1": _chart()}, domain="ECOMMERCE", generated_at=NOW, scratch_root=tmp_path
    )
    assert pdf.startswith(b"%PDF-")
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    assert "Q3 <Sales> & Returns" in text
    assert "East led with 5,000 <b>revenue</b>." in text
    assert "Revenue by region" in text and "Sources" in text


async def test_docx_renders_with_chart_picture(tmp_path: Path) -> None:
    data = await render_isolated(
        "docx", DOC, {"ch1": _chart()}, domain=None, generated_at=NOW, scratch_root=tmp_path
    )
    document = Document(io.BytesIO(data))
    text = "\n".join(p.text for p in document.paragraphs)
    assert "Q3 <Sales> & Returns" in text and "Stock more Widgets.[C2]" in text
    assert len(document.inline_shapes) == 1
    assert document.styles["Title"].font.color.rgb == (0, 0, 0)


async def test_pdf_never_fetches_external_resources(tmp_path: Path) -> None:
    # Text that looks like markup stays text; nothing is fetched (the fetcher refuses all).
    doc = {**DOC, "title": "<img src='http://169.254.169.254/'>"}
    pdf = await render_isolated(
        "pdf", doc, {}, domain=None, generated_at=NOW, scratch_root=tmp_path
    )
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
    assert "<img src='http://169.254.169.254/'>" in text
