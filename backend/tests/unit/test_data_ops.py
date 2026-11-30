"""Data operations produce exact, known numbers (pure pandas, plus one isolated-runner run)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from app.tools.data import ops
from app.tools.data.sandbox import DataRunError, run_data_op
from app.tools.data.specs import (
    AggregateSpec,
    AnomalySpec,
    CleanSpec,
    FillRule,
    Filter,
    Metric,
    QuerySpec,
    RankSpec,
)
from tests.fixtures.samples import SALES_CSV, xlsx_bytes


@pytest.fixture
def sales(tmp_path: Path) -> pd.DataFrame:
    path = tmp_path / "sales.csv"
    path.write_bytes(SALES_CSV)
    df: pd.DataFrame = ops.load_tabular(path, "CSV", None, 10_000)["df"]
    return df


def test_load_infers_numbers(sales: pd.DataFrame) -> None:
    assert list(sales.columns) == ["date", "region", "product", "units", "revenue"]
    assert len(sales) == 8
    assert pd.api.types.is_numeric_dtype(sales["revenue"])
    assert pd.api.types.is_numeric_dtype(sales["units"])
    assert not pd.api.types.is_numeric_dtype(sales["region"])


def test_profile(sales: pd.DataFrame) -> None:
    p = ops.profile(sales)
    assert p["row_count"] == 8
    assert p["duplicate_rows"] == 1
    cols = {c["name"]: c for c in p["columns"]}
    assert cols["revenue"]["sum"] == 9140
    assert cols["revenue"]["max"] == 5000
    assert cols["units"]["nulls"] == 1
    assert cols["region"]["kind"] == "text"
    assert {"value": "South", "count": 3} in cols["region"]["top_values"]
    assert len(p["sample_rows"]) == 5


def test_clean(sales: pd.DataFrame) -> None:
    cleaned, changes = ops.clean(
        sales,
        CleanSpec(
            drop_duplicates=True,
            parse_dates=["date"],
            fill_missing={"units": FillRule(strategy="zero")},
        ),
    )
    assert len(cleaned) == 7
    assert pd.api.types.is_datetime64_any_dtype(cleaned["date"])
    assert cleaned["units"].isna().sum() == 0
    assert " West " not in set(cleaned["region"])  # whitespace trimmed
    assert "West" in set(cleaned["region"])
    assert any("Removed 1 duplicate rows" in c for c in changes)
    assert any("Filled 1 missing values in 'units'" in c for c in changes)


def test_aggregate_group_and_sort(sales: pd.DataFrame) -> None:
    cleaned, _ = ops.clean(sales, CleanSpec(drop_duplicates=True))
    result = ops.aggregate(
        cleaned,
        AggregateSpec(
            group_by=["region"],
            metrics=[Metric(column="revenue", fn="sum"), Metric(column="units", fn="count")],
        ),
    )
    assert ops.records(result) == [
        {"region": "East", "sum_revenue": 5000, "count_units": 1},
        {"region": "North", "sum_revenue": 2750, "count_units": 2},
        {"region": "South", "sum_revenue": 1000, "count_units": 2},
        {"region": "West", "sum_revenue": 90, "count_units": 1},
    ]


def test_aggregate_with_filter_and_no_groups(sales: pd.DataFrame) -> None:
    result = ops.aggregate(
        sales,
        AggregateSpec(
            metrics=[Metric(column="revenue", fn="mean")],
            filters=[Filter(column="region", op="eq", value="North")],
        ),
    )
    assert ops.records(result) == [{"mean_revenue": pytest.approx(2750 / 3)}]


def test_rank_rows_and_groups(sales: pd.DataFrame) -> None:
    top = ops.rank(sales, RankSpec(column="revenue", top_n=2))
    assert list(top["revenue"]) == [5000, 1500]
    by_product = ops.rank(sales, RankSpec(column="revenue", group_by="product", top_n=3))
    assert ops.records(by_product) == [
        {"product": "Widget", "sum_revenue": 6700},
        {"product": "Gadget", "sum_revenue": 1590},
        {"product": "Gizmo", "sum_revenue": 850},
    ]


def test_anomalies_iqr(sales: pd.DataFrame) -> None:
    result = ops.anomalies(sales, AnomalySpec(column="revenue", include_columns=["region"]))
    assert result["count"] == 1
    assert result["rows"][0]["revenue"] == 5000
    assert result["rows"][0]["region"] == "East"
    assert result["bounds"]["q1"] == 287.5


def test_query(sales: pd.DataFrame) -> None:
    result = ops.query(
        sales,
        QuerySpec(
            filters=[Filter(column="units", op="ge", value=10)],
            columns=["product", "units"],
            sort_by="units",
            descending=True,
        ),
    )
    assert ops.records(result) == [
        {"product": "Widget", "units": 50},
        {"product": "Gadget", "units": 15},
        {"product": "Widget", "units": 10},
    ]


def test_errors_name_the_problem(sales: pd.DataFrame) -> None:
    with pytest.raises(ops.DataOpError, match="Unknown column") as info:
        ops.aggregate(sales, AggregateSpec(metrics=[Metric(column="profit", fn="sum")]))
    assert info.value.code == "unknown_column"
    with pytest.raises(ops.DataOpError) as info:
        ops.aggregate(sales, AggregateSpec(metrics=[Metric(column="region", fn="sum")]))
    assert info.value.code == "not_numeric"
    with pytest.raises(ValueError, match="list"):
        Filter(column="region", op="in", value="North")


def test_xlsx_and_json_loading(tmp_path: Path) -> None:
    xlsx = tmp_path / "book.xlsx"
    xlsx.write_bytes(xlsx_bytes())
    loaded = ops.load_tabular(xlsx, "XLSX", None, 100)
    assert loaded["sheets"]
    assert loaded["sheet"] == loaded["sheets"][0]
    js = tmp_path / "rows.json"
    js.write_text('{"data": [{"a": 1, "b": {"c": 2}}, {"a": 3, "b": {"c": 4}}]}')
    df = ops.load_tabular(js, "JSON", None, 100)["df"]
    assert list(df.columns) == ["a", "b.c"]
    js.write_text('"just a string"')
    with pytest.raises(ops.DataOpError):
        ops.load_tabular(js, "JSON", None, 100)


def test_row_cap(tmp_path: Path) -> None:
    path = tmp_path / "s.csv"
    path.write_bytes(SALES_CSV)
    loaded = ops.load_tabular(path, "CSV", None, 3)
    assert len(loaded["df"]) == 3
    assert loaded["truncated"]


async def test_isolated_runner_round_trip(tmp_path: Path) -> None:
    src = tmp_path / "sales.csv"
    src.write_bytes(SALES_CSV)
    dataset = tmp_path / "ds.parquet"
    loaded = await run_data_op(
        "load",
        src,
        spec={"max_rows": 1000},
        file_type="CSV",
        output=dataset,
        timeout_s=60,
        memory_mb=1024,
    )
    assert loaded["profile"]["row_count"] == 8
    assert dataset.exists()
    ranked = await run_data_op(
        "rank",
        dataset,
        spec={"column": "revenue", "group_by": "region", "top_n": 1},
        timeout_s=60,
        memory_mb=1024,
    )
    assert ranked["rows"] == [{"region": "East", "sum_revenue": 5000}]
    with pytest.raises(DataRunError) as info:
        await run_data_op(
            "aggregate",
            dataset,
            spec={"metrics": [{"column": "nope", "fn": "sum"}]},
            timeout_s=60,
            memory_mb=1024,
        )
    assert info.value.code == "unknown_column"


async def test_isolated_runner_memory_limit(tmp_path: Path) -> None:
    rows = "\n".join(f"{i},{i * 2},row-{i}" for i in range(2_000_000))
    src = tmp_path / "big.csv"
    src.write_text("a,b,c\n" + rows)
    with pytest.raises(DataRunError) as info:
        await run_data_op(
            "load",
            src,
            spec={"max_rows": 2_000_000},
            file_type="CSV",
            output=tmp_path / "o.parquet",
            timeout_s=60,
            memory_mb=160,
        )
    assert info.value.code == "too_large"  # stopped by the resident-memory watchdog


def test_semicolon_delimited(tmp_path: Path) -> None:
    path = tmp_path / "eu.csv"
    path.write_text("name;amount\nA;1,5\nB;2\nC;1.234,25\n")
    df = ops.load_tabular(path, "CSV", None, 100)["df"]
    assert list(df.columns) == ["name", "amount"]
    assert list(df["amount"]) == [1.5, 2.0, 1234.25]


def test_thousands_separators_and_mixed_columns(tmp_path: Path) -> None:
    path = tmp_path / "t.csv"
    path.write_text('id,amount,code\n1,"1,200",A1\n2,300,7\n3,,9\n')
    df = ops.load_tabular(path, "CSV", None, 100)["df"]
    assert list(df["amount"].fillna(-1)) == [1200, 300, -1]
    assert df["id"].dtype == "int64"
    assert not pd.api.types.is_numeric_dtype(df["code"])
