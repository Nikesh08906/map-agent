"""Run a parser in a separate, resource-limited process (see ``app.tools.isolation``).

Malicious or malformed documents (decompression bombs, pathological PDFs) can exhaust memory
or CPU inside parsing libraries, so each parse runs in its own limited process.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from app.core.states import FileType
from app.tools.isolation import run_isolated


@dataclass(frozen=True, slots=True)
class ParserOutcome:
    ok: bool
    result: dict[str, Any] | None = None
    code: str | None = None
    message: str | None = None


async def run_parser(
    path: Path,
    file_type: FileType,
    original_name: str,
    *,
    max_chars: int,
    timeout_s: int,
    memory_mb: int,
) -> ParserOutcome:
    with tempfile.TemporaryDirectory(prefix="map-parse-") as tmp:
        out = Path(tmp) / "out.json"
        # Some libraries (openpyxl) require the real extension; never use the user's file name.
        suffix = PurePosixPath(original_name.lower()).suffix
        source = Path(tmp) / f"input{suffix if suffix.isascii() and len(suffix) <= 10 else ''}"
        await asyncio.to_thread(lambda: source.symlink_to(path.resolve()))
        outcome = await run_isolated(
            "app.tools.parsing.runner",
            [file_type.value, original_name, str(source), str(out), str(max_chars)],
            workdir=Path(tmp),
            timeout_s=timeout_s,
            memory_mb=memory_mb,
        )
        if outcome.timed_out:
            return ParserOutcome(
                False, code="timeout", message="The file took too long to process."
            )
        if not out.exists():
            reason = "too_complex" if outcome.hit_limit else "parser_crashed"
            return ParserOutcome(
                False, code=reason, message="The file could not be processed safely."
            )
        data = json.loads(out.read_text(encoding="utf-8"))
        if data["ok"]:
            return ParserOutcome(True, result=data["result"])
        return ParserOutcome(False, code=data["code"], message=data["message"])
