"""Subprocess entry point: ``python -I -m app.tools.data.runner REQUEST.json RESPONSE.json``.

Runs one data operation under the limits applied by ``app.tools.isolation``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

from app.tools.data import ops
from app.tools.data.specs import AggregateSpec, AnomalySpec, CleanSpec, QuerySpec, RankSpec


def _parquet_safe(df: pd.DataFrame) -> pd.DataFrame:
    """pyarrow refuses object columns that mix types (common in spreadsheets): store as text."""
    out = df.copy()
    for col in out.columns:
        if out[col].dtype == object:
            types = {type(v) for v in out[col].dropna()}
            if len(types) > 1:
                out[col] = out[col].map(lambda v: None if pd.isna(v) else str(v))
    return out


def _table(df: pd.DataFrame) -> dict[str, Any]:
    return {"columns": [str(c) for c in df.columns], "rows": ops.records(df)}


def _output(path: Path | None) -> Path:
    if path is None:
        raise ops.DataOpError("bad_request", "This operation needs an output path.")
    return path


def run(request: dict[str, Any]) -> dict[str, Any]:
    op = request["op"]
    spec = request.get("spec") or {}
    source = Path(request["input"])
    output = Path(request["output"]) if request.get("output") else None
    if op == "load":
        loaded = ops.load_tabular(source, request["file_type"], spec.get("sheet"), spec["max_rows"])
        df = loaded["df"]
        _parquet_safe(df).to_parquet(_output(output), index=False)
        return {
            "sheet": loaded["sheet"],
            "sheets": loaded["sheets"],
            "truncated": loaded["truncated"],
            "profile": ops.profile(df),
        }
    df = pd.read_parquet(source)
    if op == "profile":
        return ops.profile(df)
    if op == "clean":
        cleaned, changes = ops.clean(df, CleanSpec.model_validate(spec))
        _parquet_safe(cleaned).to_parquet(_output(output), index=False)
        return {"changes": changes, "profile": ops.profile(cleaned)}
    if op == "aggregate":
        return _table(ops.aggregate(df, AggregateSpec.model_validate(spec)))
    if op == "rank":
        return _table(ops.rank(df, RankSpec.model_validate(spec)))
    if op == "query":
        return _table(ops.query(df, QuerySpec.model_validate(spec)))
    if op == "anomalies":
        return ops.anomalies(df, AnomalySpec.model_validate(spec))
    raise ops.DataOpError("unknown_op", f"Unknown operation {op!r}.")


def main(argv: list[str]) -> int:
    request_path, response_path = argv
    out = Path(response_path)
    try:
        result = run(json.loads(Path(request_path).read_text(encoding="utf-8")))
        payload: dict[str, Any] = {"ok": True, "result": result}
    except ops.DataOpError as exc:
        payload = {"ok": False, "code": exc.code, "message": exc.message}
    except MemoryError:
        payload = {"ok": False, "code": "too_large", "message": "Not enough memory for this data."}
    except (ValueError, KeyError, TypeError) as exc:
        payload = {"ok": False, "code": "invalid_data", "message": str(exc)[:500]}
    except Exception as exc:  # e.g. pyarrow errors: report, don't crash without an answer
        payload = {
            "ok": False,
            "code": "failed",
            "message": f"The data operation failed ({type(exc).__name__}).",
        }
    out.write_text(json.dumps(payload), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
