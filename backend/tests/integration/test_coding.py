"""Code tools and the Coding Agent, with a stand-in for the sandbox-runner HTTP API.

The real container isolation is tested in sandbox-runner/tests against Docker; here we check
the backend side: approval gating, checkpoint reuse, diffs, syntax checks and result parsing.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.agents.base import AgentContext, MemoryCheckpoints
from app.agents.coding.agent import CodingAgent, CodingAgentInput, parse_pytest
from app.core.states import ProviderName
from app.providers.catalog import ModelCatalog
from app.providers.client import LLMClient
from app.providers.mock import MockProvider
from app.tools.base import ApprovalRequiredError, ToolError
from app.tools.code_tools import ExecuteInput, ExecuteTool, LintInput, LintTool
from tests.conftest import MakeToolEnv

TOKEN = "s" * 40
CALC = "def add(a, b):\n    return a - b\n"
FIXED = "import os\n\n\ndef add(a, b):\n    return a + b\n"
TESTS = "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"


class FakeRunner:
    """Mimics sandbox-runner's /v1/runs contract."""

    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        job = json.loads(request.content)
        self.jobs.append(job)
        base = {
            "stderr": "",
            "stdout_truncated": False,
            "stderr_truncated": False,
            "timed_out": False,
            "killed": False,
            "duration_ms": 12,
        }
        if job["mode"] == "lint":
            issues = [
                {
                    "filename": f"/work/{p}",
                    "code": "F401",
                    "message": "`os` imported but unused",
                    "location": {"row": 1},
                }
                for p, c in job["files"].items()
                if "import os" in c
            ]
            return httpx.Response(200, json={**base, "exit_code": 0, "stdout": json.dumps(issues)})
        if job["mode"] == "test":
            ok = "return a + b" in job["files"].get("calc.py", "")
            out = "1 passed in 0.01s" if ok else "1 failed in 0.01s"
            return httpx.Response(200, json={**base, "exit_code": 0 if ok else 1, "stdout": out})
        return httpx.Response(200, json={**base, "exit_code": 0, "stdout": "ran\n"})


class Grants:
    def __init__(self) -> None:
        self.approved: set[str] = set()

    async def is_approved(self, tool: str, params_hash: str) -> bool:
        return params_hash in self.approved


async def _env(tool_env: MakeToolEnv, *, sandbox: bool = True) -> tuple[Any, FakeRunner]:
    env = await tool_env({"calc.py": CALC.encode()})
    runner = FakeRunner()
    if sandbox:
        env.runtime.settings = env.runtime.settings.model_copy(
            update={"sandbox_url": "http://sandbox.test", "sandbox_token": SecretStr(TOKEN)}
        )
        env.runtime.sandbox_transport = httpx.MockTransport(runner)
    return env, runner


def _llm(proposal: dict[str, Any]) -> tuple[LLMClient, MockProvider]:
    mock = MockProvider(handler=lambda req: json.dumps(proposal))
    return LLMClient({ProviderName.MOCK: mock}, ModelCatalog({"default": ["MOCK:m"]})), mock


PROPOSAL = {
    "files": [{"path": "calc.py", "content": FIXED}],
    "tests": [{"path": "test_calc.py", "content": TESTS}],
    "findings": [{"severity": "major", "path": "calc.py", "line": 2, "message": "Subtracts."}],
    "explanation": "add() subtracted; fixed and added a test.",
}


async def test_tests_run_only_after_approval_of_the_same_files(tool_env: MakeToolEnv) -> None:
    env, runner = await _env(tool_env)
    llm, mock = _llm(PROPOSAL)
    grants = Grants()
    checkpoints = MemoryCheckpoints()
    agent = CodingAgent()
    file_id = uuid.UUID(env.file_ids["calc.py"])

    def ctx() -> AgentContext:
        return AgentContext(
            owner_id=env.runtime.owner_id,
            task_id=env.runtime.task_id,
            tools=env.context(allowed=agent.allowed_tools, approvals=grants),
            llm=llm,
            checkpoints=checkpoints,
        )

    inp = CodingAgentInput(objective="Fix add()", mode="debug", file_ids=[file_id])
    with pytest.raises(ApprovalRequiredError) as info:
        await agent.run(inp, ctx())
    assert info.value.tool == "code.run_tests"
    assert [f["path"] for f in info.value.summary["files"]] == ["calc.py", "test_calc.py"]
    assert [j["mode"] for j in runner.jobs] == ["lint"]  # nothing executed yet

    grants.approved.add(info.value.params_hash)
    out = await agent.run(inp, ctx())
    assert len(mock.calls) == 1  # the re-run reused the checkpointed proposal
    assert [j["mode"] for j in runner.jobs] == ["lint", "lint", "test"]
    assert out.test_run is not None
    assert (out.test_run.passed, out.test_run.failed, out.test_run.exit_code) == (1, 0, 0)
    assert "-    return a - b" in out.patch
    assert "+    return a + b" in out.patch
    assert "+++ b/test_calc.py" in out.patch
    assert {c.path: c.status for c in out.files} == {
        "calc.py": "modified",
        "test_calc.py": "created",
    }
    assert out.lint_issues[0].code == "F401"
    assert out.lint_issues[0].path == "calc.py"
    assert any("1 passed, 0 failed" in c.text for c in out.claims)


async def test_without_sandbox_nothing_runs(tool_env: MakeToolEnv) -> None:
    env, _ = await _env(tool_env, sandbox=False)
    llm, _ = _llm(PROPOSAL)
    agent = CodingAgent()
    out = await agent.run(
        CodingAgentInput(
            objective="Fix add()", mode="debug", file_ids=[uuid.UUID(env.file_ids["calc.py"])]
        ),
        AgentContext(
            owner_id=env.runtime.owner_id,
            task_id=env.runtime.task_id,
            tools=env.context(allowed=agent.allowed_tools),
            llm=llm,
        ),
    )
    assert out.test_run is None
    assert any("no sandbox is configured" in limit for limit in out.limitations)


async def test_review_mode_unsafe_paths_and_syntax_errors(tool_env: MakeToolEnv) -> None:
    env, _ = await _env(tool_env)
    agent = CodingAgent()
    file_id = uuid.UUID(env.file_ids["calc.py"])

    def ctx(llm: LLMClient) -> AgentContext:
        return AgentContext(
            owner_id=env.runtime.owner_id,
            task_id=env.runtime.task_id,
            tools=env.context(allowed=agent.allowed_tools),
            llm=llm,
        )

    llm, _ = _llm(PROPOSAL)
    review = await agent.run(
        CodingAgentInput(objective="Review", mode="review", file_ids=[file_id], run_tests=False),
        ctx(llm),
    )
    assert review.files == []
    assert review.patch == ""
    assert review.findings[0].message == "Subtracts."

    llm, _ = _llm(
        {
            "files": [
                {"path": "../../etc/cron.d/x", "content": "boom"},
                {"path": "broken.py", "content": "def f(:\n"},
            ],
            "explanation": "",
        }
    )
    out = await agent.run(
        CodingAgentInput(objective="Generate", mode="generate", run_tests=False), ctx(llm)
    )
    assert [c.path for c in out.files] == ["broken.py"]
    assert any("unsupported file path" in w for w in out.warnings)
    assert any(f.severity == "critical" and f.path == "broken.py" for f in out.findings)


async def test_execute_requires_approval_and_lint_does_not(tool_env: MakeToolEnv) -> None:
    env, runner = await _env(tool_env)
    tools = env.context()
    lint = await tools.invoke(LintTool, LintInput(files={"a.py": "import os\n", "notes.md": "x"}))
    assert lint.ran
    assert runner.jobs[-1]["files"] == {"a.py": "import os\n"}  # only Python files linted
    with pytest.raises(ApprovalRequiredError):
        await tools.invoke(
            ExecuteTool, ExecuteInput(files={"main.py": "print(1)"}, entrypoint="main.py")
        )
    with pytest.raises(ToolError) as info:
        await tools.call("code.execute", {"files": {"/etc/passwd": "x"}, "entrypoint": "x"})
    assert info.value.code == "invalid_input"


def test_parse_pytest_summary() -> None:
    assert parse_pytest("...\n3 passed, 1 failed, 2 errors in 0.5s") == (3, 1, 2)
    assert parse_pytest("1 error in 0.1s") == (0, 0, 1)
    assert parse_pytest("") == (0, 0, 0)
