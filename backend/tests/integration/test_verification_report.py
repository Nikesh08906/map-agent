"""Verification and Report agents, fed with real Data Agent output and a scripted model."""

from __future__ import annotations

import json
import uuid
from typing import Any

from app.agents.base import AgentContext
from app.agents.contracts import Claim, Evidence
from app.agents.data.agent import DataAgent, DataAgentInput
from app.agents.report.agent import ChartInfo, ReportAgent, ReportAgentInput
from app.agents.verification.agent import (
    ClaimToCheck,
    VerificationAgent,
    VerificationAgentInput,
)
from app.core.states import AgentRole, ProviderName, VerificationStatus
from app.providers.catalog import ModelCatalog
from app.providers.client import LLMClient
from app.providers.mock import MockProvider
from app.tools.workspace import Workspace
from tests.conftest import MakeToolEnv
from tests.fixtures.samples import SALES_CSV
from tests.integration.test_agents import DATA_PLAN


def _llm(reply: Any) -> tuple[LLMClient, MockProvider]:
    mock = MockProvider(handler=lambda req: json.dumps(reply))
    return LLMClient({ProviderName.MOCK: mock}, ModelCatalog({"default": ["MOCK:m"]})), mock


def _ctx(env: Any, agent: Any, llm: LLMClient) -> AgentContext:
    return AgentContext(
        owner_id=env.runtime.owner_id,
        task_id=env.runtime.task_id,
        tools=env.context(allowed=agent.allowed_tools),
        llm=llm,
    )


async def _data_claims(env: Any) -> list[Claim]:
    llm, _ = _llm(DATA_PLAN)
    agent = DataAgent()
    out = await agent.run(
        DataAgentInput(
            objective="Which regions sell best?",
            file_ids=[uuid.UUID(env.file_ids["sales.csv"])],
        ),
        _ctx(env, agent, llm),
    )
    return [c for c in out.claims if c.evidence and c.evidence[0].kind == "computation"]


async def test_data_agent_claims_pass_the_deterministic_checks(tool_env: MakeToolEnv) -> None:
    env = await tool_env({"sales.csv": SALES_CSV})
    claims = await _data_claims(env)
    assert len(claims) >= 3
    llm, _ = _llm({"verdicts": [{"criterion": 1, "verdict": "met", "claims": [1], "reason": "ok"}]})
    agent = VerificationAgent()
    out = await agent.run(
        VerificationAgentInput(
            objective="Find the best-selling region",
            claims=[ClaimToCheck(claim=c, source="DATA") for c in claims],
        ),
        _ctx(env, agent, llm),
    )
    failed = [c for c in out.checks if not c.passed]
    assert failed == [], failed  # every number the Data Agent wrote is in its computation
    assert {c.check for c in out.checks} >= {"recompute", "numbers_match"}
    assert out.status is VerificationStatus.PASS
    assert out.retry_recommendation is None


async def test_tampering_and_gaps_fail_verification(tool_env: MakeToolEnv) -> None:
    env = await tool_env({"sales.csv": SALES_CSV})
    claims = await _data_claims(env)
    east = next(c for c in claims if "first is East" in c.text)
    altered = east.model_copy(update={"text": east.text.replace("5,000", "5,500")})
    no_evidence = Claim(text="Sales will double next year.", confidence="supported")

    # Change a stored computation so that re-running it no longer matches.
    ws = Workspace(env.runtime)
    other = next(c for c in claims if c.evidence[0].ref != east.evidence[0].ref)
    comp = await ws.computation(uuid.UUID(other.evidence[0].ref))
    comp.result["rows"] = comp.result["rows"][:1]
    await ws.rt.store.put_bytes(
        f"users/{env.runtime.owner_id}/tasks/{env.runtime.task_id}/work/computations/{comp.id}.json",
        comp.model_dump_json().encode(),
        "application/json",
    )

    llm, mock = _llm(
        {
            "verdicts": [
                {"criterion": 1, "verdict": "met", "claims": [1], "reason": "East leads."},
                {
                    "criterion": 2,
                    "verdict": "not_met",
                    "claims": [],
                    "reason": "Nothing explains why.",
                    "fix_role": "ANALYSIS",
                    "fix": "Explain the drivers of East's lead.",
                },
                {"criterion": 3, "verdict": "met", "claims": [], "reason": "Looks fine."},
            ]
        }
    )
    agent = VerificationAgent()
    out = await agent.run(
        VerificationAgentInput(
            objective="Find the best-selling region and explain it",
            criteria=["Name the top region", "Explain why it leads", "Give its revenue"],
            claims=[
                ClaimToCheck(claim=east, source="DATA"),
                ClaimToCheck(claim=altered, source="DATA"),
                ClaimToCheck(claim=no_evidence, source="ANALYSIS"),
                ClaimToCheck(claim=other, source="DATA"),
            ],
        ),
        _ctx(env, agent, llm),
    )
    failed = {(c.claim, c.check) for c in out.checks if not c.passed}
    assert failed == {("C2", "numbers_match"), ("C3", "has_evidence"), ("C4", "recompute")}
    assert "5500" in next(c.detail for c in out.checks if c.claim == "C2" and not c.passed)
    assert out.status is VerificationStatus.FAIL
    assert out.blocking_failures == 3
    verdicts = [r.verdict for r in out.criteria]
    assert verdicts == ["met", "not_met", "not_met"]  # "met" without citations is downgraded
    assert out.retry_recommendation is not None
    assert out.retry_recommendation.roles == [AgentRole.ANALYSIS, AgentRole.DATA]
    assert "Problems found by automatic checks" in mock.calls[0].messages[-1].content


CLAIMS = [
    Claim(
        text="East has the highest revenue, 5,000.",
        evidence=[Evidence(kind="computation", ref="c-1", excerpt="sum of revenue")],
        confidence="verified",
    ),
    Claim(
        text="Widget sold 6,700.",
        evidence=[Evidence(kind="url", ref="https://example.com/x", excerpt="Widget sold 6,700")],
        confidence="supported",
    ),
    Claim(text="Demand may shift west.", confidence="uncertain"),
]


async def test_report_cites_claims_and_escapes_model_text(tool_env: MakeToolEnv) -> None:
    env = await tool_env({})
    draft = {
        "title": "Regional <b>sales</b>",
        "executive_summary": [
            {"text": "East leads with 5,000 in revenue.", "claims": [1]},
            {"text": "Revenue will grow 20% next year.", "claims": [1]},  # invented number
        ],
        "sections": [
            {
                "heading": "Products\n# injected",
                "paragraphs": [
                    {"text": "Widget sold 6,700 [click](javascript:alert(x)).", "claims": [2]},
                    {"text": "Everyone loves Widget.", "claims": []},  # uncited
                ],
                "charts": [1, 5],
            }
        ],
        "recommendations": [{"text": "Watch the west.", "claims": [3]}],
        "limitations": ["Small sample."],
    }
    llm, _ = _llm(draft)
    agent = ReportAgent()
    out = await agent.run(
        ReportAgentInput(
            objective="Summarise regional sales",
            verification_status=VerificationStatus.FAIL,
            claims=CLAIMS,
            charts=[ChartInfo(id="0193-abc", title="Revenue by region")],
            limitations=["Only one quarter of data."],
        ),
        _ctx(env, agent, llm),
    )
    doc = out.document
    assert not doc.verified
    assert [p.text for p in doc.executive_summary] == ["East leads with 5,000 in revenue."]
    assert doc.sections[0].charts == ["0193-abc"]
    assert len(doc.sections[0].paragraphs) == 1
    assert [s.claim for s in doc.sources] == ["C1", "C2", "C3"]
    assert sum("Dropped" in w for w in out.warnings) == 2
    assert doc.limitations[0].startswith("These results did not pass verification")

    md = out.markdown
    assert md.startswith("# Regional \\<b\\>sales\\</b\\>\n")
    assert "> **Not verified.**" in md
    assert "## Products \\# injected" in md
    assert "\\[click\\](javascript:alert(x))" in md
    assert "<b>" not in md
    assert "![Revenue by region](chart:0193-abc)" in md
    assert "East leads with 5,000 in revenue. [^C1]" in md
    footnote = "[^C2]: Widget sold 6,700. (supported). Evidence: url: https://example.com/x"
    assert f'{footnote} ("Widget sold 6,700")' in md
    assert out.markdown_sha256 and len(out.markdown_sha256) == 64
