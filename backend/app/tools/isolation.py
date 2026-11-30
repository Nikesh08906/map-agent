"""Run a module of this codebase in a separate, resource-limited Python process.

Used for work on untrusted *data* (document parsing, dataframe operations): a hostile or
pathological input can exhaust memory or CPU inside a library, so it runs in a fresh
``python -I`` process with a resident-memory watchdog, a CPU-time limit, few file
descriptors, a capped file size, an empty environment (no secrets) and a wall-clock timeout.

Memory: the parent samples the child's resident set (``/proc/<pid>/status``) and kills it
when it passes ``memory_mb``. An address-space limit alone is not usable here because native
libraries (Arrow, glibc malloc arenas) reserve far more virtual memory than they touch, and
how much varies by machine; so ``RLIMIT_AS`` is only a coarse backstop at several times the
budget, bounding what can be allocated between two samples. This is not a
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
SAMPLE_SECONDS = 0.05
AS_BACKSTOP_FACTOR = 4
AS_BACKSTOP_MIN_MB = 4096


@dataclass(frozen=True, slots=True)
class ProcessOutcome:
    returncode: int | None
    timed_out: bool
    over_memory: bool = False
    stderr_tail: str = ""  # for server logs only; may contain input text, never shown to users

    @property
    def hit_limit(self) -> bool:
        return self.timed_out or self.over_memory or self.returncode in KILLED_BY_LIMIT


def _limits(memory_mb: int, cpu_seconds: int, max_file_mb: int) -> Any:
    def apply() -> None:  # runs in the child between fork and exec
        mem = max(memory_mb * AS_BACKSTOP_FACTOR, AS_BACKSTOP_MIN_MB) * 1024 * 1024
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
        "ARROW_DEFAULT_MEMORY_POOL": "system",
        "MALLOC_ARENA_MAX": "2",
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
    watchdog = asyncio.create_task(_watch_memory(process, memory_mb))
    try:
        await asyncio.wait_for(process.wait(), timeout=timeout_s + 5)
    except TimeoutError:
        process.kill()
        await process.wait()
        return ProcessOutcome(returncode=None, timed_out=True, stderr_tail=_tail(err_path))
    finally:
        watchdog.cancel()
    over = watchdog.done() and not watchdog.cancelled() and watchdog.result()
    return ProcessOutcome(
        returncode=process.returncode,
        timed_out=False,
        over_memory=bool(over),
        stderr_tail=_tail(err_path),
    )


def resident_mb(pid: int) -> float | None:
    try:
        status = Path(f"/proc/{pid}/status").read_text()
    except OSError:
        return None
    for line in status.splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    return None


async def _watch_memory(process: asyncio.subprocess.Process, memory_mb: int) -> bool:
    """Kills the child once its resident memory passes the budget. True if it did."""
    while process.returncode is None:
        rss = resident_mb(process.pid)
        if rss is not None and rss > memory_mb:
            process.kill()
            return True
        await asyncio.sleep(SAMPLE_SECONDS)
    return False


def _tail(path: Path, limit: int = 2000) -> str:
    try:
        data = path.read_bytes()[-limit:]
    except OSError:
        return ""
    return data.decode("utf-8", "replace")
