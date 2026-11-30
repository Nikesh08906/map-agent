"""Owner-scoped reads of extracted document text (knowledge_chunks)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import KnowledgeChunk


@dataclass(frozen=True, slots=True)
class ChunkHit:
    file_id: uuid.UUID
    ordinal: int
    text: str
    span: dict[str, Any]
    rank: float
    headline: str


class KnowledgeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def chunks(
        self, owner_id: uuid.UUID, file_id: uuid.UUID, *, start: int = 0, limit: int = 200
    ) -> tuple[list[KnowledgeChunk], int]:
        total = (
            await self.session.execute(
                select(func.count()).where(
                    KnowledgeChunk.owner_id == owner_id, KnowledgeChunk.file_id == file_id
                )
            )
        ).scalar_one()
        rows = (
            await self.session.execute(
                select(KnowledgeChunk)
                .where(
                    KnowledgeChunk.owner_id == owner_id,
                    KnowledgeChunk.file_id == file_id,
                    KnowledgeChunk.ordinal >= start,
                )
                .order_by(KnowledgeChunk.ordinal)
                .limit(limit)
            )
        ).scalars()
        return list(rows), int(total)

    async def search(
        self,
        owner_id: uuid.UUID,
        query: str,
        *,
        file_ids: list[uuid.UUID] | None,
        limit: int,
    ) -> list[ChunkHit]:
        ts = func.websearch_to_tsquery("english", query)
        rank = func.ts_rank_cd(KnowledgeChunk.search, ts)
        headline = func.ts_headline(
            "english",
            KnowledgeChunk.text,
            ts,
            "MaxFragments=2, MaxWords=30, MinWords=10, StartSel=«, StopSel=»",
        )
        stmt = (
            select(KnowledgeChunk, rank.label("rank"), headline.label("headline"))
            .where(KnowledgeChunk.owner_id == owner_id, KnowledgeChunk.search.op("@@")(ts))
            .order_by(rank.desc(), KnowledgeChunk.file_id, KnowledgeChunk.ordinal)
            .limit(limit)
        )
        if file_ids is not None:
            stmt = stmt.where(KnowledgeChunk.file_id.in_(file_ids))
        rows = (await self.session.execute(stmt)).all()
        return [
            ChunkHit(c.file_id, c.ordinal, c.text, c.source_span, float(r), str(h))
            for c, r, h in rows
        ]
