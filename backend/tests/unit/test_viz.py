"""The SVG chart renderer: validation, escaping, scales and the Vega-Lite export."""

from __future__ import annotations

from typing import Any

import pytest
from defusedxml.ElementTree import fromstring
from pydantic import ValidationError

from app.tools.viz.render import ChartError, ChartSpec, nice_ticks, prepare, render_svg, vega_lite

COLUMNS = ["region", "rev", "cost"]
ROWS: list[dict[str, Any]] = [
    {"region": "East", "rev": 5000, "cost": 3100},
    {"region": "<script>alert(1)</script>", "rev": 1590, "cost": None},
    {"region": "North", "rev": None, "cost": None},  # nothing to plot
    {"region": "West", "rev": 4200.5, "cost": True},  # booleans are not numbers
]


def test_spec_rules() -> None:
    with pytest.raises(ValidationError):
        ChartSpec(type="scatter", x="a", y=["b", "c"])
    with pytest.raises(ValidationError):
        ChartSpec(type="line", x="a", y=["b"], horizontal=True)
    with pytest.raises(ValidationError):
        ChartSpec.model_validate({"type": "pie", "x": "a", "y": ["b"]})


def test_prepare_checks_columns_and_skips_empty_rows() -> None:
    spec = ChartSpec(type="bar", x="region", y=["rev", "cost"], sort="desc")
    with pytest.raises(ChartError, match="Unknown column"):
        prepare(spec.model_copy(update={"x": "nope"}), COLUMNS, ROWS)
    prepared = prepare(spec, COLUMNS, ROWS)
    assert prepared["skipped"] == 1
    assert prepared["points"][0]["x"] == "East"
    assert prepared["points"][1]["ys"] == [4200.5, None]
    with pytest.raises(ChartError, match="Too many rows"):
        prepare(spec, COLUMNS, [{"region": str(i), "rev": i, "cost": i} for i in range(61)])


@pytest.mark.parametrize("kind", ["bar", "line", "scatter"])
def test_svg_is_valid_and_escaped(kind: str) -> None:
    spec = ChartSpec(
        type=kind,
        x="cost" if kind == "scatter" else "region",
        y=["rev"] if kind == "scatter" else ["rev", "cost"],
        title='Revenue & "cost"',
    )
    rows = [{**r, "cost": r["cost"] if r["cost"] is not True else 1} for r in ROWS]
    svg = render_svg(spec, prepare(spec, COLUMNS, rows))
    root = fromstring(svg)  # well-formed XML
    assert root.tag.endswith("svg")
    assert "<script" not in svg
    assert "&lt;script&gt;" in svg or kind == "scatter"
    assert '<title>Revenue &amp; "cost"</title>' in svg


def test_horizontal_bars_and_vega_lite() -> None:
    spec = ChartSpec(type="bar", x="region", y=["rev"], horizontal=True, title="Rev")
    prepared = prepare(spec, COLUMNS, ROWS)
    fromstring(render_svg(spec, prepared))
    vl = vega_lite(spec, prepared)
    assert vl["mark"] == "bar"
    assert vl["encoding"]["y"]["field"] == "x"  # categories on the vertical axis
    assert len(vl["data"]["values"]) == 3


def test_nice_ticks_cover_the_range() -> None:
    ticks = nice_ticks(-300, 3100)
    assert ticks[0] <= -300 and ticks[-1] >= 3100
    assert len(ticks) <= 10
    assert nice_ticks(5, 5)[0] < 5 < nice_ticks(5, 5)[-1]
    flat = nice_ticks(0, 0)
    assert flat[0] <= 0 and flat[-1] >= 1
