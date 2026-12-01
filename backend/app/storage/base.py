"""Private object storage abstraction. Objects are never publicly addressable; every download
goes through an authorised API endpoint."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Protocol

CHUNK_SIZE = 1024 * 1024


class StorageError(Exception):
    """Storage backend failure (never shown to users verbatim)."""


class ObjectNotFoundError(StorageError):
    pass


class ObjectStore(Protocol):
    async def put_file(self, key: str, path: Path, content_type: str) -> None: ...
    async def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...
    async def download_to(self, key: str, path: Path) -> None: ...
    def stream(self, key: str) -> AsyncIterator[bytes]: ...
    async def delete(self, key: str) -> None: ...
    async def exists(self, key: str) -> bool: ...
    async def ping(self) -> None: ...


def file_key(owner_id: uuid.UUID, file_id: uuid.UUID) -> str:
    """Keys are random ids namespaced by owner; user-supplied names never reach the key."""
    return f"users/{owner_id}/files/{file_id}"


def extracted_text_key(owner_id: uuid.UUID, file_id: uuid.UUID) -> str:
    return f"users/{owner_id}/derived/{file_id}/text.txt"


def artifact_key(owner_id: uuid.UUID, artifact_id: uuid.UUID) -> str:
    return f"users/{owner_id}/artifacts/{artifact_id}"
