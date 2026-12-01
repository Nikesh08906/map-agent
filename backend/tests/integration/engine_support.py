"""Shared pieces for workflow engine tests: a scripted model for every agent, plan builders,
and an ``Env`` that runs one task through a real ``Engine`` against Postgres."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.core.config import Settings
from app.core.states import (
    TaskStatus,
    WorkflowStatus,
)
from app.db.session import Database
from app.models import (
    Task,
    Workflow,
    WorkflowEvent,
    WorkflowNode,
)
from app.orchestration.engine import Engine
from app.providers.types import ChatRequest
from tests.conftest import Account
from tests.integration.test_agents import DATA_PLAN

ANALYSE = {
    "insights": [{"text": "East leads on revenue.", "evidence": [2]}],
    "recommendations": [],
    "open_questions": [],
}
CHARTS = {
    "charts": [{"table": 1, "type": "bar", "x": "region", "y": ["sum_revenue"], "title": "Rev"}]
}
VERDICT_PASS = {"verdicts": [{"criterion": 1, "verdict": "met", "claims": [1], "reason": "ok"}]}
VERDICT_FAIL = {
    "verdicts": [
        {
            "criterion": 1,
            "verdict": "not_met",
            "claims": [],
            "reason": "Missing.",
            "fix_role": "DATA",
        }
    ]
}
REPORT = {
    "title": "Sales",
    "executive_summary": [{"text": "Revenue by region was computed.", "claims": [1]}],
    "sections": [{"heading": "Regions", "paragraphs": [], "charts": [1]}],
    "recommendations": [],
    "limitations": [],
}


def plan(*nodes: dict[str, Any], criteria: list[str] | None = None) -> dict[str, Any]:
    return {
        "domain": "ECOMMERCE",
        "rationale": "Test plan.",
        "criteria": criteria or ["Revenue by region is computed."],
        "nodes": list(nodes),
    }


LOAD = {"key": "load", "role": "DATA", "objective": "Compute revenue by region."}
CHART = {"key": "chart", "role": "VISUALIZATION", "objective": "Chart it.", "depends_on": ["load"]}
ANALYSIS = {"key": "analyse", "role": "ANALYSIS", "objective": "Explain.", "depends_on": ["load"]}


@dataclass
class Script:
    manager: list[dict[str, Any]]
    # One verdict for every verification, or one per verification round in order.
    verdict: dict[str, Any] | list[dict[str, Any]] = field(default_factory=lambda: VERDICT_PASS)
    calls: list[str] = field(default_factory=list)
    prompts: list[tuple[str, str]] = field(default_factory=list)  # (agent, last message)

    def __call__(self, req: ChatRequest) -> str:
        system = next(m.content for m in req.messages if "You are the " in m.content)
        role = system.split("You are the ", 1)[1].split(" Agent", 1)[0]
        self.calls.append(role)
        self.prompts.append((role, req.messages[-1].content))
        if role == "Manager":
            return json.dumps(self.manager[min(self.calls.count("Manager"), len(self.manager)) - 1])
        replies = {
            "Data": DATA_PLAN,
            "Visualization": CHARTS,
            "Analysis": ANALYSE,
            "Verification": self.verdict
            if isinstance(self.verdict, dict)
            else self.verdict[min(self.calls.count("Verification"), len(self.verdict)) - 1],
            "Report": REPORT,
        }
        return json.dumps(replies[role])


@dataclass
class Env:
    account: Account
    db: Database
    settings: Settings
    task_id: uuid.UUID
    workflow_id: uuid.UUID
    script: Script
    engine: Engine

    async def run(self, max_ticks: int = 40) -> Workflow:
        for _ in range(max_ticks):
            await self.engine.tick()
            wf = await self.workflow()
            if (
                wf.status
                in (
                    WorkflowStatus.COMPLETED,
                    WorkflowStatus.FAILED,
                    WorkflowStatus.CANCELLED,
                )
                or (await self.task()).status is TaskStatus.WAITING_FOR_APPROVAL
            ):
                return wf
        return await self.workflow()

    async def workflow(self) -> Workflow:
        async with self.db.system_session() as s:
            wf = await s.get(Workflow, self.workflow_id)
            assert wf is not None
            return wf

    async def task(self) -> Task:
        async with self.db.system_session() as s:
            task = await s.get(Task, self.task_id)
            assert task is not None
            return task

    async def nodes(self) -> dict[str, WorkflowNode]:
        async with self.db.system_session() as s:
            rows = await s.execute(
                select(WorkflowNode).where(WorkflowNode.workflow_id == self.workflow_id)
            )
            return {n.key: n for n in rows.scalars()}

    async def rows[M](self, model: type[M], *where: Any) -> list[M]:
        async with self.db.system_session() as s:
            return list((await s.execute(select(model).where(*where))).scalars())

    async def events(self) -> list[WorkflowEvent]:
        return sorted(
            await self.rows(WorkflowEvent, WorkflowEvent.workflow_id == self.workflow_id),
            key=lambda e: e.id,
        )


MakeEnv = Callable[..., Any]
