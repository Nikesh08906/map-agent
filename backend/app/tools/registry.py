"""All tools by name. New tools are added here and nowhere else."""

from __future__ import annotations

from typing import Any

from app.tools.base import Tool
from app.tools.code_tools import ExecuteTool, LintTool, ReadSourceTool, RunTestsTool
from app.tools.data_tools import (
    AggregateTool,
    AnomalyTool,
    CleanTool,
    GetComputationTool,
    ProfileTool,
    QueryTool,
    RankTool,
    ReadTabularTool,
    RecomputeTool,
)
from app.tools.document_tools import ImageMetaTool, KnowledgeSearchTool, ReadDocumentTool
from app.tools.viz_tools import RenderTool
from app.tools.web_tools import WebFetchTool, WebSearchTool

TOOL_CLASSES: tuple[type[Tool[Any, Any]], ...] = (
    ReadTabularTool,
    ReadDocumentTool,
    ImageMetaTool,
    KnowledgeSearchTool,
    ProfileTool,
    CleanTool,
    AggregateTool,
    RankTool,
    AnomalyTool,
    QueryTool,
    RecomputeTool,
    GetComputationTool,
    ReadSourceTool,
    LintTool,
    RunTestsTool,
    ExecuteTool,
    WebSearchTool,
    WebFetchTool,
    RenderTool,
)


def build_tools() -> dict[str, Tool[Any, Any]]:
    tools = {cls.name: cls() for cls in TOOL_CLASSES}
    if len(tools) != len(TOOL_CLASSES):
        raise RuntimeError("duplicate tool name")
    return tools
