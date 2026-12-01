"""Pure dataframe operations. Run inside the isolated data runner, never in the worker."""

from __future__ import annotations

import csv
import io
import json
import math
import operator
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from app.tools.data.specs import (
    AggregateSpec,
    AnomalySpec,
    CleanSpec,
    Filter,
    Metric,
    QuerySpec,
    RankSpec,
)

COMPARISONS = {
    "eq": operator.eq,
    "ne": operator.ne,
    "gt": operator.gt,
    "ge": operator.ge,
    "lt": operator.lt,
    "le": operator.le,
}
MAX_CELL_CHARS = 200
SAMPLE_ROWS = 5
TOP_VALUES = 5


class DataOpError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# --- JSON-safe values -----------------------------------------------------------------------


def to_json_value(value: Any) -> Any:
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        f = float(value)
        return None if math.isnan(f) or math.isinf(f) else round(f, 10)
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    if isinstance(value, pd.Timedelta):
        return str(value)
    if isinstance(value, str):
        return value if len(value) <= MAX_CELL_CHARS else value[:MAX_CELL_CHARS] + "…"
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)[:MAX_CELL_CHARS]


def records(df: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {str(k): to_json_value(v) for k, v in row.items()} for row in df.to_dict(orient="records")
    ]


# --- loading --------------------------------------------------------------------------------


def _dedupe_columns(columns: list[Any]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for i, col in enumerate(columns):
        name = str(col).strip() if col is not None and str(col).strip() else f"column_{i + 1}"
        if name.startswith("Unnamed: "):
            name = f"column_{i + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        out.append(name[:200])
    return out


def load_tabular(path: Path, file_type: str, sheet: str | None, max_rows: int) -> dict[str, Any]:
    sheets: list[str] = []
    if file_type == "CSV":
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
        sep = _delimiter(text)
        df = pd.read_csv(io.StringIO(text), sep=sep, nrows=max_rows + 1, dtype=str)
        df = _infer(df, decimal_comma=sep == ";")
    elif file_type == "XLSX":
        book = pd.ExcelFile(path, engine="openpyxl")
        sheets = [str(s) for s in book.sheet_names]
        if not sheets:
            raise DataOpError("empty", "The workbook has no sheets.")
        chosen = sheet if sheet is not None else sheets[0]
        if chosen not in sheets:
            raise DataOpError("unknown_sheet", f"Sheet {chosen!r} not found.")
        sheet = chosen
        df = pd.read_excel(book, sheet_name=chosen, nrows=max_rows + 1)
    elif file_type == "JSON":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            # Common shapes: {"data": [...]} or {"items": [...]}.
            lists = [v for v in data.values() if isinstance(v, list)]
            data = lists[0] if len(lists) == 1 else [data]
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise DataOpError("not_tabular", "JSON must be a list of objects to load as a table.")
        df = pd.json_normalize(data[: max_rows + 1], max_level=1)
    else:
        raise DataOpError("not_tabular", f"{file_type} files can't be loaded as a table.")
    truncated = len(df) > max_rows
    if truncated:
        df = df.iloc[:max_rows]
    df.columns = pd.Index(_dedupe_columns(list(df.columns)))
    df = df.dropna(axis=0, how="all")
    return {"df": df, "sheet": sheet, "sheets": sheets, "truncated": truncated}


def _delimiter(text: str) -> str:
    """Sniff the delimiter from the start of the file (the C parser can't sniff)."""
    sample = text[:65536]
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


THOUSANDS = r"^[-+]?\d{1,3}(,\d{3})+(\.\d+)?$"
DECIMAL_COMMA = r"^[-+]?\d+,\d+$"


def _infer(df: pd.DataFrame, *, decimal_comma: bool = False) -> pd.DataFrame:
    """CSV is read as text first; convert columns whose every value is cleanly numeric.
    "1,234.5" is a thousands separator; with ';' as delimiter, "1,5" is a decimal comma."""
    for col in df.columns:
        stripped = df[col].str.strip().replace("", None)
        values = stripped.dropna()
        if values.empty:
            continue
        normalised = values
        if decimal_comma and values.str.match(DECIMAL_COMMA).any():
            normalised = values.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
        elif values.str.match(THOUSANDS).any():
            normalised = values.where(
                ~values.str.match(THOUSANDS), values.str.replace(",", "", regex=False)
            )
        numeric = pd.to_numeric(normalised, errors="coerce")
        if numeric.notna().all():
            converted = pd.Series(np.nan, index=df.index, dtype="float64")
            converted[values.index] = numeric
            if (converted.dropna() % 1 == 0).all() and converted.notna().all():
                df[col] = converted.astype("int64")
            else:
                df[col] = converted
    return df


# --- profile --------------------------------------------------------------------------------


def _kind(series: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(series):
        return "boolean"
    if pd.api.types.is_numeric_dtype(series):
        return "numeric"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "datetime"
    return "text"


def profile(df: pd.DataFrame) -> dict[str, Any]:
    columns = []
    for col in df.columns:
        s = df[col]
        kind = _kind(s)
        info: dict[str, Any] = {
            "name": str(col),
            "dtype": str(s.dtype),
            "kind": kind,
            "non_null": int(s.notna().sum()),
            "nulls": int(s.isna().sum()),
            "distinct": int(s.nunique(dropna=True)),
        }
        if kind == "numeric" and s.notna().any():
            desc = s.astype("float64").describe()
            info.update(
                {
                    "min": to_json_value(desc["min"]),
                    "max": to_json_value(desc["max"]),
                    "mean": to_json_value(desc["mean"]),
                    "median": to_json_value(s.median()),
                    "std": to_json_value(desc["std"]),
                    "q1": to_json_value(desc["25%"]),
                    "q3": to_json_value(desc["75%"]),
                    "sum": to_json_value(s.sum()),
                }
            )
        elif kind == "datetime" and s.notna().any():
            info.update({"min": to_json_value(s.min()), "max": to_json_value(s.max())})
        if kind in ("text", "boolean"):
            top = s.value_counts(dropna=True).head(TOP_VALUES)
            info["top_values"] = [
                {"value": to_json_value(v), "count": int(c)} for v, c in top.items()
            ]
        columns.append(info)
    return {
        "row_count": len(df),
        "column_count": len(df.columns),
        "duplicate_rows": int(df.duplicated().sum()),
        "columns": columns,
        "sample_rows": records(df.head(SAMPLE_ROWS)),
    }


# --- operations -----------------------------------------------------------------------------


def _require(df: pd.DataFrame, columns: list[str] | tuple[str, ...]) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise DataOpError(
            "unknown_column",
            f"Unknown column(s): {', '.join(missing)}. "
            f"Available: {', '.join(map(str, df.columns))}",
        )


def _numeric(df: pd.DataFrame, column: str) -> pd.Series:
    if not pd.api.types.is_numeric_dtype(df[column]):
        raise DataOpError("not_numeric", f"Column {column!r} is not numeric.")
    return df[column]


def apply_filters(df: pd.DataFrame, filters: list[Filter]) -> pd.DataFrame:
    _require(df, [f.column for f in filters])
    mask = pd.Series(True, index=df.index)
    for f in filters:
        s = df[f.column]
        if f.op == "isnull":
            mask &= s.isna()
        elif f.op == "notnull":
            mask &= s.notna()
        elif f.op == "in":
            mask &= s.isin(f.value if isinstance(f.value, list) else [f.value])
        elif f.op == "contains":
            mask &= s.astype(str).str.contains(str(f.value), case=False, regex=False, na=False)
        else:
            value: Any = f.value
            if pd.api.types.is_datetime64_any_dtype(s) and isinstance(value, str):
                value = pd.Timestamp(value)
            try:
                result = COMPARISONS[f.op](s, value)
            except TypeError as exc:
                raise DataOpError(
                    "bad_filter", f"Can't compare column {f.column!r} with {value!r}."
                ) from exc
            mask &= result.fillna(False).astype(bool)
    return df[mask]


def clean(df: pd.DataFrame, spec: CleanSpec) -> tuple[pd.DataFrame, list[str]]:
    _require(
        df,
        [
            *spec.drop_columns,
            *spec.coerce_numeric,
            *spec.parse_dates,
            *spec.drop_rows_missing,
            *spec.fill_missing,
        ],
    )
    changes: list[str] = []
    out = df.copy()
    if spec.drop_columns:
        out = out.drop(columns=spec.drop_columns)
        changes.append(f"Dropped columns: {', '.join(spec.drop_columns)}.")
    if spec.trim_whitespace:
        trimmed = 0
        for col in out.columns:
            if out[col].dtype == object or pd.api.types.is_string_dtype(out[col]):
                before = out[col]
                after = before.where(before.isna(), before.astype(str).str.strip())
                after = after.replace("", None)
                trimmed += int((before.fillna("\0") != after.fillna("\0")).sum())
                out[col] = after
        if trimmed:
            changes.append(f"Trimmed whitespace or blanked empty text in {trimmed} cells.")
    for col in spec.coerce_numeric:
        before_nulls = int(out[col].isna().sum())
        text = out[col].astype(str).str.replace(r"[,\s$€£%]", "", regex=True)
        out[col] = pd.to_numeric(text.where(out[col].notna()), errors="coerce")
        lost = int(out[col].isna().sum()) - before_nulls
        changes.append(
            f"Converted {col!r} to numbers"
            + (f"; {lost} values could not be converted and are now missing." if lost else ".")
        )
    for col in spec.parse_dates:
        before_nulls = int(out[col].isna().sum())
        out[col] = pd.to_datetime(out[col], errors="coerce", format="mixed")
        lost = int(out[col].isna().sum()) - before_nulls
        changes.append(
            f"Parsed {col!r} as dates"
            + (f"; {lost} values could not be parsed and are now missing." if lost else ".")
        )
    for col, rule in spec.fill_missing.items():
        missing = int(out[col].isna().sum())
        if not missing:
            continue
        fill: Any
        if rule.strategy in ("mean", "median"):
            series = _numeric(out, col)
            fill = series.mean() if rule.strategy == "mean" else series.median()
        elif rule.strategy == "mode":
            modes = out[col].mode(dropna=True)
            if modes.empty:
                continue
            fill = modes.iloc[0]
        elif rule.strategy == "zero":
            fill = 0
        else:
            fill = rule.value
        out[col] = out[col].fillna(fill)
        changes.append(
            f"Filled {missing} missing values in {col!r} with {rule.strategy} "
            f"({to_json_value(fill)})."
        )
    if spec.drop_rows_missing:
        rows_before = len(out)
        out = out.dropna(subset=spec.drop_rows_missing)
        if rows_before - len(out):
            changes.append(
                f"Dropped {rows_before - len(out)} rows missing "
                f"{', '.join(spec.drop_rows_missing)}."
            )
    if spec.drop_duplicates:
        rows_before = len(out)
        out = out.drop_duplicates()
        if rows_before - len(out):
            changes.append(f"Removed {rows_before - len(out)} duplicate rows.")
    return out.reset_index(drop=True), changes


def aggregate(df: pd.DataFrame, spec: AggregateSpec) -> pd.DataFrame:
    _require(df, [*spec.group_by, *(m.column for m in spec.metrics)])
    data = apply_filters(df, spec.filters)
    for m in spec.metrics:
        if m.fn not in ("count", "nunique"):
            _numeric(data, m.column)
    names = [m.output_name for m in spec.metrics]
    if len(set(names)) != len(names):
        raise DataOpError("duplicate_metric", "The same metric is requested twice.")
    if spec.group_by:
        grouped = data.groupby(spec.group_by, dropna=False, sort=False)
        result = pd.DataFrame(
            {m.output_name: grouped[m.column].agg(m.fn) for m in spec.metrics}
        ).reset_index()
    else:
        result = pd.DataFrame([{m.output_name: data[m.column].agg(m.fn) for m in spec.metrics}])
    sort_by = spec.sort_by or (names[0] if spec.group_by else None)
    if sort_by is not None:
        if sort_by not in result.columns:
            raise DataOpError("unknown_column", f"Can't sort by {sort_by!r}.")
        result = result.sort_values(
            sort_by, ascending=not spec.descending, kind="mergesort", na_position="last"
        )
    return result.head(spec.limit).reset_index(drop=True)


def rank(df: pd.DataFrame, spec: RankSpec) -> pd.DataFrame:
    if spec.group_by:
        return aggregate(
            df,
            AggregateSpec(
                group_by=[spec.group_by],
                metrics=[Metric(column=spec.column, fn=spec.fn)],
                filters=spec.filters,
                sort_by=f"{spec.fn}_{spec.column}",
                descending=not spec.ascending,
                limit=spec.top_n,
            ),
        )
    _require(df, [spec.column])
    data = apply_filters(df, spec.filters)
    _numeric(data, spec.column)
    ordered = data.sort_values(
        spec.column, ascending=spec.ascending, kind="mergesort", na_position="last"
    )
    return ordered.head(spec.top_n).reset_index(drop=False).rename(columns={"index": "row"})


def anomalies(df: pd.DataFrame, spec: AnomalySpec) -> dict[str, Any]:
    _require(df, [spec.column, *spec.include_columns])
    s = _numeric(df, spec.column).astype("float64")
    valid = s.dropna()
    if len(valid) < 4:
        raise DataOpError("too_few_values", "At least 4 values are needed to look for outliers.")
    if spec.method == "iqr":
        k = spec.threshold or 1.5
        q1, q3 = valid.quantile(0.25), valid.quantile(0.75)
        iqr = q3 - q1
        low, high = q1 - k * iqr, q3 + k * iqr
        mask = (s < low) | (s > high)
        bounds = {"q1": q1, "q3": q3, "iqr": iqr, "lower": low, "upper": high, "k": k}
    else:
        z = spec.threshold or 3.0
        mean, std = valid.mean(), valid.std(ddof=0)
        mask = pd.Series(False, index=s.index) if std == 0 else ((s - mean) / std).abs() > z
        bounds = {
            "mean": mean,
            "std": std,
            "z": z,
            "lower": mean - z * std,
            "upper": mean + z * std,
        }
    flagged = df[mask.fillna(False)]
    cols = [spec.column, *[c for c in spec.include_columns if c != spec.column]]
    rows = flagged[cols].head(spec.max_rows).reset_index().rename(columns={"index": "row"})
    return {
        "method": spec.method,
        "column": spec.column,
        "bounds": {k: to_json_value(v) for k, v in bounds.items()},
        "count": int(mask.sum()),
        "checked": len(valid),
        "rows": records(rows),
    }


def query(df: pd.DataFrame, spec: QuerySpec) -> pd.DataFrame:
    _require(df, [*spec.columns, *([spec.sort_by] if spec.sort_by else [])])
    data = apply_filters(df, spec.filters)
    if spec.sort_by:
        data = data.sort_values(spec.sort_by, ascending=not spec.descending, kind="mergesort")
    if spec.columns:
        data = data[spec.columns]
    return data.head(spec.limit)
