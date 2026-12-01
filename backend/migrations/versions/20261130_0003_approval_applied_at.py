"""approval requests: when the engine applied the decision

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-30 18:00:00

Additive only: one nullable column and a partial index for the engine's queue of decided,
not yet applied approvals.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "approval_requests",
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_approval_requests_unapplied",
        "approval_requests",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("applied_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_approval_requests_unapplied", table_name="approval_requests")
    op.drop_column("approval_requests", "applied_at")
