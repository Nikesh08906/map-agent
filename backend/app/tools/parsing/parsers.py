"""Pure parsing functions. Each returns a ``ParseResult`` or raises ``ParseError``.

These run inside the parser subprocess, never in the API or worker process directly.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from app.core.states import FileType

CHUNK_CHARS = 2000
MAX_PDF_PAGES = 2000
SAMPLE_ROWS = 5


class ParseError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Chunk:
    text: str
    span: dict[str, Any]


@dataclass
class ParseResult:
    metadata: dict[str, Any] = field(default_factory=dict)
    chunks: list[Chunk] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    truncated: bool = False

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


class _TextBudget:
    def __init__(self, max_chars: int) -> None:
        self.remaining = max_chars
        self.truncated = False

    def take(self, text: str) -> str:
        if self.remaining <= 0:
            self.truncated = bool(text) or self.truncated
            return ""
        if len(text) > self.remaining:
            self.truncated = True
            text = text[: self.remaining]
        self.remaining -= len(text)
        return text


def _split(text: str, span: dict[str, Any], out: list[Chunk]) -> None:
    text = text.strip()
    for start in range(0, len(text), CHUNK_CHARS):
        piece = text[start : start + CHUNK_CHARS].strip()
        if piece:
            out.append(Chunk(piece, {**span, "offset": start}))


def _read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8-sig", errors="replace")


def parse_pdf(path: Path, budget: _TextBudget) -> ParseResult:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise ParseError("encrypted_pdf", "Password-protected PDFs are not supported.")
        pages = len(reader.pages)
    except ParseError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as exc:
        raise ParseError("corrupted_file", "The PDF could not be read; it may be damaged.") from exc
    result = ParseResult()
    info: Any = reader.metadata or {}
    result.metadata = {
        "pages": pages,
        "title": str(info.get("/Title") or "") or None,
        "author": str(info.get("/Author") or "") or None,
    }
    empty_pages = 0
    for number, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
        try:
            text = page.extract_text() or ""
        except Exception:  # pypdf raises many internal types on malformed pages
            result.warnings.append(f"Page {number} could not be read.")
            continue
        if not text.strip():
            empty_pages += 1
        _split(budget.take(text), {"page": number}, result.chunks)
    if pages > MAX_PDF_PAGES:
        result.warnings.append(f"Only the first {MAX_PDF_PAGES} pages were read.")
        result.truncated = True
    if pages and empty_pages == pages:
        result.warnings.append(
            "No text layer found (scanned PDF?). OCR is not supported, so its content "
            "will not be analysed."
        )
    result.metadata["pages_without_text"] = empty_pages
    return result


def parse_docx(path: Path, budget: _TextBudget) -> ParseResult:
    import docx
    from docx.opc.exceptions import PackageNotFoundError

    try:
        document = docx.Document(str(path))
    except (PackageNotFoundError, KeyError, ValueError, OSError) as exc:
        raise ParseError("corrupted_file", "The DOCX file could not be read.") from exc
    result = ParseResult()
    headings: list[str] = []
    paragraphs = 0
    for index, paragraph in enumerate(document.paragraphs):
        text = paragraph.text
        if not text.strip():
            continue
        paragraphs += 1
        style = (paragraph.style.name if paragraph.style is not None else "") or ""
        if style.lower().startswith("heading") and len(headings) < 200:
            headings.append(text.strip()[:200])
        _split(budget.take(text), {"paragraph": index, "style": style}, result.chunks)
    for t_index, table in enumerate(document.tables):
        rows = ["\t".join(cell.text for cell in row.cells) for row in table.rows]
        _split(budget.take("\n".join(rows)), {"table": t_index}, result.chunks)
    props = document.core_properties
    result.metadata = {
        "paragraphs": paragraphs,
        "tables": len(document.tables),
        "headings": headings,
        "title": props.title or None,
        "author": props.author or None,
    }
    return result


def parse_xlsx(path: Path, budget: _TextBudget) -> ParseResult:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(str(path), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises a wide range of types for bad files
        raise ParseError("corrupted_file", "The XLSX file could not be read.") from exc
    result = ParseResult()
    sheets: list[dict[str, Any]] = []
    try:
        for sheet in workbook.worksheets:
            rows_iter = sheet.iter_rows(values_only=True)
            header = next(rows_iter, None)
            sample: list[list[Any]] = []
            row_count = 1 if header is not None else 0
            lines: list[str] = []
            if header is not None:
                lines.append(",".join("" if v is None else str(v) for v in header))
            for row in rows_iter:
                row_count += 1
                if len(sample) < SAMPLE_ROWS:
                    sample.append([None if v is None else str(v) for v in row])
                if budget.remaining > 0:
                    lines.append(",".join("" if v is None else str(v) for v in row))
            sheets.append(
                {
                    "name": sheet.title,
                    "rows": row_count,
                    "columns": [None if v is None else str(v) for v in (header or ())],
                    "sample_rows": sample,
                }
            )
            _split(budget.take("\n".join(lines)), {"sheet": sheet.title}, result.chunks)
    finally:
        workbook.close()
    result.metadata = {"sheets": sheets}
    return result


def parse_csv(path: Path, budget: _TextBudget) -> ParseResult:
    text = _read_text(path)
    try:
        dialect: Any = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    header: list[str] = []
    sample: list[list[str]] = []
    rows = 0
    widths: set[int] = set()
    try:
        for row in reader:
            if not header:
                header = row
                continue
            rows += 1
            widths.add(len(row))
            if len(sample) < SAMPLE_ROWS:
                sample.append(row)
    except csv.Error as exc:
        raise ParseError("invalid_csv", f"The CSV file is malformed: {exc}") from exc
    result = ParseResult(
        metadata={
            "columns": header,
            "rows": rows,
            "delimiter": getattr(dialect, "delimiter", ","),
            "sample_rows": sample,
        }
    )
    if widths and widths != {len(header)}:
        result.warnings.append("Some rows have a different number of columns than the header.")
    _split(budget.take(text), {"kind": "csv"}, result.chunks)
    return result


def parse_json(path: Path, budget: _TextBudget) -> ParseResult:
    text = _read_text(path)
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ParseError("invalid_json", "The JSON file is not valid JSON.") from exc
    meta: dict[str, Any] = {"top_level_type": type(data).__name__}
    if isinstance(data, dict):
        meta["keys"] = [str(k) for k in list(data)[:200]]
    elif isinstance(data, list):
        meta["items"] = len(data)
        if data and isinstance(data[0], dict):
            meta["item_keys"] = [str(k) for k in list(data[0])[:200]]
    result = ParseResult(metadata=meta)
    _split(budget.take(text), {"kind": "json"}, result.chunks)
    return result


def parse_text(path: Path, budget: _TextBudget, *, language: str | None = None) -> ParseResult:
    text = _read_text(path)
    result = ParseResult(
        metadata={"lines": text.count("\n") + (1 if text else 0), "characters": len(text)}
    )
    if language:
        result.metadata["language"] = language
    lines = text.splitlines(keepends=True)
    block: list[str] = []
    start_line = 1
    size = 0
    for number, line in enumerate(lines, start=1):
        block.append(line)
        size += len(line)
        if size >= CHUNK_CHARS:
            _split(
                budget.take("".join(block)),
                {"line_start": start_line, "line_end": number},
                result.chunks,
            )
            block, size, start_line = [], 0, number + 1
    if block:
        _split(
            budget.take("".join(block)),
            {"line_start": start_line, "line_end": len(lines)},
            result.chunks,
        )
    return result


def parse_image(path: Path, budget: _TextBudget) -> ParseResult:
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(path) as image:
            image.verify()  # structure check; raises on corrupted data
        with Image.open(path) as image:
            meta = {
                "width": image.width,
                "height": image.height,
                "format": image.format,
                "mode": image.mode,
            }
    except Image.DecompressionBombError as exc:
        raise ParseError("image_too_large", "The image's pixel dimensions are too large.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ParseError("corrupted_file", "The image could not be read.") from exc
    return ParseResult(
        metadata=meta,
        warnings=["Image content is not analysed unless a vision-capable model is configured."],
    )


LANGUAGES = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".kt": "kotlin",
    ".go": "go",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".swift": "swift",
    ".scala": "scala",
    ".sql": "sql",
    ".sh": "shell",
    ".html": "html",
    ".css": "css",
    ".scss": "scss",
    ".xml": "xml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".ini": "ini",
    ".cfg": "ini",
}


def parse(path: Path, file_type: FileType, original_name: str, max_chars: int) -> ParseResult:
    budget = _TextBudget(max_chars)
    if file_type is FileType.PDF:
        result = parse_pdf(path, budget)
    elif file_type is FileType.DOCX:
        result = parse_docx(path, budget)
    elif file_type is FileType.XLSX:
        result = parse_xlsx(path, budget)
    elif file_type is FileType.CSV:
        result = parse_csv(path, budget)
    elif file_type is FileType.JSON:
        result = parse_json(path, budget)
    elif file_type is FileType.IMAGE:
        result = parse_image(path, budget)
    elif file_type in {FileType.TXT, FileType.MARKDOWN}:
        result = parse_text(path, budget)
    elif file_type is FileType.SOURCE_CODE:
        ext = PurePosixPath(original_name.lower()).suffix
        result = parse_text(path, budget, language=LANGUAGES.get(ext))
    else:
        raise ParseError("unsupported", f"No parser for {file_type.value}.")
    if budget.truncated:
        result.truncated = True
        result.warnings.append(f"Text was truncated to {max_chars} characters.")
    return result
