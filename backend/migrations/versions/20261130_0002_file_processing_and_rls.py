"""file processing and row level security

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-30 05:26:10.414366
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Defence in depth: rows of user-owned tables are only visible to the user named in the
# transaction-local setting app.user_id (set by the API after authentication), or to trusted
# background workers that set app.bypass_rls. FORCE applies the policy to the table owner too.
# Superusers and roles with BYPASSRLS are exempt by PostgreSQL design, so production must
# connect with an ordinary role (see docs/security/README.md).
RLS_TABLES = [
    "tasks",
    "files",
    "knowledge_chunks",
    "workflows",
    "workflow_events",
    "approval_requests",
    "results",
    "artifacts",
    "model_usage",
]
POLICY = (
    "current_setting('app.bypass_rls', true) = 'on' "
    "OR owner_id = nullif(current_setting('app.user_id', true), '')::uuid"
)


def upgrade() -> None:
    op.add_column("files", sa.Column("scan_detail", sa.String(length=255), nullable=True))
    op.add_column("files", sa.Column("parent_file_id", sa.Uuid(), nullable=True))
    op.add_column(
        "files",
        sa.Column("processing_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("files", sa.Column("lease_owner", sa.String(length=128), nullable=True))
    op.add_column("files", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("files", sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "ix_files_processing_queue",
        "files",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('UPLOADED', 'PROCESSING') AND deleted_at IS NULL"),
    )
    op.create_foreign_key(
        op.f("fk_files_parent_file_id_files"), "files", "files", ["parent_file_id"], ["id"]
    )

    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY owner_isolation ON {table} USING ({POLICY}) WITH CHECK ({POLICY})"
        )


def downgrade() -> None:
    for table in RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS owner_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.drop_constraint(op.f("fk_files_parent_file_id_files"), "files", type_="foreignkey")
    op.drop_index(
        "ix_files_processing_queue",
        table_name="files",
        postgresql_where=sa.text("status IN ('UPLOADED', 'PROCESSING') AND deleted_at IS NULL"),
    )
    op.drop_column("files", "processed_at")
    op.drop_column("files", "lease_expires_at")
    op.drop_column("files", "lease_owner")
    op.drop_column("files", "processing_attempts")
    op.drop_column("files", "parent_file_id")
    op.drop_column("files", "scan_detail")
