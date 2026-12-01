"""Start one throw-away container per run via the Docker CLI.

Isolation per run: no network, read-only root filesystem, non-root user, all capabilities
dropped, no privilege escalation, memory (no swap), CPU and process limits, a small tmpfs as
the only writable place, and a wall-clock timeout after which the container is killed. The
job's files arrive as a tar on stdin; nothing from the host is mounted.
"""

from __future__ import annotations

import asyncio
import io
import tarfile
import time
import uuid

from runner.config import RunnerSettings
from runner.models import RunRequest, RunResult

KILL_GRACE_S = 5


def build_tar(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        dirs: set[str] = set()
        for path, content in sorted(files.items()):
            parts = path.split("/")
            for i in range(1, len(parts)):
                d = "/".join(parts[:i])
                if d not in dirs:
                    info = tarfile.TarInfo(d)
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    tar.addfile(info)
                    dirs.add(d)
            data = content.encode()
            info = tarfile.TarInfo(path)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def docker_args(settings: RunnerSettings, request: RunRequest, name: str) -> list[str]:
    args = [
        settings.docker_bin,
        "run",
        "--rm",
        "-i",
        "--name",
        name,
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        f"/work:rw,exec,nosuid,nodev,size={settings.work_size_mb}m,uid=65534,gid=65534,mode=0700",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=16m,uid=65534,gid=65534,mode=0700",  # noqa: S108 - container path
        "--user",
        "65534:65534",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--memory",
        f"{settings.memory_mb}m",
        "--memory-swap",
        f"{settings.memory_mb}m",
        "--cpus",
        str(settings.cpus),
        "--pids-limit",
        str(settings.pids_limit),
        "--ulimit",
        "nofile=256:256",
        "--ulimit",
        "fsize=33554432:33554432",
        "--label",
        "map.sandbox=1",
        "--log-driver",
        "none",
    ]
    if settings.runtime:
        args += ["--runtime", settings.runtime]
    args.append(settings.image)
    args.append(request.mode)
    if request.mode == "execute":
        args += [request.entrypoint or "", *request.args]  # entrypoint validated by RunRequest
    elif request.mode == "test":
        args += request.args
    return args


async def _read_capped(stream: asyncio.StreamReader, limit: int) -> tuple[bytes, bool]:
    kept = bytearray()
    truncated = False
    while chunk := await stream.read(65536):
        room = limit - len(kept)
        if room > 0:
            kept += chunk[:room]
        if len(chunk) > room:
            truncated = True  # keep draining so the process never blocks on a full pipe
    return bytes(kept), truncated


async def run_in_container(settings: RunnerSettings, request: RunRequest) -> RunResult:
    name = f"map-run-{uuid.uuid4().hex}"
    timeout = min(request.timeout_s, settings.max_timeout_s)
    started = time.monotonic()
    proc = await asyncio.create_subprocess_exec(
        *docker_args(settings, request, name),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    if proc.stdin is None or proc.stdout is None or proc.stderr is None:  # pragma: no cover
        raise RuntimeError("subprocess pipes were not created")
    proc.stdin.write(build_tar(request.files))
    await proc.stdin.drain()
    proc.stdin.close()
    readers = asyncio.gather(
        _read_capped(proc.stdout, settings.max_output_bytes),
        _read_capped(proc.stderr, settings.max_output_bytes),
    )
    timed_out = False
    try:
        (out, out_t), (err, err_t) = await asyncio.wait_for(
            asyncio.shield(readers), timeout=timeout
        )
        code = await proc.wait()
    except TimeoutError:
        timed_out = True
        await kill(settings, name)
        try:
            (out, out_t), (err, err_t) = await asyncio.wait_for(readers, timeout=KILL_GRACE_S)
        except TimeoutError:
            proc.kill()
            out, out_t, err, err_t = b"", False, b"", False
        code = await proc.wait()
    # 137 = SIGKILL (OOM killer or our kill); 125 = docker itself failed to start the container.
    killed = timed_out or code == 137
    return RunResult(
        exit_code=None if timed_out else code,
        stdout=out.decode("utf-8", "replace"),
        stderr=err.decode("utf-8", "replace"),
        stdout_truncated=out_t,
        stderr_truncated=err_t,
        timed_out=timed_out,
        killed=killed,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


async def kill(settings: RunnerSettings, name: str) -> None:
    proc = await asyncio.create_subprocess_exec(
        settings.docker_bin,
        "kill",
        name,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await proc.wait()
