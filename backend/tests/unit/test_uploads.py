from __future__ import annotations

from pathlib import Path

import pytest

from app.core.states import FileType
from app.security.archives import ArchiveLimits, UnsafeArchiveError, inspect_zip
from app.security.uploads import UnsupportedFileError, detect_file_type, sanitize_filename
from tests.fixtures.samples import (
    CSV_BYTES,
    JSON_BYTES,
    docx_bytes,
    pdf_bytes,
    png_bytes,
    xlsx_bytes,
    zip_bytes,
)

LIMITS = ArchiveLimits(
    max_entries=10, max_total_uncompressed=10_000_000, max_entry_size=5_000_000, max_ratio=100
)


def write(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / "f"
    path.write_bytes(data)
    return path


@pytest.mark.parametrize(
    ("name", "data", "expected"),
    [
        ("report.pdf", pdf_bytes(), FileType.PDF),
        ("memo.docx", docx_bytes(), FileType.DOCX),
        ("sales.xlsx", xlsx_bytes(), FileType.XLSX),
        ("data.csv", CSV_BYTES, FileType.CSV),
        ("data.json", JSON_BYTES, FileType.JSON),
        ("notes.md", b"# Title\n", FileType.MARKDOWN),
        ("main.py", b"print('hi')\n", FileType.SOURCE_CODE),
        ("chart.PNG", png_bytes(), FileType.IMAGE),
        ("bundle.zip", zip_bytes({"a.txt": b"hello"}), FileType.ZIP),
    ],
)
def test_supported_files_are_detected(
    tmp_path: Path, name: str, data: bytes, expected: FileType
) -> None:
    assert detect_file_type(write(tmp_path, data), name).file_type is expected


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("malware.exe", b"MZ\x90\x00"),
        ("report.pdf", b"<html>not a pdf</html>"),  # extension/content mismatch
        ("photo.png", pdf_bytes()),
        ("memo.docx", zip_bytes({"a.txt": b"x"})),  # zip without word/document.xml
        ("sheet.xlsx", docx_bytes()),  # a docx renamed to xlsx
        ("data.csv", b"\x00\x01\x02binary"),
        ("legacy.txt", "café".encode("latin-1") * 10),  # not UTF-8
        ("noext", b"hello"),
        ("empty.txt", b""),
    ],
)
def test_unsupported_or_mismatched_files_are_rejected(
    tmp_path: Path, name: str, data: bytes
) -> None:
    with pytest.raises(UnsupportedFileError):
        detect_file_type(write(tmp_path, data), name)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\report.pdf", "report.pdf"),
        ("bad<name>.txt", "bad_name_.txt"),
        ("\x00\x1f.", "__"),
        ("...", "file"),
        ("a" * 300 + ".pdf", "a" * 196 + ".pdf"),
    ],
)
def test_sanitize_filename(raw: str, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_safe_zip_lists_members(tmp_path: Path) -> None:
    members = inspect_zip(write(tmp_path, zip_bytes({"docs/a.txt": b"a", "b.csv": b"x,y"})), LIMITS)
    assert [m.path for m in members] == ["docs/a.txt", "b.csv"]


@pytest.mark.parametrize(
    ("entries", "symlink", "reason"),
    [
        ({"../evil.txt": b"x"}, None, "Unsafe path"),
        ({"/abs.txt": b"x"}, None, "Unsafe path"),
        ({"inner.zip": b"PK"}, None, "Nested"),
        ({"a.txt": b"x"}, "link", "symbolic link"),
        ({"bomb.txt": b"0" * 3_000_000}, None, "compression ratio"),
        ({f"f{i}.txt": b"x" for i in range(11)}, None, "more than 10 entries"),
    ],
)
def test_unsafe_zips_are_rejected(
    tmp_path: Path, entries: dict[str, bytes], symlink: str | None, reason: str
) -> None:
    with pytest.raises(UnsafeArchiveError, match=reason):
        inspect_zip(write(tmp_path, zip_bytes(entries, symlink=symlink)), LIMITS)
