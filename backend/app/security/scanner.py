"""Malware scanning. ClamAV (clamd INSTREAM) when configured; otherwise files are recorded as
NOT_SCANNED, which the UI shows. A file is never reported clean unless a scanner said so."""

from __future__ import annotations

import asyncio
import struct
from pathlib import Path
from typing import Protocol

from app.core.states import ScanStatus


class Scanner(Protocol):
    async def scan(self, path: Path) -> tuple[ScanStatus, str | None]: ...


class NoopScanner:
    async def scan(self, path: Path) -> tuple[ScanStatus, str | None]:
        return ScanStatus.NOT_SCANNED, None


class ClamdScanner:
    def __init__(self, host: str, port: int, timeout: float = 60.0) -> None:
        self.host, self.port, self.timeout = host, port, timeout

    async def scan(self, path: Path) -> tuple[ScanStatus, str | None]:
        try:
            return await asyncio.wait_for(self._scan(path), timeout=self.timeout)
        except (OSError, TimeoutError) as exc:
            return ScanStatus.ERROR, type(exc).__name__

    async def _scan(self, path: Path) -> tuple[ScanStatus, str | None]:
        reader, writer = await asyncio.open_connection(self.host, self.port)
        try:
            writer.write(b"zINSTREAM\0")
            with path.open("rb") as handle:
                while chunk := handle.read(64 * 1024):
                    writer.write(struct.pack("!L", len(chunk)) + chunk)
                    await writer.drain()
            writer.write(struct.pack("!L", 0))
            await writer.drain()
            reply = (await reader.read(4096)).rstrip(b"\0").decode(errors="replace")
        finally:
            writer.close()
        # Replies: "stream: OK" | "stream: <Signature> FOUND" | "... ERROR"
        if reply.endswith("OK"):
            return ScanStatus.CLEAN, None
        if reply.endswith("FOUND"):
            signature = reply.split(":", 1)[-1].removesuffix("FOUND").strip()
            return ScanStatus.INFECTED, signature[:200]
        return ScanStatus.ERROR, reply[:200]
