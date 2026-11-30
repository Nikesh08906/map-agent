"""Output types every agent shares: claims must carry evidence."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field

from app.core.states import ArtifactKind


class Evidence(BaseModel):
    kind: Literal["file", "url", "computation", "agent_output"]
    ref: str = Field(max_length=500)  # file_id#chunk=3;page=2, url, computation id, node key
    excerpt: str | None = Field(default=None, max_length=2000)


class Claim(BaseModel):
    text: str = Field(max_length=2000)
    evidence: list[Evidence] = Field(default_factory=list)
    confidence: Literal["verified", "supported", "uncertain"]


class ArtifactRef(BaseModel):
    id: uuid.UUID
    kind: ArtifactKind
    filename: str


class AgentOutputBase(BaseModel):
    summary: str
    claims: list[Claim] = Field(default_factory=list)
    artifacts: list[ArtifactRef] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
