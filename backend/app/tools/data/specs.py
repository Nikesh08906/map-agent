"""Typed menu of data operations. The Data Agent's LLM may only choose from these; every
number in a result is computed by pandas, never written by a model."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Column = Annotated[str, Field(min_length=1, max_length=200)]
Scalar = str | int | float | bool | None


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Filter(_Spec):
    column: Column
    op: Literal["eq", "ne", "gt", "ge", "lt", "le", "in", "contains", "isnull", "notnull"]
    value: Scalar | list[Scalar] = None

    @model_validator(mode="after")
    def _value_fits(self) -> Filter:
        if self.op == "in" and not isinstance(self.value, list):
            raise ValueError("'in' needs a list value")
        if self.op not in ("in", "isnull", "notnull") and isinstance(self.value, list):
            raise ValueError(f"'{self.op}' needs a single value")
        return self


class FillRule(_Spec):
    strategy: Literal["mean", "median", "mode", "zero", "constant"]
    value: Scalar = None


class CleanSpec(_Spec):
    trim_whitespace: bool = True
    drop_duplicates: bool = False
    drop_columns: list[Column] = Field(default_factory=list, max_length=100)
    coerce_numeric: list[Column] = Field(default_factory=list, max_length=100)
    parse_dates: list[Column] = Field(default_factory=list, max_length=100)
    drop_rows_missing: list[Column] = Field(default_factory=list, max_length=100)
    fill_missing: dict[Column, FillRule] = Field(default_factory=dict, max_length=100)


Fn = Literal["sum", "mean", "median", "min", "max", "count", "nunique", "std"]


class Metric(_Spec):
    column: Column
    fn: Fn

    @property
    def output_name(self) -> str:
        return f"{self.fn}_{self.column}"


class AggregateSpec(_Spec):
    group_by: list[Column] = Field(default_factory=list, max_length=5)
    metrics: list[Metric] = Field(min_length=1, max_length=10)
    filters: list[Filter] = Field(default_factory=list, max_length=10)
    sort_by: str | None = None  # a group column or a metric's output name (fn_column)
    descending: bool = True
    limit: int = Field(default=100, ge=1, le=1000)


class RankSpec(_Spec):
    """Top/bottom N rows, or groups when ``group_by`` is set (``fn`` aggregates first)."""

    column: Column
    group_by: Column | None = None
    fn: Fn = "sum"
    top_n: int = Field(default=10, ge=1, le=100)
    ascending: bool = False
    filters: list[Filter] = Field(default_factory=list, max_length=10)


class AnomalySpec(_Spec):
    column: Column
    method: Literal["iqr", "zscore"] = "iqr"
    threshold: float | None = Field(default=None, gt=0, le=100)  # 1.5 (IQR) / 3.0 (z) default
    max_rows: int = Field(default=50, ge=1, le=500)
    include_columns: list[Column] = Field(default_factory=list, max_length=20)


class QuerySpec(_Spec):
    filters: list[Filter] = Field(default_factory=list, max_length=10)
    columns: list[Column] = Field(default_factory=list, max_length=50)
    sort_by: Column | None = None
    descending: bool = False
    limit: int = Field(default=50, ge=1, le=500)
