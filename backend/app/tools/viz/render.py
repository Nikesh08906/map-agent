"""Monochrome SVG charts from table rows, in pure Python.

No browser engine and no third-party renderer: the output is a small, deterministic SVG built
from escaped text and numbers, so it is safe to store and display. Series are told apart by
shade and dash pattern rather than colour, matching the black-and-white UI and staying
readable when printed. The same spec is also exported as Vega-Lite for interactive views.
"""

from __future__ import annotations

import math
from typing import Any, Literal
from xml.sax.saxutils import escape, quoteattr

from pydantic import BaseModel, ConfigDict, Field, model_validator

ChartType = Literal["bar", "line", "scatter"]
WIDTH, HEIGHT = 720, 420
MARGIN = {"top": 48, "right": 24, "bottom": 72, "left": 72}
FILLS = ("#111111", "#6b6b6b", "#b5b5b5", "#ffffff")
DASHES = ("", "6 4", "2 3", "10 3 2 3")
MARKERS = ("circle", "square", "triangle", "diamond")
FONT = "Inter, Helvetica, Arial, sans-serif"
MAX_POINTS = {"bar": 60, "line": 2000, "scatter": 5000}


class ChartSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: ChartType
    x: str = Field(min_length=1, max_length=200)
    y: list[str] = Field(min_length=1, max_length=4)
    title: str = Field(default="", max_length=200)
    x_label: str | None = Field(default=None, max_length=100)
    y_label: str | None = Field(default=None, max_length=100)
    sort: Literal["none", "asc", "desc"] = "none"
    horizontal: bool = False  # bar charts only

    @model_validator(mode="after")
    def _check(self) -> ChartSpec:
        if self.type == "scatter" and len(self.y) != 1:
            raise ValueError("a scatter chart takes exactly one y column")
        if self.horizontal and self.type != "bar":
            raise ValueError("only bar charts can be horizontal")
        return self


class ChartError(ValueError):
    pass


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float) and math.isfinite(value):
        return float(value)
    return None


def prepare(spec: ChartSpec, columns: list[str], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Validates columns and returns the points to draw (and to put in the Vega-Lite spec)."""
    missing = [c for c in [spec.x, *spec.y] if c not in columns]
    if missing:
        raise ChartError(f"Unknown column(s): {', '.join(missing)}.")
    limit = MAX_POINTS[spec.type]
    if len(rows) > limit:
        raise ChartError(f"Too many rows for a {spec.type} chart ({len(rows)} > {limit}).")
    points: list[dict[str, Any]] = []
    skipped = 0
    for row in rows:
        ys = [_number(row.get(c)) for c in spec.y]
        x = row.get(spec.x)
        x_value: Any = _number(x) if spec.type == "scatter" else x
        if x_value is None or all(y is None for y in ys):
            skipped += 1
            continue
        points.append({"x": x_value, "ys": ys})
    if not points:
        raise ChartError("No rows have numeric values to plot.")
    if spec.type == "bar" and spec.sort != "none":
        points.sort(key=lambda p: p["ys"][0] or 0.0, reverse=spec.sort == "desc")
    if spec.type == "line" and all(_number(p["x"]) is not None for p in points):
        points.sort(key=lambda p: float(p["x"]))
    return {"points": points, "skipped": skipped}


def nice_ticks(low: float, high: float, count: int = 5) -> list[float]:
    if low == high:
        low, high = (low - 1, high + 1) if low else (0.0, 1.0)
    span = high - low
    raw = span / max(count, 1)
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw)
    start = math.floor(low / step) * step
    ticks: list[float] = []
    value = start
    while len(ticks) < 2 or (ticks[-1] < high and len(ticks) < 25):
        ticks.append(round(value, 10))
        value += step
    return ticks


def fmt(value: float) -> str:
    if abs(value) >= 1e9:
        return f"{value / 1e9:.3g}B"
    if abs(value) >= 1e6:
        return f"{value / 1e6:.3g}M"
    if abs(value) >= 1e4:
        return f"{value / 1e3:.3g}k"
    if value == int(value):
        return f"{int(value):,}"
    return f"{value:.3g}"


def _label(value: Any, limit: int = 18) -> str:
    text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _text(x: float, y: float, text: str, **attrs: Any) -> str:
    extra = "".join(f" {k.replace('_', '-')}={quoteattr(str(v))}" for k, v in attrs.items())
    return f'<text x="{x:.1f}" y="{y:.1f}"{extra}>{escape(text)}</text>'


def _marker(kind: str, x: float, y: float, fill: str) -> str:
    s = 3.5
    style = f'fill="{fill}" stroke="#111111" stroke-width="1"'
    if kind == "square":
        return f'<rect x="{x - s:.1f}" y="{y - s:.1f}" width="{2 * s}" height="{2 * s}" {style}/>'
    if kind == "triangle":
        pts = f"{x:.1f},{y - s - 1:.1f} {x - s - 1:.1f},{y + s:.1f} {x + s + 1:.1f},{y + s:.1f}"
        return f'<polygon points="{pts}" {style}/>'
    if kind == "diamond":
        r = s + 1
        pts = f"{x:.1f},{y - r:.1f} {x + r:.1f},{y:.1f} {x:.1f},{y + r:.1f} {x - r:.1f},{y:.1f}"
        return f'<polygon points="{pts}" {style}/>'
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{s}" {style}/>'


def render_svg(spec: ChartSpec, prepared: dict[str, Any]) -> str:
    points: list[dict[str, Any]] = prepared["points"]
    left, right = MARGIN["left"], WIDTH - MARGIN["right"]
    if spec.type == "bar" and spec.horizontal:  # room for category labels
        longest = max(len(_label(p["x"])) for p in points)
        left = max(left, min(48 + 7 * longest, 180))
    top, bottom = MARGIN["top"], HEIGHT - MARGIN["bottom"]
    values = [y for p in points for y in p["ys"] if y is not None]
    low, high = min(values), max(values)
    if spec.type == "bar":
        low, high = min(low, 0.0), max(high, 0.0)
    ticks = nice_ticks(low, high)
    v_low, v_high = ticks[0], ticks[-1]

    def scale(v: float, a: float, b: float) -> float:
        return a + (v - v_low) / (v_high - v_low) * (b - a)

    out: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'width="{WIDTH}" height="{HEIGHT}" font-family={quoteattr(FONT)} font-size="12" '
        'role="img">',
        f"<title>{escape(spec.title or 'Chart')}</title>",
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>',
    ]
    if spec.title:
        out.append(_text(left, 28, spec.title, font_size=16, font_weight=600, fill="#111111"))

    horizontal = spec.type == "bar" and spec.horizontal
    # value axis grid
    for t in ticks:
        if horizontal:
            gx = scale(t, left, right)
            out.append(
                f'<line x1="{gx:.1f}" y1="{top}" x2="{gx:.1f}" y2="{bottom}" stroke="#e5e5e5"/>'
            )
            out.append(_text(gx, bottom + 18, fmt(t), text_anchor="middle", fill="#444444"))
        else:
            gy = scale(t, bottom, top)
            out.append(
                f'<line x1="{left}" y1="{gy:.1f}" x2="{right}" y2="{gy:.1f}" stroke="#e5e5e5"/>'
            )
            out.append(_text(left - 8, gy + 4, fmt(t), text_anchor="end", fill="#444444"))

    series = len(spec.y)
    if spec.type == "bar":
        n = len(points)
        band = ((bottom - top) if horizontal else (right - left)) / n
        bar = band * 0.8 / series
        zero = scale(0.0, left, right) if horizontal else scale(0.0, bottom, top)
        for i, p in enumerate(points):
            start = (top if horizontal else left) + i * band + band * 0.1
            for s, y in enumerate(p["ys"]):
                if y is None:
                    continue
                edge = scale(y, left, right) if horizontal else scale(y, bottom, top)
                fill = FILLS[s]
                if horizontal:
                    x0, w = min(zero, edge), abs(edge - zero)
                    out.append(
                        f'<rect x="{x0:.1f}" y="{start + s * bar:.1f}" width="{w:.1f}" '
                        f'height="{bar:.1f}" fill="{fill}" stroke="#111111" stroke-width="0.75"/>'
                    )
                else:
                    y0, h = min(zero, edge), abs(edge - zero)
                    out.append(
                        f'<rect x="{start + s * bar:.1f}" y="{y0:.1f}" width="{bar:.1f}" '
                        f'height="{h:.1f}" fill="{fill}" stroke="#111111" stroke-width="0.75"/>'
                    )
            centre = start + band * 0.4
            step = max(1, math.ceil(n / (12 if not horizontal else 30)))
            if i % step == 0:
                if horizontal:
                    out.append(
                        _text(
                            left - 8, centre + 4, _label(p["x"]), text_anchor="end", fill="#222222"
                        )
                    )
                else:
                    out.append(
                        _text(
                            centre,
                            bottom + 16,
                            _label(p["x"], 14),
                            text_anchor="end",
                            fill="#222222",
                            transform=f"rotate(-30 {centre:.1f} {bottom + 16:.1f})",
                        )
                    )
    else:
        numeric_x = spec.type == "scatter" or all(_number(p["x"]) is not None for p in points)
        if numeric_x:
            xs = [float(p["x"]) for p in points]
            x_ticks = nice_ticks(min(xs), max(xs))
            x_low, x_high = x_ticks[0], x_ticks[-1]

            def x_at(i: int) -> float:
                return left + (xs[i] - x_low) / (x_high - x_low) * (right - left)

            for t in x_ticks:
                tx = left + (t - x_low) / (x_high - x_low) * (right - left)
                out.append(_text(tx, bottom + 18, fmt(t), text_anchor="middle", fill="#444444"))
        else:
            n = len(points)

            def x_at(i: int) -> float:
                return left + (i + 0.5) * (right - left) / n

            step = max(1, math.ceil(n / 12))
            for i in range(0, n, step):
                out.append(
                    _text(
                        x_at(i),
                        bottom + 18,
                        _label(points[i]["x"], 12),
                        text_anchor="middle",
                        fill="#444444",
                    )
                )
        for s in range(series):
            coords = [
                (x_at(i), scale(p["ys"][s], bottom, top))
                for i, p in enumerate(points)
                if p["ys"][s] is not None
            ]
            if spec.type == "line" and len(coords) > 1:
                path = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
                dash = f' stroke-dasharray="{DASHES[s]}"' if DASHES[s] else ""
                out.append(
                    f'<polyline points="{path}" fill="none" stroke="#111111" '
                    f'stroke-width="2"{dash}/>'
                )
            if spec.type == "scatter" or len(coords) <= 60:
                out.extend(_marker(MARKERS[s], x, y, FILLS[s]) for x, y in coords)

    out.append(f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#111111"/>')
    out.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{bottom}" stroke="#111111"/>')
    x_title = spec.x_label or spec.x
    y_title = spec.y_label or (spec.y[0] if series == 1 else "")
    if horizontal:
        x_title, y_title = y_title, x_title
    out.append(
        _text((left + right) / 2, HEIGHT - 12, x_title, text_anchor="middle", fill="#111111")
    )
    if y_title:
        cy = (top + bottom) / 2
        out.append(
            _text(
                16,
                cy,
                y_title,
                text_anchor="middle",
                fill="#111111",
                transform=f"rotate(-90 16 {cy:.1f})",
            )
        )
    if series > 1:
        lx = right - 140
        for s, name in enumerate(spec.y):
            ly = top - 30 + s * 16 if series <= 2 else 14 + s * 15
            if spec.type == "bar":
                out.append(
                    f'<rect x="{lx}" y="{ly - 9}" width="12" height="10" fill="{FILLS[s]}" '
                    'stroke="#111111" stroke-width="0.75"/>'
                )
            else:
                dash = f' stroke-dasharray="{DASHES[s]}"' if DASHES[s] else ""
                out.append(
                    f'<line x1="{lx}" y1="{ly - 4}" x2="{lx + 18}" y2="{ly - 4}" stroke="#111111" '
                    f'stroke-width="2"{dash}/>'
                )
            out.append(_text(lx + 24, ly, _label(name, 16), fill="#111111"))
    out.append("</svg>")
    return "\n".join(out)


def vega_lite(spec: ChartSpec, prepared: dict[str, Any]) -> dict[str, Any]:
    """The same chart as a Vega-Lite spec (data inlined), for interactive rendering."""
    values = [
        {"x": p["x"], "series": name, "y": p["ys"][s]}
        for p in prepared["points"]
        for s, name in enumerate(spec.y)
        if p["ys"][s] is not None
    ]
    mark = {"bar": "bar", "line": {"type": "line", "point": True}, "scatter": "point"}[spec.type]
    x_type = (
        "quantitative" if spec.type == "scatter" else "ordinal" if spec.type == "bar" else "nominal"
    )
    x_enc: dict[str, Any] = {"field": "x", "type": x_type, "title": spec.x_label or spec.x}
    if spec.type == "bar":
        x_enc["sort"] = None
    y_enc = {"field": "y", "type": "quantitative", "title": spec.y_label or ", ".join(spec.y)}
    encoding: dict[str, Any] = (
        {"y": {**x_enc}, "x": y_enc} if spec.horizontal else {"x": x_enc, "y": y_enc}
    )
    if len(spec.y) > 1:
        encoding["strokeDash" if spec.type == "line" else "color"] = {
            "field": "series",
            "type": "nominal",
            "title": None,
        }
        if spec.type == "bar":
            encoding["xOffset" if not spec.horizontal else "yOffset"] = {"field": "series"}
    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "title": spec.title or None,
        "data": {"values": values},
        "mark": mark,
        "encoding": encoding,
    }
