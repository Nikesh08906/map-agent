"""Coding Agent: generates, modifies, reviews, documents, debugs and tests code.

The model proposes files and findings; code checks paths, Python syntax (``ast.parse`` only
parses, never runs), builds unified diffs, lints in the sandbox, and runs tests in the sandbox
after the user approves that exact run. The proposal is checkpointed so the re-run after an
approval executes the same files the user approved.
"""

from __future__ import annotations

import ast
import difflib
import re
import uuid
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.base import Agent, AgentContext, AgentInputError
from app.agents.coding import prompts
from app.agents.contracts import AgentOutputBase, Claim, Evidence
from app.core.states import AgentRole
from app.providers.types import Message
from app.tools.base import ToolError
from app.tools.code_tools import (
    LintInput,
    LintIssue,
    LintTool,
    ReadSourceInput,
    ReadSourceTool,
    RunTestsInput,
    RunTestsTool,
    check_code_path,
)

Mode = Literal["generate", "modify", "review", "test", "document", "debug"]
CHECKPOINT = "coding-proposal"
_SUMMARY = re.compile(r"(\d+) (passed|failed|error|errors|skipped)")


class CodingAgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objective: str = Field(min_length=3, max_length=8000)
    mode: Mode
    file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    run_tests: bool = True


class ProposedFile(BaseModel):
    path: str = Field(max_length=200)
    content: str = Field(max_length=200_000)


class Finding(BaseModel):
    severity: Literal["info", "minor", "major", "critical"]
    path: str | None = None
    line: int | None = None
    message: str = Field(max_length=2000)


class CodeProposal(BaseModel):
    files: list[ProposedFile] = Field(default_factory=list, max_length=50)
    tests: list[ProposedFile] = Field(default_factory=list, max_length=20)
    findings: list[Finding] = Field(default_factory=list, max_length=100)
    explanation: str = Field(max_length=8000)


class FileChange(BaseModel):
    path: str
    status: Literal["created", "modified", "unchanged"]
    content: str


class TestRun(BaseModel):
    exit_code: int | None
    passed: int
    failed: int
    errors: int
    timed_out: bool
    output_tail: str


class CodingAgentOutput(AgentOutputBase):
    mode: Mode
    files: list[FileChange]
    patch: str
    findings: list[Finding]
    lint_issues: list[LintIssue]
    test_run: TestRun | None
    explanation: str


def parse_pytest(stdout: str) -> tuple[int, int, int]:
    counts = {"passed": 0, "failed": 0, "error": 0}
    tail = stdout.strip().splitlines()[-1] if stdout.strip() else ""
    for n, word in _SUMMARY.findall(tail):
        key = "error" if word.startswith("error") else word
        if key in counts:
            counts[key] = int(n)
    return counts["passed"], counts["failed"], counts["error"]


class CodingAgent(Agent[CodingAgentInput, CodingAgentOutput]):
    role: ClassVar[AgentRole] = AgentRole.CODING
    name: ClassVar[str] = "Coding Agent"
    description: ClassVar[str] = (
        "Writes, changes, reviews, documents and debugs code. Lints and runs tests only in "
        "an isolated sandbox, and only after you approve the run."
    )
    version: ClassVar[str] = "1.0.0"
    allowed_tools: ClassVar[frozenset[str]] = frozenset(
        {ReadSourceTool.name, LintTool.name, RunTestsTool.name}
    )
    input_model = CodingAgentInput
    output_model = CodingAgentOutput

    async def run(self, inp: CodingAgentInput, ctx: AgentContext) -> CodingAgentOutput:
        if inp.mode != "generate" and not inp.file_ids:
            raise AgentInputError(f"Mode {inp.mode!r} needs source files.")
        warnings: list[str] = []
        limitations: list[str] = []
        sources: dict[str, str] = {}
        for file_id in inp.file_ids:
            ctx.cancel.check()
            src = await ctx.tools.invoke(ReadSourceTool, ReadSourceInput(file_id=file_id))
            path = _safe_name(src.name, sources)
            sources[path] = src.content

        proposal = await self._proposal(inp, ctx, sources)

        files: dict[str, str] = dict(sources)
        changes: list[FileChange] = []
        for f in [*proposal.files, *proposal.tests]:
            try:
                check_code_path(f.path)
            except ValueError as exc:
                warnings.append(f"Ignored proposed file: {exc}")
                continue
            if inp.mode == "review":
                warnings.append(f"Ignored proposed file {f.path} in review mode.")
                continue
            status: Literal["created", "modified", "unchanged"] = (
                "created"
                if f.path not in sources
                else "unchanged"
                if sources[f.path] == f.content
                else "modified"
            )
            files[f.path] = f.content
            changes.append(FileChange(path=f.path, status=status, content=f.content))

        findings = list(proposal.findings)
        for path, content in files.items():
            if path.endswith(".py"):
                try:
                    ast.parse(content, filename=path)
                except SyntaxError as exc:
                    findings.append(
                        Finding(
                            severity="critical",
                            path=path,
                            line=exc.lineno,
                            message=f"Syntax error: {exc.msg}",
                        )
                    )

        patch = "".join(
            line
            for c in changes
            if c.status != "unchanged"
            for line in difflib.unified_diff(
                sources.get(c.path, "").splitlines(keepends=True),
                c.content.splitlines(keepends=True),
                fromfile=f"a/{c.path}" if c.path in sources else "/dev/null",
                tofile=f"b/{c.path}",
            )
        )

        lint_issues: list[LintIssue] = []
        test_run: TestRun | None = None
        claims: list[Claim] = []
        if not any(p.endswith(".py") for p in files):
            limitations.append("Only Python code is linted and tested in this version.")
        else:
            try:
                lint = await ctx.tools.invoke(LintTool, LintInput(files=files))
                lint_issues = lint.issues
                claims.append(
                    Claim(
                        text=f"ruff reported {len(lint_issues)} issue(s).",
                        evidence=[Evidence(kind="agent_output", ref="lint", excerpt=None)],
                        confidence="verified",
                    )
                )
            except ToolError as exc:
                if exc.code != "sandbox_unavailable":
                    raise
                limitations.append("Code was not linted or tested: no sandbox is configured.")
            else:
                test_paths = sorted(p for p in files if _is_test(p))
                if inp.run_tests and test_paths:
                    ctx.cancel.check()
                    # Raises ApprovalRequiredError the first time; the node waits for approval.
                    run = await ctx.tools.invoke(RunTestsTool, RunTestsInput(files=files))
                    passed, failed, errors = parse_pytest(run.result.stdout)
                    test_run = TestRun(
                        exit_code=run.result.exit_code,
                        passed=passed,
                        failed=failed,
                        errors=errors,
                        timed_out=run.result.timed_out,
                        output_tail=run.result.stdout[-4000:],
                    )
                    outcome = (
                        "timed out"
                        if run.result.timed_out
                        else (f"{passed} passed, {failed} failed, {errors} errors")
                    )
                    claims.append(
                        Claim(
                            text=f"Tests in the sandbox: {outcome} "
                            f"(exit code {run.result.exit_code}).",
                            evidence=[
                                Evidence(
                                    kind="agent_output",
                                    ref="test_run",
                                    excerpt=test_run.output_tail[-500:],
                                )
                            ],
                            confidence="verified",
                        )
                    )
                elif inp.run_tests:
                    limitations.append("No tests were available to run.")

        critical = sum(1 for f in findings if f.severity in ("critical", "major"))
        summary = (
            f"{inp.mode.capitalize()}: {len([c for c in changes if c.status != 'unchanged'])} "
            f"file(s) changed, {len(findings)} finding(s) ({critical} major or critical)"
            + (f", tests {test_run.passed} passed / {test_run.failed} failed" if test_run else "")
            + "."
        )
        return CodingAgentOutput(
            summary=summary,
            claims=claims,
            warnings=warnings,
            limitations=limitations,
            mode=inp.mode,
            files=changes,
            patch=patch,
            findings=findings,
            lint_issues=lint_issues,
            test_run=test_run,
            explanation=proposal.explanation,
        )

    async def _proposal(
        self, inp: CodingAgentInput, ctx: AgentContext, sources: dict[str, str]
    ) -> CodeProposal:
        saved = await ctx.checkpoints.get(CHECKPOINT)
        if saved is not None:
            return CodeProposal.model_validate(saved)
        ctx.cancel.check()
        proposal = (
            await ctx.llm.structured(
                self.role,
                [
                    Message("system", prompts.SYSTEM),
                    Message("user", prompts.user_prompt(inp.mode, inp.objective, sources)),
                ],
                CodeProposal,
                max_output_tokens=16_000,
            )
        ).value
        await ctx.checkpoints.put(CHECKPOINT, proposal.model_dump(mode="json"))
        return proposal


def _is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def _safe_name(name: str, taken: dict[str, str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_.\-]", "_", name.rsplit("/", 1)[-1]) or "file"
    base = base.lstrip(".") or "file"
    candidate, n = base, 1
    while candidate in taken:
        n += 1
        stem, dot, ext = base.partition(".")
        candidate = f"{stem}_{n}{dot}{ext}"
    return candidate
