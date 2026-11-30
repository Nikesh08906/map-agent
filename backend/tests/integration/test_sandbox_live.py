"""Backend → real sandbox-runner → Docker. Skipped unless MAP_TEST_SANDBOX_URL and
MAP_TEST_SANDBOX_TOKEN point at a running runner (see docs/security/README.md)."""

from __future__ import annotations

import os

import pytest
from pydantic import SecretStr

from app.core.config import Environment, Settings
from app.tools.sandbox_client import SandboxClient, SandboxRun

URL = os.environ.get("MAP_TEST_SANDBOX_URL")
TOKEN = os.environ.get("MAP_TEST_SANDBOX_TOKEN")
pytestmark = pytest.mark.skipif(not (URL and TOKEN), reason="no sandbox-runner configured")


async def test_real_sandbox_round_trip() -> None:
    settings = Settings(
        environment=Environment.TEST,
        sandbox_url=URL,
        sandbox_token=SecretStr(TOKEN or ""),
        _env_file=None,  # type: ignore[call-arg]
    )
    client = SandboxClient(settings)
    ok = await client.run(
        SandboxRun(
            mode="test",
            files={
                "calc.py": "def add(a, b):\n    return a + b\n",
                "test_calc.py": (
                    "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
                ),
            },
        )
    )
    assert ok.exit_code == 0
    assert "1 passed" in ok.stdout
    net = await client.run(
        SandboxRun(
            mode="execute",
            entrypoint="main.py",
            files={
                "main.py": "import socket\ntry:\n    socket.create_connection(('8.8.8.8', 53), 3)\n"
                "    print('open')\nexcept OSError:\n    print('blocked')\n"
            },
        )
    )
    assert net.stdout.strip() == "blocked"
