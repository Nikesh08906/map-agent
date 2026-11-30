"""Run a module of this codebase in a separate, resource-limited Python process.

Used for work on untrusted *data* (document parsing, dataframe operations): a hostile or
pathological input can exhaust memory or CPU inside a library, so it runs in a fresh
``python -I`` process with an address-space limit, CPU-time limit, few file descriptors, a
capped file size, an empty environment (no secrets) and a wall-clock timeout. This is not a
sandbox for untrusted *code*; that is the sandbox-runner's job.
"""

from __future__ import annotations

import asyncio
import os
import resource
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

KILLED_BY_LIMIT = frozenset({-9, -24, 137})  # SIGKILL, SIGXCPU


@dataclass(frozen=True, slots=True)
class ProcessOutcome:
    returncode: int | None
    timed_out: bool
    stderr_tail: str = ""  # for server logs only; may contain input text, never shown to users

    @property
    def hit_limit(self) -> bool:
        return self.timed_out or self.returncode in KILLED_BY_LIMIT


def _limits(memory_mb: int, cpu_seconds: int, max_file_mb: int) -> Any:
    def apply() -> None:  # runs in the child between fork and exec
        mem = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        fsize = max_file_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
        os.setsid()

    return apply


async def run_isolated(
    module: str,
    args: list[str],
    *,
    workdir: Path,
    timeout_s: int,
    memory_mb: int,
    max_file_mb: int = 512,
) -> ProcessOutcome:
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "PYTHONHASHSEED": "random",
        "TMPDIR": str(workdir),
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
    }
    err_path = workdir / ".stderr"
    err = err_path.open("wb")
    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-m",
            module,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=err,
            env=env,
            cwd=str(workdir),
            preexec_fn=_limits(memory_mb, timeout_s, max_file_mb),
        )
    finally:
        err.close()
    try:
        await asyncio.wait_for(process.wait(), timeout=timeout_s + 5)
    except TimeoutError:
        process.kill()
        await process.wait()
        return ProcessOutcome(returncode=None, timed_out=True, stderr_tail=_tail(err_path))
    return ProcessOutcome(
        returncode=process.returncode, timed_out=False, stderr_tail=_tail(err_path)
    )


def _tail(path: Path, limit: int = 2000) -> str:
    try:
        data = path.read_bytes()[-limit:]
    except OSError:
        return ""
    return data.decode("utf-8", "replace")
