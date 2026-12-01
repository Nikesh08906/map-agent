"""Research Agent: searches the web, reads sources, and answers with checked citations.

Steps, each checkpointed so a re-run after an approval (or a crash) continues instead of
asking the model again or repeating web calls: plan queries -> web.search (approval) ->
choose sources -> web.fetch (approval) -> extract quoted findings per page -> code checks
every quote against the fetched text -> synthesise claims that cite verified findings only.
"""

from __future__ import annotations

import json
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from app.agents.base import Agent, AgentContext
from app.agents.contracts import AgentOutputBase, Claim, Evidence
from app.agents.quotes import quote_found
from app.agents.research import prompts
from app.core.config import Settings
from app.core.states import AgentRole
from app.providers.types import Message
from app.tools.web_tools import WebFetchInput, WebFetchTool, WebSearchInput, WebSearchTool

PAGE_CHARS = 20_000  # of each page's text sent to the model and kept in the checkpoint


class ResearchAgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=4000)
    max_queries: int = Field(default=3, ge=1, le=5)
    max_sources: int = Field(default=4, ge=1, le=8)


class QueryPlan(BaseModel):
    queries: list[str] = Field(min_length=1, max_length=5)


class SourceChoice(BaseModel):
    results: list[int] = Field(default_factory=list, max_length=8)  # the N of [RN]


class PageFinding(BaseModel):
    text: str = Field(max_length=1000)
    quote: str = Field(max_length=600)


class PageNotes(BaseModel):
    findings: list[PageFinding] = Field(default_factory=list, max_length=10)


class CitedStatement(BaseModel):
    text: str = Field(max_length=1500)
    findings: list[int] = Field(default_factory=list, max_length=10)  # the N of [FN]


class Synthesis(BaseModel):
    answer: str = Field(max_length=4000)
    claims: list[CitedStatement] = Field(default_factory=list, max_length=20)
    gaps: list[str] = Field(default_factory=list, max_length=10)


class Source(BaseModel):
    id: str  # S1, S2, ...
    url: str
    final_url: str | None
    title: str | None
    fetched_at: str | None
    sha256: str | None
    error: str | None = None


class Finding(BaseModel):
    id: str  # F1, F2, ...
    source: str
    text: str
    quote: str
    verified: bool


class ResearchAgentOutput(AgentOutputBase):
    question: str
    answer: str
    queries: list[str]
    sources: list[Source]
    findings: list[Finding]
    gaps: list[str]


class ResearchAgent(Agent[ResearchAgentInput, ResearchAgentOutput]):
    role: ClassVar[AgentRole] = AgentRole.RESEARCH
    name: ClassVar[str] = "Research Agent"
    description: ClassVar[str] = (
        "Searches the web, reads the best sources and answers with quotes that are checked "
        "against the pages. You approve each search and each batch of pages first."
    )
    version: ClassVar[str] = "1.0.0"
    allowed_tools: ClassVar[frozenset[str]] = frozenset({WebSearchTool.name, WebFetchTool.name})
    input_model = ResearchAgentInput
    output_model = ResearchAgentOutput

    @classmethod
    def unavailable_reason(cls, settings: Settings) -> str | None:
        if not (settings.search_provider and settings.search_api_key):
            return "No web search API key is configured."
        return None

    async def run(self, inp: ResearchAgentInput, ctx: AgentContext) -> ResearchAgentOutput:
        warnings: list[str] = []
        limitations: list[str] = [
            "Only the sources found and read here were used; other sources may differ."
        ]

        plan = await self._step(
            ctx,
            "research-plan",
            QueryPlan,
            prompts.plan_prompt(inp.question, inp.max_queries),
        )
        queries = list(dict.fromkeys(q.strip() for q in plan.queries if q.strip()))
        queries = queries[: inp.max_queries]

        saved = await ctx.checkpoints.get("research-search")
        if saved is None:
            ctx.cancel.check()
            result = await ctx.tools.invoke(WebSearchTool, WebSearchInput(queries=queries))
            saved = result.model_dump(mode="json")
            await ctx.checkpoints.put("research-search", saved)
        hits: list[dict[str, Any]] = []
        seen: set[str] = set()
        for group in saved["results"]:
            if group.get("error"):
                warnings.append(f"Search for {group['query']!r} failed: {group['error']}")
            for hit in group["hits"]:
                if hit["url"] not in seen:
                    seen.add(hit["url"])
                    hits.append(hit)
        if not hits:
            return self._empty(inp, queries, warnings, limitations, "The searches found nothing.")

        listing = json.dumps(
            [
                {"n": f"R{i + 1}", "title": h["title"], "url": h["url"], "snippet": h["snippet"]}
                for i, h in enumerate(hits)
            ],
            ensure_ascii=False,
        )
        choice = await self._step(
            ctx,
            "research-selection",
            SourceChoice,
            prompts.select_prompt(inp.question, listing, inp.max_sources),
        )
        picked = [hits[n - 1] for n in dict.fromkeys(choice.results) if 1 <= n <= len(hits)]
        picked = picked[: inp.max_sources] or hits[: inp.max_sources]

        pages = await ctx.checkpoints.get("research-pages")
        if pages is None:
            ctx.cancel.check()
            fetched = await ctx.tools.invoke(
                WebFetchTool, WebFetchInput(urls=[h["url"] for h in picked])
            )
            pages = {"pages": []}
            for item in fetched.pages:
                page = item.page
                pages["pages"].append(
                    {
                        "url": item.url,
                        "error": item.error,
                        "final_url": page.final_url if page else None,
                        "title": page.title if page else None,
                        "fetched_at": page.fetched_at.isoformat() if page else None,
                        "sha256": page.sha256 if page else None,
                        "truncated": (page.truncated or len(page.text) > PAGE_CHARS)
                        if page
                        else False,
                        "text": page.text[:PAGE_CHARS] if page else "",
                    }
                )
            await ctx.checkpoints.put("research-pages", pages)

        sources: list[Source] = []
        findings: list[Finding] = []
        for i, page in enumerate(pages["pages"]):
            sid = f"S{i + 1}"
            sources.append(
                Source(
                    id=sid,
                    url=page["url"],
                    final_url=page["final_url"],
                    title=page["title"],
                    fetched_at=page["fetched_at"],
                    sha256=page["sha256"],
                    error=page["error"],
                )
            )
            if page["error"]:
                warnings.append(f"Could not read {page['url']}: {page['error']}")
                continue
            if not page["text"]:
                continue
            if page["truncated"]:
                limitations.append(f"Only the first part of {page['url']} was read.")
            notes = await self._step(
                ctx,
                f"research-notes-{i}",
                PageNotes,
                prompts.extract_prompt(
                    inp.question, sid, page["title"] or page["url"], page["text"]
                ),
            )
            for f in notes.findings:
                ok = quote_found(f.quote, page["text"])
                if not ok:
                    warnings.append(f"A quote attributed to {page['url']} was not found there.")
                findings.append(
                    Finding(
                        id=f"F{len(findings) + 1}",
                        source=sid,
                        text=f.text,
                        quote=f.quote,
                        verified=ok,
                    )
                )

        verified = [f for f in findings if f.verified]
        if not verified:
            return self._empty(
                inp,
                queries,
                warnings,
                limitations,
                "No checked findings answer the question.",
                sources=sources,
                findings=findings,
            )

        by_source = {s.id: s for s in sources}
        listing = json.dumps(
            [{"n": f.id, "source": f.source, "text": f.text, "quote": f.quote} for f in verified],
            ensure_ascii=False,
        )
        synthesis = await self._step(
            ctx, "research-synthesis", Synthesis, prompts.synthesis_prompt(inp.question, listing)
        )
        by_number = {int(f.id[1:]): f for f in verified}
        claims: list[Claim] = []
        for statement in synthesis.claims:
            cited = [by_number[n] for n in dict.fromkeys(statement.findings) if n in by_number]
            if not cited:
                warnings.append(f"Dropped an uncited statement: {statement.text[:120]!r}")
                continue
            claims.append(
                Claim(
                    text=statement.text,
                    evidence=[
                        Evidence(
                            kind="url",
                            ref=(by_source[f.source].final_url or by_source[f.source].url)[:500],
                            excerpt=f.quote,
                        )
                        for f in cited
                    ],
                    # Quotes are checked; whether they imply the statement is the
                    # Verification Agent's call, so this is "supported", not "verified".
                    confidence="supported",
                )
            )
        read = sum(1 for s in sources if not s.error)
        return ResearchAgentOutput(
            summary=f"Answered from {read} source(s) with {len(claims)} cited claim(s).",
            claims=claims,
            warnings=warnings,
            limitations=limitations,
            question=inp.question,
            answer=synthesis.answer,
            queries=queries,
            sources=sources,
            findings=findings,
            gaps=synthesis.gaps,
        )

    async def _step[M: BaseModel](
        self, ctx: AgentContext, key: str, model: type[M], prompt: str
    ) -> M:
        saved = await ctx.checkpoints.get(key)
        if saved is not None:
            return model.model_validate(saved)
        ctx.cancel.check()
        value = (
            await ctx.llm.structured(
                self.role, [Message("system", prompts.SYSTEM), Message("user", prompt)], model
            )
        ).value
        await ctx.checkpoints.put(key, value.model_dump(mode="json"))
        return value

    def _empty(
        self,
        inp: ResearchAgentInput,
        queries: list[str],
        warnings: list[str],
        limitations: list[str],
        reason: str,
        *,
        sources: list[Source] | None = None,
        findings: list[Finding] | None = None,
    ) -> ResearchAgentOutput:
        return ResearchAgentOutput(
            summary=reason,
            warnings=warnings,
            limitations=limitations,
            question=inp.question,
            answer="",
            queries=queries,
            sources=sources or [],
            findings=findings or [],
            gaps=[inp.question],
        )
