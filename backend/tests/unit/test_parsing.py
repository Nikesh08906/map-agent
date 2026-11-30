"""Parsers run in the real resource-limited subprocess, exactly as in production."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.states import FileType
from app.tools.parsing.sandbox import ParserOutcome, run_parser
from tests.fixtures.samples import CSV_BYTES, docx_bytes, pdf_bytes, png_bytes, xlsx_bytes


async def parse(
    tmp_path: Path, data: bytes, file_type: FileType, name: str, **kwargs: int
) -> ParserOutcome:
    path = tmp_path / "input"
    path.write_bytes(data)
    options = {"max_chars": 100_000, "timeout_s": 30, "memory_mb": 1024, **kwargs}
    return await run_parser(path, file_type, name, **options)


async def test_pdf_text_and_page_references(tmp_path: Path) -> None:
    outcome = await parse(tmp_path, pdf_bytes("Revenue grew 14 percent"), FileType.PDF, "r.pdf")
    assert outcome.ok, outcome
    assert outcome.result is not None
    assert outcome.result["metadata"]["pages"] == 1
    chunk = outcome.result["chunks"][0]
    assert "Revenue grew 14 percent" in chunk["text"]
    assert chunk["span"]["page"] == 1


async def test_corrupted_pdf_fails_clearly(tmp_path: Path) -> None:
    outcome = await parse(
        tmp_path, b"%PDF-1.4\n garbage without structure", FileType.PDF, "bad.pdf"
    )
    assert not outcome.ok
    assert outcome.code == "corrupted_file"


async def test_docx_headings_paragraphs_and_tables(tmp_path: Path) -> None:
    outcome = await parse(tmp_path, docx_bytes(), FileType.DOCX, "m.docx")
    assert outcome.ok and outcome.result is not None
    meta = outcome.result["metadata"]
    assert meta["headings"] == ["Shipment review"]
    assert meta["tables"] == 1
    text = " ".join(c["text"] for c in outcome.result["chunks"])
    assert "Late deliveries fell" in text and "North\t94%" in text


async def test_xlsx_sheet_profile(tmp_path: Path) -> None:
    outcome = await parse(tmp_path, xlsx_bytes(), FileType.XLSX, "s.xlsx")
    assert outcome.ok and outcome.result is not None
    sheet = outcome.result["metadata"]["sheets"][0]
    assert sheet["name"] == "Sales"
    assert sheet["columns"] == ["product", "units", "revenue"]
    assert sheet["rows"] == 4


async def test_csv_profile(tmp_path: Path) -> None:
    outcome = await parse(tmp_path, CSV_BYTES, FileType.CSV, "d.csv")
    assert outcome.ok and outcome.result is not None
    assert outcome.result["metadata"]["columns"] == ["product", "units", "revenue"]
    assert outcome.result["metadata"]["rows"] == 2


async def test_invalid_json_fails_clearly(tmp_path: Path) -> None:
    outcome = await parse(tmp_path, b"{not json", FileType.JSON, "d.json")
    assert (outcome.ok, outcome.code) == (False, "invalid_json")


async def test_image_metadata_and_bomb_protection(tmp_path: Path) -> None:
    outcome = await parse(tmp_path, png_bytes(4, 3), FileType.IMAGE, "i.png")
    assert outcome.ok and outcome.result is not None
    assert (outcome.result["metadata"]["width"], outcome.result["metadata"]["height"]) == (4, 3)
    bomb = await parse(tmp_path, png_bytes(20_000, 20_000), FileType.IMAGE, "bomb.png")
    assert (bomb.ok, bomb.code) == (False, "image_too_large")


async def test_text_is_truncated_to_budget(tmp_path: Path) -> None:
    outcome = await parse(tmp_path, b"word " * 10_000, FileType.TXT, "t.txt", max_chars=1000)
    assert outcome.ok and outcome.result is not None
    assert outcome.result["truncated"] is True
    assert sum(len(c["text"]) for c in outcome.result["chunks"]) <= 1000


@pytest.mark.parametrize("memory_mb", [128])
async def test_memory_limit_stops_runaway_parsing(tmp_path: Path, memory_mb: int) -> None:
    # ~6M float objects need well over 128 MB; the child is stopped, not the worker.
    data = b"[" + b"1.5," * 6_000_000 + b"1.5]"
    outcome = await parse(tmp_path, data, FileType.JSON, "big.json", memory_mb=memory_mb)
    assert not outcome.ok
    assert outcome.code in {"too_complex", "parser_crashed"}
