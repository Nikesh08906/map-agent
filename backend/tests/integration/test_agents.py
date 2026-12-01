"""Data and Document agents end to end with a scripted MockProvider (no real model).

These check the agents' deterministic machinery: numbers come from pandas, quotes are
checked against the source. They say nothing about how well a real model chooses operations.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from app.agents.base import AgentContext, AgentInputError
from app.agents.data.agent import DataAgent, DataAgentInput
from app.agents.document.agent import DocumentAgent, DocumentAgentInput, FieldRequest
from app.core.states import ProviderName
from app.providers.catalog import ModelCatalog
from app.providers.client import LLMClient
from app.providers.mock import MockProvider
from app.providers.types import ChatRequest
from tests.conftest import XHR, MakeToolEnv, SignUp
from tests.fixtures.samples import SALES_CSV, pdf_bytes, png_bytes


def _llm(handler: Any) -> tuple[LLMClient, MockProvider]:
    mock = MockProvider(handler=handler)
    return LLMClient({ProviderName.MOCK: mock}, ModelCatalog({"default": ["MOCK:m"]})), mock


def _ctx(env: Any, agent: Any, llm: LLMClient) -> AgentContext:
    return AgentContext(
        owner_id=env.runtime.owner_id,
        task_id=env.runtime.task_id,
        tools=env.context(allowed=agent.allowed_tools),
        llm=llm,
    )


DATA_PLAN = {
    "datasets": [
        {
            "dataset": "D1",
            "clean": {"drop_duplicates": True},
            "aggregations": [
                {"group_by": ["region"], "metrics": [{"column": "revenue", "fn": "sum"}]},
                {"metrics": [{"column": "profit", "fn": "sum"}]},  # no such column
            ],
            "rankings": [{"column": "revenue", "group_by": "product", "top_n": 2}],
            "anomalies": [{"column": "revenue"}],
        },
        {"dataset": "D9", "aggregations": []},
    ],
    "rationale": "Revenue by region and product, plus outliers.",
}


async def test_data_agent_numbers_come_from_computation(tool_env: MakeToolEnv) -> None:
    env = await tool_env({"sales.csv": SALES_CSV})
    llm, mock = _llm(lambda req: json.dumps(DATA_PLAN))
    agent = DataAgent()
    out = await agent.run(
        DataAgentInput(
            objective="Which regions and products sell best?",
            file_ids=[uuid.UUID(env.file_ids["sales.csv"])],
        ),
        _ctx(env, agent, llm),
    )
    # The model saw the schema, never had to produce numbers.
    prompt = mock.calls[0].messages[-1].content
    assert '"revenue"' in prompt
    assert len(mock.calls) == 1

    assert len(out.computations) == 3  # the bad aggregation was skipped
    assert any("profit" in w for w in out.warnings)
    assert any("D9" in w for w in out.warnings)
    texts = [c.text for c in out.claims]
    assert any("8 rows and 5 columns; 1 duplicate rows" in t for t in texts)
    assert any("first is East with sum_revenue = 5,000" in t for t in texts)
    assert any("Widget (6,700); Gadget (1,590)" in t for t in texts)
    assert any("1 of 7 values in revenue" in t for t in texts), (texts, out.warnings)
    computed = [c for c in out.claims if c.evidence[0].kind == "computation"]
    ids = {str(c.id) for c in out.computations}
    assert all(c.evidence[0].ref in ids for c in computed)
    assert len(out.cleaning_changes) == 1
    assert out.plan_rationale.startswith("Revenue")


async def test_data_agent_rejects_non_tabular_input(tool_env: MakeToolEnv) -> None:
    env = await tool_env({"report.pdf": pdf_bytes()})
    llm, mock = _llm(lambda req: "{}")
    agent = DataAgent()
    with pytest.raises(AgentInputError):
        await agent.run(
            DataAgentInput(objective="Analyse", file_ids=[uuid.UUID(env.file_ids["report.pdf"])]),
            _ctx(env, agent, llm),
        )
    assert mock.calls == []


def _document_handler(req: ChatRequest) -> str:
    text = req.messages[-1].content
    if "Notes taken from each part" in text:
        return json.dumps({"title": "Quarterly report", "summary": "Revenue grew."})
    return json.dumps(
        {
            "key_points": [
                {"text": "Revenue grew strongly.", "quote": "revenue grew strongly", "chunk": 0},
                {"text": "Costs fell by half.", "quote": "costs fell by half", "chunk": 0},
            ],
            "fields": [
                {"name": "trend", "value": "growth", "quote": "Quarterly revenue grew", "chunk": 0},
                {"name": "ceo", "value": None},
            ],
        }
    )


async def test_document_agent_checks_quotes(tool_env: MakeToolEnv) -> None:
    env = await tool_env(
        {"report.pdf": pdf_bytes("Quarterly revenue grew strongly"), "chart.png": png_bytes()}
    )
    llm, mock = _llm(_document_handler)
    agent = DocumentAgent()
    out = await agent.run(
        DocumentAgentInput(
            objective="Summarise the results",
            file_ids=[uuid.UUID(env.file_ids["report.pdf"]), uuid.UUID(env.file_ids["chart.png"])],
            fields=[FieldRequest(name="trend"), FieldRequest(name="ceo")],
        ),
        _ctx(env, agent, llm),
    )
    pdf, image = out.documents
    assert pdf.title == "Quarterly report"
    real, fake = pdf.key_points
    assert real.confidence == "supported"
    assert real.evidence[0].ref.endswith("#chunk=0;page=1")
    assert fake.confidence == "uncertain"
    assert any("Costs fell" in w for w in out.warnings)
    fields = {f.name: f for f in pdf.fields}
    assert fields["trend"].value == "growth" and fields["trend"].verified
    assert fields["ceo"].value is None
    assert image.file_type == "IMAGE"
    assert any("image content not analysed" in limit for limit in out.limitations)
    assert len(mock.calls) == 2  # one window + one summary; the image needs no model


async def test_agent_catalogue(sign_up: SignUp, api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/v1/agents")).status_code == 401
    account = await sign_up()
    r = await account.client.get("/api/v1/agents", headers={**account.auth, **XHR})
    assert r.status_code == 200
    items = {a["role"]: a for a in r.json()["items"]}
    assert len(items) == 9
    assert items["DATA"]["implemented"]
    assert not items["DATA"]["available"]  # no provider keys in tests
    assert items["DATA"]["unavailable_reason"] == "No AI provider is configured for it."
    assert "data.aggregate" in items["DATA"]["tools"]
    assert all(a["implemented"] for a in items.values())
    assert items["MANAGER"]["unavailable_reason"] == "No AI provider is configured for it."
