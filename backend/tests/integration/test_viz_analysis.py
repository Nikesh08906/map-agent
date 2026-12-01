"""Visualization and Analysis agents with a scripted model (no real model)."""

from __future__ import annotations

import json
import uuid

from app.agents.analysis.agent import AnalysisAgent, AnalysisAgentInput, EvidenceItem
from app.agents.base import AgentContext
from app.agents.quotes import number_supported, numbers_in
from app.agents.visualization.agent import VisualizationAgent, VisualizationAgentInput
from app.core.states import ProviderName
from app.providers.catalog import ModelCatalog
from app.providers.client import LLMClient
from app.providers.mock import MockProvider
from app.tools.data.specs import AggregateSpec, Metric
from app.tools.data_tools import AggregateInput, AggregateTool, ReadTabularInput, ReadTabularTool
from app.tools.workspace import Workspace
from tests.conftest import MakeToolEnv
from tests.fixtures.samples import SALES_CSV


def _llm(reply: object) -> tuple[LLMClient, MockProvider]:
    mock = MockProvider(handler=lambda req: json.dumps(reply))
    return LLMClient({ProviderName.MOCK: mock}, ModelCatalog({"default": ["MOCK:m"]})), mock


async def test_visualization_draws_from_the_computation(tool_env: MakeToolEnv) -> None:
    env = await tool_env({"sales.csv": SALES_CSV})
    loaded = await env.tools.invoke(
        ReadTabularTool, ReadTabularInput(file_id=uuid.UUID(env.file_ids["sales.csv"]))
    )
    comp = (
        await env.tools.invoke(
            AggregateTool,
            AggregateInput(
                dataset_id=loaded.dataset.id,
                spec=AggregateSpec(
                    group_by=["region"], metrics=[Metric(column="revenue", fn="sum")]
                ),
                description="Revenue by region",
            ),
        )
    ).computation
    llm, mock = _llm(
        {
            "charts": [
                {"table": 1, "type": "bar", "x": "region", "y": ["sum_revenue"], "title": "Rev"},
                {"table": 1, "type": "bar", "x": "region", "y": ["profit"]},  # no such column
                {"table": 1, "type": "pie", "x": "region", "y": ["sum_revenue"]},
                {"table": 7, "type": "bar", "x": "a", "y": ["b"]},
            ]
        }
    )
    agent = VisualizationAgent()
    out = await agent.run(
        VisualizationAgentInput(
            objective="Compare regions", computation_ids=[comp.id], max_charts=4
        ),
        AgentContext(
            owner_id=env.runtime.owner_id,
            task_id=env.runtime.task_id,
            tools=env.context(allowed=agent.allowed_tools),
            llm=llm,
        ),
    )
    assert '"sum_revenue"' in mock.calls[0].messages[-1].content
    (chart,) = out.charts
    assert chart.computation_id == comp.id
    assert chart.points == len(comp.result["rows"])
    values = {v["x"]: v["y"] for v in chart.vega_lite["data"]["values"]}
    assert values["East"] == 5000  # the number pandas computed, not one the model wrote
    svg = await Workspace(env.runtime).chart_svg(chart.id)
    assert svg.startswith("<svg") and "Rev" in svg
    assert len(out.warnings) == 3
    assert out.claims[0].evidence[0].ref == str(comp.id)


async def test_analysis_requires_citations_and_known_numbers(tool_env: MakeToolEnv) -> None:
    env = await tool_env({})
    evidence = [
        EvidenceItem(text="East has sum_revenue = 5,000, the highest.", confidence="verified"),
        EvidenceItem(text="1 of 7 revenue values is an outlier.", confidence="verified"),
        EvidenceItem(text="A blog says demand is shifting west.", confidence="uncertain"),
    ]
    llm, _ = _llm(
        {
            "insights": [
                {"text": "East leads with 5000 in revenue.", "evidence": [1]},
                {"text": "East is 40% ahead of West.", "evidence": [1]},  # invented figure
                {"text": "Demand may move west.", "evidence": [3]},
                {"text": "Prices will rise.", "evidence": []},
                {"text": "Unknown item.", "evidence": [9]},
            ],
            "recommendations": [
                {
                    "text": "Check the outlier before planning.",
                    "evidence": [2],
                    "priority": "high",
                    "rationale": "1 of 7 values could skew totals.",
                }
            ],
            "open_questions": ["What drives East's lead?"],
        }
    )
    agent = AnalysisAgent()
    out = await agent.run(
        AnalysisAgentInput(objective="What should we do next?", evidence=evidence),
        AgentContext(
            owner_id=env.runtime.owner_id,
            task_id=env.runtime.task_id,
            tools=env.context(allowed=agent.allowed_tools),
            llm=llm,
        ),
    )
    leads, invented, west = out.insights
    assert leads.confidence == "supported"
    assert leads.evidence[0].ref == "E1"
    assert invented.confidence == "uncertain"
    assert west.confidence == "uncertain"  # rests on uncertain evidence
    assert any("Numbers not in the cited evidence (40)" in w for w in out.warnings)
    assert sum("uncited statement" in w for w in out.warnings) == 2
    assert out.recommendations[0].priority == "high"
    assert out.open_questions == ["What drives East's lead?"]


def test_number_extraction() -> None:
    assert numbers_in("Revenue rose 12.5% to 1,590 in 2025 (+3)") == {"12.5", "1590", "2025", "3"}
    assert numbers_in("Q3 and v2 are labels") == set()
    assert numbers_in("totals 1590.0 and 5,000.50") == {"1590", "5000.5"}
    assert number_supported("33.3", {"33.333333"})
    assert number_supported("1590", {"1590"})
    assert not number_supported("34", {"33.333333"})
