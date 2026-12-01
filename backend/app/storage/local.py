"""Filesystem object store for development and tests."""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

from app.storage.base import CHUNK_SIZE, ObjectNotFoundError, StorageError


class LocalObjectStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise StorageError("invalid storage key")
        return path

    async def put_file(self, key: str, path: Path, content_type: str) -> None:
        target = self._path(key)

        def _copy() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".partial")
            shutil.copyfile(path, tmp)
            os.replace(tmp, target)

        await asyncio.to_thread(_copy)

    async def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        target = self._path(key)

        def _write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".partial")
            tmp.write_bytes(data)
            os.replace(tmp, target)

        await asyncio.to_thread(_write)

    async def download_to(self, key: str, path: Path) -> None:
        source = self._path(key)
        if not source.is_file():
            raise ObjectNotFoundError(key)
        await asyncio.to_thread(shutil.copyfile, source, path)

    async def stream(self, key: str) -> AsyncIterator[bytes]:
        source = self._path(key)
        if not source.is_file():
            raise ObjectNotFoundError(key)
        handle = await asyncio.to_thread(source.open, "rb")
        try:
            while chunk := await asyncio.to_thread(handle.read, CHUNK_SIZE):
                yield chunk
        finally:
            handle.close()

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, True)

    async def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    async def ping(self) -> None:
        if not os.access(self.root, os.W_OK):
            raise StorageError("storage root is not writable")
