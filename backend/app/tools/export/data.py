"""Computed tables as CSV and JSON, exactly as recorded (no re-computation, no rounding)."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

# Spreadsheet apps run cells that start with these as formulas ("CSV injection").
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _cell(value: Any) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    if isinstance(value, str) and text.startswith(_FORMULA_START):
        return "'" + text
    return text


def table_rows(computation: dict[str, Any]) -> list[dict[str, Any]] | None:
    rows = computation.get("result", {}).get("rows")
    if isinstance(rows, list) and all(isinstance(r, dict) for r in rows):
        return rows
    return None


def computation_csv(computation: dict[str, Any]) -> bytes | None:
    rows = table_rows(computation)
    if not rows:
        return None
    columns = list(dict.fromkeys(k for row in rows for k in row))
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([_cell(c) for c in columns])
    for row in rows:
        writer.writerow([_cell(row.get(c)) for c in columns])
    return ("﻿" + out.getvalue()).encode()  # BOM: Excel opens UTF-8 correctly


def computations_json(computations: list[dict[str, Any]], *, result_id: str) -> bytes:
    payload = {
        "result_id": result_id,
        "computations": [
            {k: c.get(k) for k in ("id", "op", "description", "spec", "result", "result_sha256")}
            for c in computations
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False, default=str).encode()
