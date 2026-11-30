"""Escape tests against real containers. Needs Docker and the sandbox image
(``docker build -t map-sandbox-python:0.1.0 sandbox-runner/images/python``)."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from runner.config import RunnerSettings
from runner.docker_exec import run_in_container
from runner.models import RunRequest

IMAGE = "map-sandbox-python:0.1.0"


def _image_available() -> bool:
    if shutil.which("docker") is None:
        return False
    probe = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, check=False)
    return probe.returncode == 0


pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(
        not os.environ.get("SANDBOX_REQUIRE_DOCKER") and not _image_available(),
        reason="Docker or sandbox image not available",
    ),
]

SETTINGS = RunnerSettings(token="t" * 40, image=IMAGE, memory_mb=256, pids_limit=64)  # type: ignore[arg-type]


async def run(code: str, timeout_s: int = 30, **kw: object) -> tuple[int | None, str, str, object]:
    req = RunRequest(
        mode="execute", files={"main.py": code}, entrypoint="main.py", timeout_s=timeout_s
    )
    result = await run_in_container(RunnerSettings(**{**SETTINGS.model_dump(), **kw}), req)  # type: ignore[arg-type]
    return result.exit_code, result.stdout, result.stderr, result


async def test_runs_code_as_nobody() -> None:
    code, out, _, _ = await run("import os; print(os.getuid(), os.getgid())")
    assert code == 0
    assert out.strip() == "65534 65534"


async def test_network_is_blocked() -> None:
    code, out, _, _ = await run(
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('1.1.1.1', 53), timeout=3)\n"
        "    print('connected')\n"
        "except OSError as e:\n"
        "    print('blocked', e.errno)\n"
        "print([i for i in socket.if_nameindex()])\n"
    )
    assert code == 0
    assert "blocked" in out
    assert "eth0" not in out  # only loopback exists


async def test_root_filesystem_is_read_only() -> None:
    code, out, _, _ = await run(
        "import errno\n"
        "for p in ('/usr/evil', '/etc/passwd', '/home/x'):\n"
        "    try:\n"
        "        open(p, 'a').write('x'); print('WROTE', p)\n"
        "    except OSError as e:\n"
        "        print('denied', p, errno.errorcode[e.errno])\n"
        "open('/work/ok.txt', 'w').write('fine'); print('work ok')\n"
    )
    assert code == 0
    assert "WROTE" not in out
    assert out.count("denied") == 3
    assert "work ok" in out


async def test_no_secrets_in_environment() -> None:
    code, out, _, _ = await run("import os; print(sorted(os.environ))")
    assert code == 0
    for word in ("TOKEN", "SECRET", "PASSWORD", "DATABASE", "MAP_", "SANDBOX_", "API_KEY"):
        assert word not in out
    # Only the image's own variables (GPG_KEY is the public Python release key id).
    names = set(eval(out))  # noqa: S307 - our own output from the line above
    assert names <= {
        "GPG_KEY",
        "HOME",
        "HOSTNAME",
        "LANG",
        "OLDPWD",
        "PATH",
        "PIP_NO_CACHE_DIR",
        "PWD",
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONUNBUFFERED",
        "PYTHON_SHA256",
        "PYTHON_VERSION",
    }


async def test_memory_limit_kills() -> None:
    _, _, _, result = await run("x = bytearray(600 * 1024 * 1024); print('allocated')")
    assert result.killed or result.exit_code != 0  # type: ignore[attr-defined]
    assert "allocated" not in result.stdout  # type: ignore[attr-defined]


async def test_timeout_kills() -> None:
    code, _, _, result = await run("while True: pass", timeout_s=3)
    assert result.timed_out and result.killed  # type: ignore[attr-defined]
    assert code is None
    assert result.duration_ms < 15000  # type: ignore[attr-defined]


async def test_process_limit() -> None:
    _, out, _, _ = await run(
        "import os\n"
        "n = 0\n"
        "try:\n"
        "    for _ in range(500):\n"
        "        if os.fork() == 0:\n"
        "            import time; time.sleep(30); os._exit(0)\n"
        "        n += 1\n"
        "except OSError:\n"
        "    pass\n"
        "print('forked', n, flush=True)\n"
        "os._exit(0)\n",
        timeout_s=20,
    )
    forked = int(out.split()[-1])
    assert forked < 64


async def test_output_is_capped() -> None:
    _, out, _, result = await run("print('x' * 1_000_000)", max_output_bytes=4096)
    assert len(out) == 4096
    assert result.stdout_truncated  # type: ignore[attr-defined]


async def test_lint_and_tests_modes() -> None:
    lint = await run_in_container(SETTINGS, RunRequest(mode="lint", files={"a.py": "import os\n"}))
    assert lint.exit_code == 0
    assert '"code":"F401"' in lint.stdout.replace(" ", "")
    tests = await run_in_container(
        SETTINGS,
        RunRequest(
            mode="test",
            files={
                "calc.py": "def add(a, b):\n    return a + b\n",
                "test_calc.py": "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n\ndef test_bad():\n    assert add(2, 2) == 5\n",
            },
        ),
    )
    assert tests.exit_code == 1
    assert "1 failed, 1 passed" in tests.stdout
