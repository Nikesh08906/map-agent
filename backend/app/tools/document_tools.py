"""Read extracted document text, image metadata, and search the user's knowledge index."""

from __future__ import annotations

import uuid
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from app.core.states import FileType, ToolRisk
from app.db.session import set_rls_user
from app.repositories.knowledge import KnowledgeRepository
from app.tools.base import Tool, ToolError, ToolRuntime
from app.tools.workspace import Workspace


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Chunk(BaseModel):
    ordinal: int
    text: str
    span: dict[str, Any]


class ReadDocumentInput(_In):
    file_id: uuid.UUID
    start_chunk: int = Field(default=0, ge=0)
    max_chars: int = Field(default=60_000, ge=1000, le=400_000)


class ReadDocumentOutput(BaseModel):
    file_id: uuid.UUID
    name: str
    file_type: FileType
    metadata: dict[str, Any]
    chunks: list[Chunk]
    total_chunks: int
    next_chunk: int | None  # set when more text remains


class ReadDocumentTool(Tool[ReadDocumentInput, ReadDocumentOutput]):
    name: ClassVar[str] = "file.read_document"
    description: ClassVar[str] = (
        "Extracted text of a document in order, with page/paragraph/line references."
    )
    risk: ClassVar[ToolRisk] = ToolRisk.READ_ONLY
    input_model = ReadDocumentInput
    output_model = ReadDocumentOutput

    async def run(self, inp: ReadDocumentInput, rt: ToolRuntime) -> ReadDocumentOutput:
        file = await Workspace(rt).input_file(inp.file_id)
        if file.detected_type in (FileType.IMAGE, FileType.ZIP):
            raise ToolError("no_text", f"{file.original_name!r} has no extractable text.")
        async with rt.db.sessionmaker() as session:
            set_rls_user(session, rt.owner_id)
            rows, total = await KnowledgeRepository(session).chunks(
                rt.owner_id, file.id, start=inp.start_chunk, limit=1000
            )
        chunks: list[Chunk] = []
        used = 0
        next_chunk: int | None = None
        for row in rows:
            if chunks and used + len(row.text) > inp.max_chars:
                next_chunk = row.ordinal
                break
            chunks.append(Chunk(ordinal=row.ordinal, text=row.text, span=row.source_span))
            used += len(row.text)
        if next_chunk is None and rows and rows[-1].ordinal + 1 < total:
            next_chunk = rows[-1].ordinal + 1
        if file.detected_type is None:  # READY files always have a type; guard anyway
            raise ToolError("no_text", "The file's type is unknown.")
        return ReadDocumentOutput(
            file_id=file.id,
            name=file.original_name,
            file_type=file.detected_type,
            metadata=file.file_metadata,
            chunks=chunks,
            total_chunks=total,
            next_chunk=next_chunk,
        )


class ImageMetaInput(_In):
    file_id: uuid.UUID


class ImageMetaOutput(BaseModel):
    file_id: uuid.UUID
    name: str
    metadata: dict[str, Any]


class ImageMetaTool(Tool[ImageMetaInput, ImageMetaOutput]):
    name: ClassVar[str] = "file.read_image_meta"
    description: ClassVar[str] = "Format, dimensions and basic metadata of an image (no content)."
    risk: ClassVar[ToolRisk] = ToolRisk.READ_ONLY
    input_model = ImageMetaInput
    output_model = ImageMetaOutput

    async def run(self, inp: ImageMetaInput, rt: ToolRuntime) -> ImageMetaOutput:
        file = await Workspace(rt).input_file(inp.file_id)
        if file.detected_type is not FileType.IMAGE:
            raise ToolError("not_image", f"{file.original_name!r} is not an image.")
        return ImageMetaOutput(
            file_id=file.id, name=file.original_name, metadata=file.file_metadata
        )


class KnowledgeSearchInput(_In):
    query: str = Field(min_length=2, max_length=500)
    file_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)
    limit: int = Field(default=10, ge=1, le=50)


class KnowledgeHit(BaseModel):
    file_id: uuid.UUID
    chunk: int
    span: dict[str, Any]
    rank: float
    excerpt: str
    text: str


class KnowledgeSearchOutput(BaseModel):
    hits: list[KnowledgeHit]


class KnowledgeSearchTool(Tool[KnowledgeSearchInput, KnowledgeSearchOutput]):
    name: ClassVar[str] = "knowledge.search"
    description: ClassVar[str] = "Full-text search over this task's documents."
    risk: ClassVar[ToolRisk] = ToolRisk.READ_ONLY
    input_model = KnowledgeSearchInput
    output_model = KnowledgeSearchOutput

    async def run(self, inp: KnowledgeSearchInput, rt: ToolRuntime) -> KnowledgeSearchOutput:
        allowed = rt.allowed_file_ids
        requested = set(inp.file_ids) if inp.file_ids is not None else set(allowed)
        if not requested <= allowed:
            raise ToolError("file_not_allowed", "Search is limited to this task's files.")
        if not requested:
            return KnowledgeSearchOutput(hits=[])
        async with rt.db.sessionmaker() as session:
            set_rls_user(session, rt.owner_id)
            hits = await KnowledgeRepository(session).search(
                rt.owner_id, inp.query, file_ids=sorted(requested), limit=inp.limit
            )
        return KnowledgeSearchOutput(
            hits=[
                KnowledgeHit(
                    file_id=h.file_id,
                    chunk=h.ordinal,
                    span=h.span,
                    rank=h.rank,
                    excerpt=h.headline,
                    text=h.text[:4000],
                )
                for h in hits
            ]
        )
