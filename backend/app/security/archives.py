"""ZIP safety checks (zip bombs, path traversal, symlinks, encryption, nesting)."""

from __future__ import annotations

import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.core.errors import AppError


class UnsafeArchiveError(AppError):
    status_code = 422
    code = "unsafe_archive"
    title = "Archive rejected"


@dataclass(frozen=True, slots=True)
class ArchiveLimits:
    max_entries: int
    max_total_uncompressed: int
    max_entry_size: int
    max_ratio: int


@dataclass(frozen=True, slots=True)
class ArchiveMember:
    path: str
    size: int


NESTED_ARCHIVE_SUFFIXES = frozenset(
    {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".jar", ".war"}
)


def _is_safe_path(name: str) -> bool:
    if not name or "\x00" in name or "\\" in name:
        return False
    path = PurePosixPath(name)
    return not path.is_absolute() and ".." not in path.parts and ":" not in path.parts[0]


def inspect_zip(path: Path, limits: ArchiveLimits) -> list[ArchiveMember]:
    """Validate an archive without extracting it. Returns the regular-file members.

    Raises ``UnsafeArchiveError`` on: too many entries, declared or actual size limits,
    suspicious compression ratio, encrypted entries, absolute/parent/drive paths, symlinks
    and nested archives.
    """
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise UnsafeArchiveError("The archive is corrupted or not a valid ZIP file.") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > limits.max_entries:
            raise UnsafeArchiveError(f"The archive has more than {limits.max_entries} entries.")
        members: list[ArchiveMember] = []
        total = 0
        for info in infos:
            if not _is_safe_path(info.filename):
                raise UnsafeArchiveError(f"Unsafe path in archive: {info.filename[:100]!r}")
            if info.flag_bits & 0x1:
                raise UnsafeArchiveError("Encrypted archives are not supported.")
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise UnsafeArchiveError("Archives containing symbolic links are not supported.")
            if info.is_dir():
                continue
            if PurePosixPath(info.filename.lower()).suffix in NESTED_ARCHIVE_SUFFIXES:
                raise UnsafeArchiveError("Nested archives are not supported.")
            if info.file_size > limits.max_entry_size:
                raise UnsafeArchiveError(f"An archive entry exceeds {limits.max_entry_size} bytes.")
            if info.compress_size and info.file_size / info.compress_size > limits.max_ratio:
                raise UnsafeArchiveError("The archive's compression ratio is suspicious.")
            total += info.file_size
            if total > limits.max_total_uncompressed:
                raise UnsafeArchiveError("The archive's uncompressed size is too large.")
            members.append(ArchiveMember(info.filename, info.file_size))
        return members


def extract_member(path: Path, member: str, dest: Path, max_bytes: int) -> int:
    """Stream one member to ``dest``, enforcing the real (not declared) size."""
    written = 0
    with zipfile.ZipFile(path) as archive, archive.open(member) as src, dest.open("wb") as out:
        while chunk := src.read(64 * 1024):
            written += len(chunk)
            if written > max_bytes:
                raise UnsafeArchiveError("An archive entry is larger than it declares.")
            out.write(chunk)
    return written
