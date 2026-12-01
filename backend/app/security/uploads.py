"""Upload allow-list and content-based type detection.

The declared filename extension and the actual content must agree. Detection never trusts
the client's Content-Type header. Anything not explicitly listed is rejected.
"""

from __future__ import annotations

import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.core.errors import AppError
from app.core.states import FileType


class UnsupportedFileError(AppError):
    status_code = 415
    code = "unsupported_media_type"
    title = "Unsupported file type"


class FileTooLargeError(AppError):
    status_code = 413
    code = "payload_too_large"
    title = "File too large"


SOURCE_CODE_EXTENSIONS = frozenset(
    {
        ".py",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".java",
        ".kt",
        ".go",
        ".rs",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".cs",
        ".rb",
        ".php",
        ".swift",
        ".scala",
        ".sql",
        ".sh",
        ".html",
        ".css",
        ".scss",
        ".xml",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
    }
)

EXTENSIONS: dict[str, FileType] = {
    ".pdf": FileType.PDF,
    ".docx": FileType.DOCX,
    ".txt": FileType.TXT,
    ".log": FileType.TXT,
    ".md": FileType.MARKDOWN,
    ".csv": FileType.CSV,
    ".xlsx": FileType.XLSX,
    ".json": FileType.JSON,
    ".png": FileType.IMAGE,
    ".jpg": FileType.IMAGE,
    ".jpeg": FileType.IMAGE,
    ".gif": FileType.IMAGE,
    ".webp": FileType.IMAGE,
    ".zip": FileType.ZIP,
    **dict.fromkeys(SOURCE_CODE_EXTENSIONS, FileType.SOURCE_CODE),
}

CONTENT_TYPES: dict[FileType, str] = {
    FileType.PDF: "application/pdf",
    FileType.DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    FileType.TXT: "text/plain; charset=utf-8",
    FileType.MARKDOWN: "text/markdown; charset=utf-8",
    FileType.CSV: "text/csv; charset=utf-8",
    FileType.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    FileType.JSON: "application/json",
    FileType.ZIP: "application/zip",
    FileType.SOURCE_CODE: "text/plain; charset=utf-8",
}

IMAGE_SIGNATURES: list[tuple[bytes, str, frozenset[str]]] = [
    (b"\x89PNG\r\n\x1a\n", "image/png", frozenset({".png"})),
    (b"\xff\xd8\xff", "image/jpeg", frozenset({".jpg", ".jpeg"})),
    (b"GIF87a", "image/gif", frozenset({".gif"})),
    (b"GIF89a", "image/gif", frozenset({".gif"})),
]

TEXT_TYPES = frozenset(
    {FileType.TXT, FileType.MARKDOWN, FileType.CSV, FileType.JSON, FileType.SOURCE_CODE}
)


@dataclass(frozen=True, slots=True)
class DetectedFile:
    file_type: FileType
    content_type: str
    extension: str


def sanitize_filename(name: str) -> str:
    """Display-safe base name: no directories, control characters or reserved characters."""
    name = unicodedata.normalize("NFC", name or "")
    name = PurePosixPath(name.replace("\\", "/")).name
    name = re.sub(r"[\x00-\x1f\x7f<>:\"/\\|?*]", "_", name).strip(" .")
    if not name:
        name = "file"
    if len(name) > 200:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 200 - len(ext) - 1] + dot + ext) if dot and len(ext) <= 10 else name[:200]
    return name


def _looks_like_utf8_text(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    sample = head.removeprefix(b"\xef\xbb\xbf")
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError as exc:
        # A multi-byte character may be cut at the end of the sample.
        return exc.start >= len(sample) - 3
    return True


def _zip_members(path: Path) -> set[str] | None:
    try:
        with zipfile.ZipFile(path) as archive:
            return {info.filename for info in archive.infolist()[:5000]}
    except (zipfile.BadZipFile, OSError, ValueError):
        return None


def detect_file_type(path: Path, original_name: str) -> DetectedFile:
    """Return the verified type of the file at ``path`` or raise ``UnsupportedFileError``."""
    extension = PurePosixPath(original_name.lower()).suffix
    declared = EXTENSIONS.get(extension)
    if declared is None:
        raise UnsupportedFileError(
            f"Files of type '{extension or 'unknown'}' are not supported. "
            "See GET /api/v1/files/supported-types."
        )
    with path.open("rb") as handle:
        head = handle.read(8192)
    if not head:
        raise UnsupportedFileError("The file is empty.")

    def mismatch() -> UnsupportedFileError:
        return UnsupportedFileError(
            f"The file's contents do not match its '{extension}' extension."
        )

    if declared is FileType.PDF:
        if not head.startswith(b"%PDF-"):
            raise mismatch()
        return DetectedFile(declared, CONTENT_TYPES[declared], extension)

    if declared is FileType.IMAGE:
        for signature, mime, exts in IMAGE_SIGNATURES:
            if head.startswith(signature) and extension in exts:
                return DetectedFile(declared, mime, extension)
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP" and extension == ".webp":
            return DetectedFile(declared, "image/webp", extension)
        raise mismatch()

    if declared in {FileType.DOCX, FileType.XLSX, FileType.ZIP}:
        if not head.startswith(b"PK\x03\x04"):
            raise mismatch()
        members = _zip_members(path)
        if members is None:
            raise UnsupportedFileError("The archive is corrupted or not a valid ZIP file.")
        is_docx = "word/document.xml" in members
        is_xlsx = "xl/workbook.xml" in members
        if declared is FileType.DOCX and not is_docx:
            raise mismatch()
        if declared is FileType.XLSX and not is_xlsx:
            raise mismatch()
        return DetectedFile(declared, CONTENT_TYPES[declared], extension)

    if declared in TEXT_TYPES:
        if not _looks_like_utf8_text(head):
            raise UnsupportedFileError(
                "Text files must be UTF-8 encoded and must not contain binary data."
            )
        return DetectedFile(declared, CONTENT_TYPES[declared], extension)

    raise mismatch()  # pragma: no cover - every FileType is handled above


def supported_types() -> list[dict[str, object]]:
    grouped: dict[FileType, list[str]] = {}
    for ext, kind in EXTENSIONS.items():
        grouped.setdefault(kind, []).append(ext)
    return [{"type": kind.value, "extensions": sorted(exts)} for kind, exts in grouped.items()]
