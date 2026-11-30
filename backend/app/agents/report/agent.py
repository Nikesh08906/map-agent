"""Report Agent: the final report, built from checked claims only.

The model drafts the structure and wording; code enforces that every paragraph cites known
claims and contains no number absent from them (otherwise the paragraph is dropped with a
warning), adds the sources section from the claims' evidence, marks unverified results, and
renders Markdown. PDF and DOCX come from the same document in Phase 9.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.base import Agent, AgentContext
from app.agents.contracts import AgentOutputBase, Claim, Evidence
from app.agents.quotes import unsupported_numbers
from app.agents.report import profiles, prompts
from app.core.states import AgentRole, Domain, VerificationStatus
from app.providers.types import Message

_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>#|~!])")


class ChartInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(max_length=100, pattern=r"^[A-Za-z0-9-]+$")
    title: str = Field(default="", max_length=200)


class ReportAgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objective: str = Field(min_length=3, max_length=4000)
    verification_status: VerificationStatus | None = None
    claims: list[Claim] = Field(min_length=1, max_length=300)
    charts: list[ChartInfo] = Field(default_factory=list, max_length=20)
    limitations: list[str] = Field(default_factory=list, max_length=50)
    domain: Domain | None = None


class DraftParagraph(BaseModel):
    text: str = Field(max_length=3000)
    claims: list[int] = Field(default_factory=list, max_length=30)


class DraftSection(BaseModel):
    heading: str = Field(max_length=200)
    paragraphs: list[DraftParagraph] = Field(default_factory=list, max_length=20)
    charts: list[int] = Field(default_factory=list, max_length=10)


class ReportDraft(BaseModel):
    title: str = Field(max_length=200)
    executive_summary: list[DraftParagraph] = Field(min_length=1, max_length=3)
    sections: list[DraftSection] = Field(default_factory=list, max_length=12)
    recommendations: list[DraftParagraph] = Field(default_factory=list, max_length=10)
    limitations: list[str] = Field(default_factory=list, max_length=15)


class Paragraph(BaseModel):
    text: str
    claims: list[str]  # C1, ...


class Section(BaseModel):
    heading: str
    paragraphs: list[Paragraph]
    charts: list[str]  # chart ids


class SourceEntry(BaseModel):
    claim: str
    text: str
    confidence: Literal["verified", "supported", "uncertain"]
    evidence: list[Evidence]


class ReportDocument(BaseModel):
    title: str
    verified: bool
    executive_summary: list[Paragraph]
    sections: list[Section]
    recommendations: list[Paragraph]
    limitations: list[str]
    sources: list[SourceEntry]


class ReportAgentOutput(AgentOutputBase):
    document: ReportDocument
    markdown: str
    markdown_sha256: str


class ReportAgent(Agent[ReportAgentInput, ReportAgentOutput]):
    role: ClassVar[AgentRole] = AgentRole.REPORT
    name: ClassVar[str] = "Report Agent"
    description: ClassVar[str] = (
        "Writes the final report from checked results. Every paragraph cites its claims, and "
        "the sources section lists the evidence behind them."
    )
    version: ClassVar[str] = "1.1.0"
    allowed_tools: ClassVar[frozenset[str]] = frozenset()
    input_model = ReportAgentInput
    output_model = ReportAgentOutput

    async def run(self, inp: ReportAgentInput, ctx: AgentContext) -> ReportAgentOutput:
        draft = await self._draft(inp, ctx)
        warnings: list[str] = []
        used: list[int] = []

        def paragraph(p: DraftParagraph, where: str, *, summary: bool = False) -> Paragraph | None:
            cited = [n for n in dict.fromkeys(p.claims) if 1 <= n <= len(inp.claims)]
            if not cited:
                warnings.append(f"Dropped an uncited paragraph in {where}: {p.text[:100]!r}")
                return None
            claims = [inp.claims[n - 1] for n in cited]
            missing = unsupported_numbers(p.text, [c.text for c in claims])
            if missing:
                warnings.append(
                    f"Dropped a paragraph in {where} with numbers not in its claims "
                    f"({', '.join(missing)}): {p.text[:100]!r}"
                )
                return None
            if summary and any(c.confidence == "uncertain" for c in claims):
                warnings.append("An executive-summary paragraph rests on an uncertain claim.")
            used.extend(n for n in cited if n not in used)
            return Paragraph(text=_clean(p.text), claims=[f"C{n}" for n in cited])

        summary = [
            q
            for p in draft.executive_summary
            if (q := paragraph(p, "the executive summary", summary=True))
        ]
        sections: list[Section] = []
        for s in draft.sections:
            paras = [q for p in s.paragraphs if (q := paragraph(p, repr(s.heading)))]
            charts = [
                inp.charts[n - 1].id for n in dict.fromkeys(s.charts) if 1 <= n <= len(inp.charts)
            ]
            if paras or charts:
                sections.append(Section(heading=_clean(s.heading), paragraphs=paras, charts=charts))
        recommendations = [
            q for p in draft.recommendations if (q := paragraph(p, "recommendations"))
        ]
        limitations = list(
            dict.fromkeys([*map(_clean, draft.limitations), *map(_clean, inp.limitations)])
        )
        verified = inp.verification_status is VerificationStatus.PASS
        if not verified:
            limitations.insert(0, "These results did not pass verification; treat them with care.")
        if not summary:
            warnings.append("No executive-summary paragraph survived the checks.")
        sources = [
            SourceEntry(
                claim=f"C{n}",
                text=inp.claims[n - 1].text,
                confidence=inp.claims[n - 1].confidence,
                evidence=inp.claims[n - 1].evidence,
            )
            for n in sorted(used)
        ]
        document = ReportDocument(
            title=_clean(draft.title) or "Report",
            verified=verified,
            executive_summary=summary,
            sections=sections,
            recommendations=recommendations,
            limitations=limitations,
            sources=sources,
        )
        titles = {c.id: c.title for c in inp.charts}
        markdown = render_markdown(document, titles)
        return ReportAgentOutput(
            summary=f"Report {document.title!r}: {len(sections)} section(s), "
            f"{len(sources)} cited claim(s).",
            claims=[inp.claims[n - 1] for n in sorted(used)],
            warnings=warnings,
            limitations=limitations,
            document=document,
            markdown=markdown,
            markdown_sha256=hashlib.sha256(markdown.encode()).hexdigest(),
        )

    async def _draft(self, inp: ReportAgentInput, ctx: AgentContext) -> ReportDraft:
        saved = await ctx.checkpoints.get("report-draft")
        if saved is not None:
            return ReportDraft.model_validate(saved)
        claims = json.dumps(
            [
                {"n": f"C{i}", "text": c.text, "confidence": c.confidence}
                for i, c in enumerate(inp.claims, start=1)
            ],
            ensure_ascii=False,
        )
        charts = json.dumps(
            [{"n": f"G{i}", "title": c.title} for i, c in enumerate(inp.charts, start=1)],
            ensure_ascii=False,
        )
        status = inp.verification_status.value if inp.verification_status else "not verified"
        ctx.cancel.check()
        draft = (
            await ctx.llm.structured(
                self.role,
                [
                    Message("system", prompts.SYSTEM),
                    Message(
                        "user",
                        prompts.report_prompt(
                            inp.objective,
                            status,
                            claims,
                            charts,
                            "\n".join(f"- {x}" for x in inp.limitations) or "None given.",
                            profiles.guidance(inp.domain),
                        ),
                    ),
                ],
                ReportDraft,
                max_output_tokens=8000,
            )
        ).value
        await ctx.checkpoints.put("report-draft", draft.model_dump(mode="json"))
        return draft


def _clean(text: str) -> str:
    """One line of plain text (the document keeps plain text; Markdown escaping is applied
    when rendering)."""
    return " ".join(text.split())


def _md(text: str) -> str:
    """Plain text as literal Markdown: every markup character escaped, so model text can't
    create HTML, links, images, headings or tables."""
    return _MD_SPECIAL.sub(r"\\\1", _clean(text))


def _cite(claims: list[str]) -> str:
    return "".join(f"[^{c}]" for c in claims)


def render_markdown(doc: ReportDocument, chart_titles: dict[str, str]) -> str:
    lines = [f"# {_md(doc.title)}", ""]
    if not doc.verified:
        lines += ["> **Not verified.** These results did not pass verification.", ""]
    lines += ["## Summary", ""]
    for p in doc.executive_summary:
        lines += [f"{_md(p.text)} {_cite(p.claims)}", ""]
    for s in doc.sections:
        lines += [f"## {_md(s.heading)}", ""]
        for p in s.paragraphs:
            lines += [f"{_md(p.text)} {_cite(p.claims)}", ""]
        for chart in s.charts:
            title = _md(chart_titles.get(chart, "")) or "Chart"
            lines += [f"![{title}](chart:{chart})", ""]
    if doc.recommendations:
        lines += ["## Recommendations", ""]
        lines += [f"- {_md(p.text)} {_cite(p.claims)}" for p in doc.recommendations]
        lines.append("")
    if doc.limitations:
        lines += ["## Limitations", ""]
        lines += [f"- {_md(x)}" for x in doc.limitations]
        lines.append("")
    for src in doc.sources:
        refs = "; ".join(
            f"{e.kind}: {_md(e.ref)}" + (f' ("{_md(e.excerpt[:200])}")' if e.excerpt else "")
            for e in src.evidence
        )
        lines.append(
            f"[^{src.claim}]: {_md(src.text)} ({src.confidence})"
            + (f". Evidence: {refs}" if refs else "")
        )
    return "\n".join(lines).rstrip() + "\n"
