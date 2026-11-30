"""Run a parser in a separate, resource-limited process.

Malicious or malformed documents (decompression bombs, pathological PDFs) can exhaust memory
or CPU inside parsing libraries. Each parse runs in a fresh ``python -I`` subprocess with an
address-space limit, CPU-time limit, few file descriptors, a minimal environment (no secrets),
and a wall-clock timeout after which it is killed.
"""

from __future__ import annotations

import asyncio
import json
import os
import resource
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from app.core.states import FileType


@dataclass(frozen=True, slots=True)
class ParserOutcome:
    ok: bool
    result: dict[str, Any] | None = None
    code: str | None = None
    message: str | None = None


def _limits(memory_mb: int, cpu_seconds: int) -> Any:
    def apply() -> None:  # runs in the child between fork and exec
        mem = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        resource.setrlimit(resource.RLIMIT_FSIZE, (512 * 1024 * 1024, 512 * 1024 * 1024))
        os.setsid()

    return apply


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
        env = {
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "PYTHONHASHSEED": "random",
            "TMPDIR": tmp,
        }
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-m",
            "app.tools.parsing.runner",
            file_type.value,
            original_name,
            str(source),
            str(out),
            str(max_chars),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=tmp,
            preexec_fn=_limits(memory_mb, timeout_s),
        )
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout_s + 5)
        except TimeoutError:
            process.kill()
            await process.wait()
            return ParserOutcome(
                False, code="timeout", message="The file took too long to process."
            )
        if not out.exists():
            reason = "too_complex" if process.returncode in (-9, -24, 137) else "parser_crashed"
            return ParserOutcome(
                False, code=reason, message="The file could not be processed safely."
            )
        data = json.loads(out.read_text(encoding="utf-8"))
        del stderr
        if data["ok"]:
            return ParserOutcome(True, result=data["result"])
        return ParserOutcome(False, code=data["code"], message=data["message"])
