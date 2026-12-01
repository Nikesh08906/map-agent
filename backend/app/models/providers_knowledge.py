"""AI provider configuration, model usage, and the knowledge (full-text) index.

API keys are never stored in the database; they come from the environment/secret store.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.core.states import AgentRole, ProviderName
from app.db.base import Base, CreatedAtMixin, IdMixin, TimestampMixin, pg_enum


class ProviderConfig(IdMixin, TimestampMixin, Base):
    __tablename__ = "provider_configs"

    name: Mapped[ProviderName] = mapped_column(
        pg_enum(ProviderName, "provider_name"), unique=True, nullable=False
    )
    base_url: Mapped[str] = mapped_column(String(255), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    timeout_s: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    rate_limit_rpm: Mapped[int | None] = mapped_column(Integer)


class ModelConfig(IdMixin, TimestampMixin, Base):
    __tablename__ = "model_configs"
    __table_args__ = (UniqueConstraint("provider_id", "model_name"),)

    provider_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("provider_configs.id"), nullable=False
    )
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    purpose_tags: Mapped[list[str]] = mapped_column(ARRAY(String(32)), nullable=False, default=list)
    supports_json_schema: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    supports_vision: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    context_window: Mapped[int | None] = mapped_column(Integer)
    input_cost_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    output_cost_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ModelRoute(IdMixin, Base):
    """Ordered fallback chain of models per agent role."""

    __tablename__ = "model_routes"
    __table_args__ = (UniqueConstraint("agent_role", "priority"),)

    agent_role: Mapped[AgentRole] = mapped_column(pg_enum(AgentRole, "agent_role"), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    model_config_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_configs.id"), nullable=False
    )


class ModelUsage(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "model_usage"
    __table_args__ = (Index("ix_model_usage_owner_id_created_at", "owner_id", "created_at"),)

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workflows.id"), index=True)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agent_executions.id"))
    provider: Mapped[ProviderName] = mapped_column(
        pg_enum(ProviderName, "provider_name"), nullable=False
    )
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_kind: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(128))


class KnowledgeChunk(IdMixin, CreatedAtMixin, Base):
    """Full-text searchable chunk of a processed file. Embeddings are deferred (A-5)."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("file_id", "ordinal"),
        Index("ix_knowledge_chunks_owner_id", "owner_id"),
        Index("ix_knowledge_chunks_search", "search", postgresql_using="gin"),
    )

    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("files.id"), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source_span: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    search: Mapped[str | None] = mapped_column(TSVECTOR)
