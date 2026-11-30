"""Research Agent with stand-ins for the search API, DNS and web pages, and a scripted model.

Checks the machinery: both web steps wait for approval of the exact batch, a re-run reuses
checkpoints instead of repeating web calls or model calls, quotes are checked against the
fetched text, and claims cite only verified findings. Says nothing about real search quality.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.agents.base import AgentContext, MemoryCheckpoints
from app.agents.research.agent import ResearchAgent, ResearchAgentInput
from app.core.states import ProviderName
from app.providers.catalog import ModelCatalog
from app.providers.client import LLMClient
from app.providers.mock import MockProvider
from app.providers.types import ChatRequest
from app.services.catalog import agent_catalogue
from app.tools.base import ApprovalRequiredError
from tests.conftest import MakeToolEnv

PAGES = {
    "solar.test": (
        "<title>Solar report 2025</title><p>Global solar capacity grew by 32 percent in 2025, "
        "led by China and India.</p>"
    ),
    "wind.test": "<title>Wind</title><p>Offshore wind additions slowed in 2025.</p>",
}
ADDRESSES = {"solar.test": ["93.184.215.14"], "wind.test": ["93.184.215.15"]}


class Web:
    def __init__(self) -> None:
        self.searches: list[str] = []
        self.fetches: list[str] = []

    def search(self, request: httpx.Request) -> httpx.Response:
        query = request.url.params["q"]
        self.searches.append(query)
        return httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {"title": "Solar", "url": "https://solar.test/r", "description": "cap"},
                        {"title": "Wind", "url": "https://wind.test/w", "description": "wind"},
                        {"title": "Meta", "url": "http://metadata.test/", "description": "x"},
                    ]
                }
            },
        )

    def page(self, request: httpx.Request) -> httpx.Response:
        host = request.headers["host"]
        self.fetches.append(host)
        return httpx.Response(200, headers={"content-type": "text/html"}, content=PAGES[host])

    async def resolve(self, host: str, port: int) -> list[str]:
        if host == "metadata.test":
            return ["169.254.169.254"]
        return ADDRESSES[host]


def model(req: ChatRequest) -> str:
    prompt = req.messages[-1].content
    if "Write up to" in prompt:
        return json.dumps({"queries": ["solar capacity growth 2025", "solar capacity growth 2025"]})
    if "Choose up to" in prompt:
        return json.dumps({"results": [1, 3, 99]})  # 99 doesn't exist; 3 is internal
    if "Source [S1]" in prompt:
        return json.dumps(
            {
                "findings": [
                    {
                        "text": "Solar capacity grew 32% in 2025.",
                        "quote": "Global solar capacity grew by 32 percent in 2025",
                    },
                    {"text": "Solar doubled.", "quote": "capacity doubled in 2025"},  # invented
                ]
            }
        )
    if "Verified findings" in prompt:
        assert "doubled" not in prompt  # unverified findings never reach the synthesis
        return json.dumps(
            {
                "answer": "Solar capacity grew 32% in 2025.",
                "claims": [
                    {"text": "Global solar capacity grew 32% in 2025.", "findings": [1]},
                    {"text": "It will triple by 2030.", "findings": []},
                ],
                "gaps": ["Regional breakdown beyond China and India."],
            }
        )
    return json.dumps({"findings": []})


async def test_research_waits_for_approvals_and_checks_quotes(tool_env: MakeToolEnv) -> None:
    env = await tool_env({})
    web = Web()
    env.runtime.settings = env.runtime.settings.model_copy(
        update={"search_provider": "brave", "search_api_key": SecretStr("key")}
    )
    env.runtime.search_transport = httpx.MockTransport(web.search)
    env.runtime.web_transport = httpx.MockTransport(web.page)
    env.runtime.web_resolver = web.resolve
    mock = MockProvider(handler=model)
    llm = LLMClient({ProviderName.MOCK: mock}, ModelCatalog({"default": ["MOCK:m"]}))
    approved: set[str] = set()

    class Grants:
        async def is_approved(self, tool: str, params_hash: str) -> bool:
            return params_hash in approved

    agent = ResearchAgent()
    checkpoints = MemoryCheckpoints()

    def ctx() -> AgentContext:
        return AgentContext(
            owner_id=env.runtime.owner_id,
            task_id=env.runtime.task_id,
            tools=env.context(allowed=agent.allowed_tools, approvals=Grants()),
            llm=llm,
            checkpoints=checkpoints,
        )

    inp = ResearchAgentInput(question="How fast did solar capacity grow in 2025?")
    with pytest.raises(ApprovalRequiredError) as first:
        await agent.run(inp, ctx())
    assert first.value.tool == "web.search"
    assert first.value.summary["queries"] == ["solar capacity growth 2025"]  # deduplicated
    assert web.searches == []
    approved.add(first.value.params_hash)

    with pytest.raises(ApprovalRequiredError) as second:
        await agent.run(inp, ctx())
    assert second.value.tool == "web.fetch"
    assert second.value.summary["urls"] == ["https://solar.test/r", "http://metadata.test/"]
    assert web.fetches == []
    approved.add(second.value.params_hash)

    out = await agent.run(inp, ctx())
    assert web.searches == ["solar capacity growth 2025"]  # not repeated by the re-runs
    assert web.fetches == ["solar.test"]  # the internal address was never contacted
    plan_calls = [c for c in mock.calls if "Write up to" in c.messages[-1].content]
    assert len(plan_calls) == 1

    s1, s2 = out.sources
    assert s1.title == "Solar report 2025" and s1.sha256
    assert s2.error is not None and "private or reserved" in s2.error
    real, invented = out.findings
    assert real.verified and not invented.verified
    assert len(out.claims) == 1
    claim = out.claims[0]
    assert claim.evidence[0].ref == "https://solar.test/r"
    assert claim.evidence[0].excerpt == "Global solar capacity grew by 32 percent in 2025"
    assert claim.confidence == "supported"
    assert any("was not found there" in w for w in out.warnings)
    assert any("uncited statement" in w for w in out.warnings)
    assert out.gaps == ["Regional breakdown beyond China and India."]


async def test_research_is_unavailable_without_a_search_key(tool_env: MakeToolEnv) -> None:
    env = await tool_env({})
    settings = env.runtime.settings
    catalog = ModelCatalog({"default": ["MOCK:m"]})
    info: dict[str, Any] = {a.role: a for a in agent_catalogue(settings, catalog)}
    assert info["RESEARCH"].implemented
    assert not info["RESEARCH"].available
