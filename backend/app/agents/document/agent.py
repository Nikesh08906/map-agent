"""Document Agent: summarises documents and extracts fields, each backed by a checked quote.

Long documents are read in windows; each window yields key points and field values with a
verbatim quote. Code then checks every quote against the source text: a quote that isn't in
the cited chunk makes the point ``uncertain`` and adds a warning.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from app.agents.base import Agent, AgentContext
from app.agents.contracts import AgentOutputBase, Claim, Evidence
from app.agents.document import prompts
from app.core.states import AgentRole, FileType
from app.providers.types import Message
from app.tools.base import ToolError
from app.tools.document_tools import (
    Chunk,
    ImageMetaInput,
    ImageMetaTool,
    KnowledgeSearchTool,
    ReadDocumentInput,
    ReadDocumentTool,
)

WINDOW_CHARS = 24_000
MAX_WINDOWS_PER_DOC = 8
MAX_DOC_CHARS = WINDOW_CHARS * MAX_WINDOWS_PER_DOC


class FieldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)


class DocumentAgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objective: str = Field(min_length=3, max_length=4000)
    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    fields: list[FieldRequest] = Field(default_factory=list, max_length=30)


class QuotedPoint(BaseModel):
    text: str = Field(max_length=1000)
    quote: str = Field(max_length=600)
    chunk: int


class FieldValue(BaseModel):
    name: str
    value: str | None = Field(default=None, max_length=2000)
    quote: str | None = Field(default=None, max_length=600)
    chunk: int | None = None


class WindowNotes(BaseModel):
    key_points: list[QuotedPoint] = Field(default_factory=list, max_length=15)
    fields: list[FieldValue] = Field(default_factory=list, max_length=30)


class DocSummary(BaseModel):
    title: str = Field(max_length=300)
    summary: str = Field(max_length=3000)


class ExtractedField(BaseModel):
    name: str
    value: str | None
    quote: str | None
    ref: str | None
    verified: bool


class DocumentResult(BaseModel):
    file_id: uuid.UUID
    name: str
    file_type: FileType
    title: str | None
    summary: str
    key_points: list[Claim]
    fields: list[ExtractedField]
    chunks_read: int
    total_chunks: int
    metadata: dict[str, Any]


class DocumentAgentOutput(AgentOutputBase):
    documents: list[DocumentResult]


_SPACE = re.compile(r"\s+")


def normalise(text: str) -> str:
    return _SPACE.sub(" ", text).strip().casefold().replace("“", '"').replace("”", '"')


def quote_found(quote: str, chunk_text: str) -> bool:
    q = normalise(quote).strip(" .…\"'")
    return len(q) >= 3 and q in normalise(chunk_text)


def chunk_ref(file_id: uuid.UUID, chunk: Chunk) -> str:
    extra = ";".join(
        f"{k}={v}"
        for k, v in sorted(chunk.span.items())
        if k in ("page", "paragraph", "line", "sheet")
    )
    return f"{file_id}#chunk={chunk.ordinal}" + (f";{extra}" if extra else "")


def windows(chunks: list[Chunk]) -> list[list[Chunk]]:
    out: list[list[Chunk]] = [[]]
    size = 0
    for chunk in chunks:
        if out[-1] and size + len(chunk.text) > WINDOW_CHARS:
            out.append([])
            size = 0
        out[-1].append(chunk)
        size += len(chunk.text)
    return [w for w in out if w]


class DocumentAgent(Agent[DocumentAgentInput, DocumentAgentOutput]):
    role: ClassVar[AgentRole] = AgentRole.DOCUMENT
    name: ClassVar[str] = "Document Agent"
    description: ClassVar[str] = (
        "Reads PDF, Word, text, Markdown and code files; summarises them and extracts "
        "requested fields, each with a quote checked against the source."
    )
    version: ClassVar[str] = "1.0.0"
    allowed_tools: ClassVar[frozenset[str]] = frozenset(
        {ReadDocumentTool.name, ImageMetaTool.name, KnowledgeSearchTool.name}
    )
    input_model = DocumentAgentInput
    output_model = DocumentAgentOutput

    async def run(self, inp: DocumentAgentInput, ctx: AgentContext) -> DocumentAgentOutput:
        warnings: list[str] = []
        limitations: list[str] = []
        documents: list[DocumentResult] = []
        fields_text = "\n".join(f"- {f.name}: {f.description}" for f in inp.fields)
        for file_id in inp.file_ids:
            ctx.cancel.check()
            try:
                doc = await self._read(ctx, file_id)
            except ToolError as exc:
                if exc.code != "no_text":
                    raise
                image = await self._image(ctx, file_id, limitations)
                if image is not None:
                    documents.append(image)
                else:
                    warnings.append(exc.message)
                continue
            name, file_type, chunks, total, metadata = doc
            if total > len(chunks):
                limitations.append(
                    f"{name}: only the first {len(chunks)} of {total} text chunks were read."
                )
            if metadata.get("truncated"):
                limitations.append(f"{name}: the text extracted at upload was truncated.")
            if not chunks:
                warnings.append(f"{name}: no text could be extracted.")
                documents.append(
                    DocumentResult(
                        file_id=file_id,
                        name=name,
                        file_type=file_type,
                        title=None,
                        summary="No text could be extracted.",
                        key_points=[],
                        fields=[],
                        chunks_read=0,
                        total_chunks=total,
                        metadata=metadata,
                    )
                )
                continue
            documents.append(
                await self._analyse(
                    ctx,
                    inp,
                    file_id,
                    name,
                    file_type,
                    chunks,
                    total,
                    metadata,
                    fields_text,
                    warnings,
                )
            )

        claims = [c for d in documents for c in d.key_points]
        summary = (
            f"Read {len(documents)} document(s); {sum(len(d.key_points) for d in documents)} "
            f"key point(s), {sum(1 for c in claims if c.confidence == 'uncertain')} of them "
            "with a quote that could not be found in the source."
        )
        return DocumentAgentOutput(
            summary=summary,
            claims=claims,
            warnings=warnings,
            limitations=limitations,
            documents=documents,
        )

    async def _read(
        self, ctx: AgentContext, file_id: uuid.UUID
    ) -> tuple[str, FileType, list[Chunk], int, dict[str, Any]]:
        chunks: list[Chunk] = []
        start: int | None = 0
        used = 0
        name, file_type, total, metadata = "", FileType.TXT, 0, {}
        while start is not None and used < MAX_DOC_CHARS:
            page = await ctx.tools.invoke(
                ReadDocumentTool,
                ReadDocumentInput(
                    file_id=file_id, start_chunk=start, max_chars=min(60_000, MAX_DOC_CHARS - used)
                ),
            )
            name, file_type, total, metadata = (
                page.name,
                page.file_type,
                page.total_chunks,
                page.metadata,
            )
            chunks.extend(page.chunks)
            used += sum(len(c.text) for c in page.chunks)
            start = page.next_chunk
            if not page.chunks:
                break
        return name, file_type, chunks, total, metadata

    async def _image(
        self, ctx: AgentContext, file_id: uuid.UUID, limitations: list[str]
    ) -> DocumentResult | None:
        try:
            meta = await ctx.tools.invoke(ImageMetaTool, ImageMetaInput(file_id=file_id))
        except ToolError:
            return None
        limitations.append(f"{meta.name}: image content not analysed (metadata only).")
        dims = f"{meta.metadata.get('width')} x {meta.metadata.get('height')}"
        return DocumentResult(
            file_id=file_id,
            name=meta.name,
            file_type=FileType.IMAGE,
            title=None,
            summary=f"Image, {meta.metadata.get('format', 'unknown format')}, {dims} pixels.",
            key_points=[],
            fields=[],
            chunks_read=0,
            total_chunks=0,
            metadata=meta.metadata,
        )

    async def _analyse(
        self,
        ctx: AgentContext,
        inp: DocumentAgentInput,
        file_id: uuid.UUID,
        name: str,
        file_type: FileType,
        chunks: list[Chunk],
        total: int,
        metadata: dict[str, Any],
        fields_text: str,
        warnings: list[str],
    ) -> DocumentResult:
        by_ordinal = {c.ordinal: c for c in chunks}
        points: list[Claim] = []
        found_fields: dict[str, ExtractedField] = {}
        notes_for_reduce: list[dict[str, Any]] = []
        for window in windows(chunks):
            ctx.cancel.check()
            text = "\n\n".join(f"[chunk {c.ordinal}]\n{c.text}" for c in window)
            notes = (
                await ctx.llm.structured(
                    self.role,
                    [
                        Message("system", prompts.SYSTEM),
                        Message(
                            "user", prompts.window_prompt(inp.objective, name, fields_text, text)
                        ),
                    ],
                    WindowNotes,
                )
            ).value
            for p in notes.key_points:
                chunk = by_ordinal.get(p.chunk)
                ok = chunk is not None and quote_found(p.quote, chunk.text)
                if not ok:
                    warnings.append(
                        f"{name}: a quote for “{p.text[:80]}” was not found in the source."
                    )
                points.append(
                    Claim(
                        text=p.text,
                        evidence=[
                            Evidence(
                                kind="file",
                                ref=chunk_ref(file_id, chunk) if chunk else f"{file_id}",
                                excerpt=p.quote,
                            )
                        ],
                        confidence="supported" if ok else "uncertain",
                    )
                )
                notes_for_reduce.append({"point": p.text, "verified": ok})
            for f in notes.fields:
                if f.value is None:
                    continue
                chunk = by_ordinal.get(f.chunk) if f.chunk is not None else None
                ok = bool(chunk and f.quote and quote_found(f.quote, chunk.text))
                current = found_fields.get(f.name)
                if current is None or (ok and not current.verified):
                    found_fields[f.name] = ExtractedField(
                        name=f.name,
                        value=f.value,
                        quote=f.quote,
                        ref=chunk_ref(file_id, chunk) if chunk else None,
                        verified=ok,
                    )
        requested = [f.name for f in inp.fields]
        fields = [
            found_fields.get(n)
            or ExtractedField(name=n, value=None, quote=None, ref=None, verified=False)
            for n in requested
        ]
        ctx.cancel.check()
        digest = (
            await ctx.llm.structured(
                self.role,
                [
                    Message("system", prompts.SYSTEM),
                    Message(
                        "user",
                        prompts.reduce_prompt(inp.objective, name, json.dumps(notes_for_reduce)),
                    ),
                ],
                DocSummary,
            )
        ).value
        return DocumentResult(
            file_id=file_id,
            name=name,
            file_type=file_type,
            title=digest.title,
            summary=digest.summary,
            key_points=points,
            fields=fields,
            chunks_read=len(chunks),
            total_chunks=total,
            metadata=metadata,
        )
