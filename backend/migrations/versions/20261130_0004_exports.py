"""exports: durable jobs that render a result to PDF, DOCX, CSV or JSON

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-30 19:00:00

Additive only: a new table (with the same row-level security policy as the other
user-owned tables) and a new enum type.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY = (
    "current_setting('app.bypass_rls', true) = 'on' "
    "OR owner_id = nullif(current_setting('app.user_id', true), '')::uuid"
)
STATUS = postgresql.ENUM(
    "PENDING", "RUNNING", "DONE", "FAILED", "EXPIRED", name="export_status", create_type=False
)


def upgrade() -> None:
    STATUS.create(op.get_bind(), checkfirst=False)
    op.create_table(
        "exports",
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        sa.Column("format", sa.String(length=8), nullable=False),
        sa.Column("status", STATUS, nullable=False),
        sa.Column("on_demand", sa.Boolean(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("artifact_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "format IN ('pdf', 'docx', 'csv', 'json')", name=op.f("ck_exports_format_known")
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name=op.f("fk_exports_owner_id_users")),
        sa.ForeignKeyConstraint(
            ["result_id"], ["results.id"], name=op.f("fk_exports_result_id_results")
        ),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], name=op.f("fk_exports_task_id_tasks")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exports")),
    )
    op.create_index("ix_exports_result_id", "exports", ["result_id"], unique=False)
    op.create_index(
        "ix_exports_queue",
        "exports",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('PENDING', 'RUNNING')"),
    )
    op.execute("ALTER TABLE exports ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE exports FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY owner_isolation ON exports USING ({POLICY}) WITH CHECK ({POLICY})")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS owner_isolation ON exports")
    op.drop_index(
        "ix_exports_queue",
        table_name="exports",
        postgresql_where=sa.text("status IN ('PENDING', 'RUNNING')"),
    )
    op.drop_index("ix_exports_result_id", table_name="exports")
    op.drop_table("exports")
    STATUS.drop(op.get_bind(), checkfirst=False)
