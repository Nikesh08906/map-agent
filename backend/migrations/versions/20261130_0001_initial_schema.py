"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-11-30 05:15:44.517624
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Case-insensitive unique emails. Available on Supabase and stock PostgreSQL.
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    op.create_table(
        "agent_definitions",
        sa.Column(
            "role",
            sa.Enum(
                "MANAGER",
                "DATA",
                "DOCUMENT",
                "RESEARCH",
                "ANALYSIS",
                "CODING",
                "VISUALIZATION",
                "VERIFICATION",
                "REPORT",
                name="agent_role",
            ),
            nullable=False,
        ),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("input_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("output_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("allowed_tools", postgresql.ARRAY(sa.String(length=64)), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_definitions")),
        sa.UniqueConstraint("role", "version", name=op.f("uq_agent_definitions_role_version")),
    )
    op.create_table(
        "provider_configs",
        sa.Column(
            "name",
            sa.Enum("GEMINI", "GROQ", "OPENROUTER", "MISTRAL", "MOCK", name="provider_name"),
            nullable=False,
        ),
        sa.Column("base_url", sa.String(length=255), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.Column("timeout_s", sa.Integer(), nullable=False),
        sa.Column("max_retries", sa.Integer(), nullable=False),
        sa.Column("rate_limit_rpm", sa.Integer(), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_configs")),
        sa.UniqueConstraint("name", name=op.f("uq_provider_configs_name")),
    )
    op.create_table(
        "users",
        sa.Column("email", postgresql.CITEXT(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_admin", sa.Boolean(), nullable=False),
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.create_table(
        "audit_logs",
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=64), nullable=True),
        sa.Column("target_id", sa.String(length=64), nullable=True),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_audit_logs_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )
    op.create_index(op.f("ix_audit_logs_action"), "audit_logs", ["action"], unique=False)
    op.create_index(
        "ix_audit_logs_user_id_created_at", "audit_logs", ["user_id", "created_at"], unique=False
    )
    op.create_table(
        "files",
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=127), nullable=False),
        sa.Column(
            "detected_type",
            sa.Enum(
                "PDF",
                "DOCX",
                "TXT",
                "CSV",
                "XLSX",
                "JSON",
                "IMAGE",
                "ZIP",
                "SOURCE_CODE",
                "MARKDOWN",
                name="file_type",
            ),
            nullable=True,
        ),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "UPLOADED",
                "SCANNING",
                "PROCESSING",
                "READY",
                "REJECTED",
                "FAILED",
                name="file_status",
            ),
            nullable=False,
        ),
        sa.Column(
            "scan_status",
            sa.Enum("NOT_SCANNED", "CLEAN", "INFECTED", "ERROR", name="scan_status"),
            nullable=False,
        ),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("extracted_text_key", sa.String(length=255), nullable=True),
        sa.Column("search", postgresql.TSVECTOR(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_files_size_non_negative")),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name=op.f("fk_files_owner_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_files")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_files_storage_key")),
    )
    op.create_index(
        "ix_files_owner_id_created_at", "files", ["owner_id", "created_at"], unique=False
    )
    op.create_index("ix_files_owner_id_sha256", "files", ["owner_id", "sha256"], unique=False)
    op.create_index("ix_files_search", "files", ["search"], unique=False, postgresql_using="gin")
    op.create_table(
        "model_configs",
        sa.Column("provider_id", sa.Uuid(), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("purpose_tags", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("supports_json_schema", sa.Boolean(), nullable=False),
        sa.Column("supports_vision", sa.Boolean(), nullable=False),
        sa.Column("context_window", sa.Integer(), nullable=True),
        sa.Column("input_cost_per_mtok", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("output_cost_per_mtok", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["provider_configs.id"],
            name=op.f("fk_model_configs_provider_id_provider_configs"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_configs")),
        sa.UniqueConstraint(
            "provider_id", "model_name", name=op.f("uq_model_configs_provider_id_model_name")
        ),
    )
    op.create_table(
        "refresh_tokens",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=50), nullable=True),
        sa.Column("replaced_by_id", sa.Uuid(), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by_id"],
            ["refresh_tokens.id"],
            name=op.f("fk_refresh_tokens_replaced_by_id_refresh_tokens"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_refresh_tokens_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refresh_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_refresh_tokens_token_hash")),
    )
    op.create_index(
        op.f("ix_refresh_tokens_family_id"), "refresh_tokens", ["family_id"], unique=False
    )
    op.create_index(op.f("ix_refresh_tokens_user_id"), "refresh_tokens", ["user_id"], unique=False)
    op.create_table(
        "tasks",
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=True),
        sa.Column(
            "domain",
            sa.Enum(
                "IT_SOFTWARE",
                "BANKING_FINANCE",
                "ECOMMERCE",
                "MARKETING",
                "MANUFACTURING",
                "LOGISTICS",
                "GENERAL",
                name="domain",
            ),
            nullable=True,
        ),
        sa.Column("settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "CREATED",
                "QUEUED",
                "RUNNING",
                "WAITING_FOR_APPROVAL",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
                name="task_status",
            ),
            nullable=False,
        ),
        sa.Column("current_workflow_id", sa.Uuid(), nullable=True),
        sa.Column(
            "search",
            postgresql.TSVECTOR(),
            sa.Computed(
                "to_tsvector('english', coalesce(title, '') || ' ' || coalesce(goal, ''))",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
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
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name=op.f("fk_tasks_owner_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tasks")),
    )
    op.create_index(
        "ix_tasks_owner_id_created_at", "tasks", ["owner_id", "created_at"], unique=False
    )
    op.create_index("ix_tasks_owner_id_status", "tasks", ["owner_id", "status"], unique=False)
    op.create_index("ix_tasks_search", "tasks", ["search"], unique=False, postgresql_using="gin")
    op.create_table(
        "archive_entries",
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("entry_path", sa.String(length=1024), nullable=False),
        sa.Column("child_file_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["child_file_id"], ["files.id"], name=op.f("fk_archive_entries_child_file_id_files")
        ),
        sa.ForeignKeyConstraint(
            ["file_id"], ["files.id"], name=op.f("fk_archive_entries_file_id_files")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_archive_entries")),
    )
    op.create_index(
        "uq_archive_entries_file_path", "archive_entries", ["file_id", "entry_path"], unique=True
    )
    op.create_table(
        "knowledge_chunks",
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source_span", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("search", postgresql.TSVECTOR(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["file_id"], ["files.id"], name=op.f("fk_knowledge_chunks_file_id_files")
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_knowledge_chunks_owner_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_chunks")),
        sa.UniqueConstraint("file_id", "ordinal", name=op.f("uq_knowledge_chunks_file_id_ordinal")),
    )
    op.create_index("ix_knowledge_chunks_owner_id", "knowledge_chunks", ["owner_id"], unique=False)
    op.create_index(
        "ix_knowledge_chunks_search",
        "knowledge_chunks",
        ["search"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_table(
        "model_routes",
        sa.Column(
            "agent_role",
            sa.Enum(
                "MANAGER",
                "DATA",
                "DOCUMENT",
                "RESEARCH",
                "ANALYSIS",
                "CODING",
                "VISUALIZATION",
                "VERIFICATION",
                "REPORT",
                name="agent_role",
            ),
            nullable=False,
        ),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("model_config_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["model_config_id"],
            ["model_configs.id"],
            name=op.f("fk_model_routes_model_config_id_model_configs"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_routes")),
        sa.UniqueConstraint(
            "agent_role", "priority", name=op.f("uq_model_routes_agent_role_priority")
        ),
    )
    op.create_table(
        "task_files",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Enum("INPUT", "REFERENCE", name="task_file_role"), nullable=False),
        sa.ForeignKeyConstraint(
            ["file_id"], ["files.id"], name=op.f("fk_task_files_file_id_files")
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_task_files_task_id_tasks")
        ),
        sa.PrimaryKeyConstraint("task_id", "file_id", name=op.f("pk_task_files")),
    )
    op.create_index(op.f("ix_task_files_file_id"), "task_files", ["file_id"], unique=False)
    op.create_table(
        "workflows",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PLANNING",
                "PLANNED",
                "RUNNING",
                "WAITING",
                "VERIFYING",
                "REPORTING",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
                name="workflow_status",
            ),
            nullable=False,
        ),
        sa.Column("plan", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("plan_rationale", sa.Text(), nullable=True),
        sa.Column("replan_of_id", sa.Uuid(), nullable=True),
        sa.Column("repair_rounds", sa.Integer(), nullable=False),
        sa.Column("budget", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("usage_tokens", sa.BigInteger(), nullable=False),
        sa.Column("usage_cost_usd", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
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
            "repair_rounds >= 0", name=op.f("ck_workflows_repair_rounds_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_workflows_owner_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["replan_of_id"], ["workflows.id"], name=op.f("fk_workflows_replan_of_id_workflows")
        ),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], name=op.f("fk_workflows_task_id_tasks")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflows")),
        sa.UniqueConstraint("task_id", "version_no", name=op.f("uq_workflows_task_id_version_no")),
    )
    op.create_index(
        "ix_workflows_active_status",
        "workflows",
        ["status"],
        unique=False,
        postgresql_where=sa.text("status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')"),
    )
    op.create_index(
        "ix_workflows_owner_id_created_at", "workflows", ["owner_id", "created_at"], unique=False
    )
    op.create_table(
        "workflow_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_workflow_events_owner_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"], ["workflows.id"], name=op.f("fk_workflow_events_workflow_id_workflows")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_events")),
    )
    op.create_index(
        "ix_workflow_events_workflow_id_id", "workflow_events", ["workflow_id", "id"], unique=False
    )
    op.create_table(
        "workflow_nodes",
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column(
            "agent_role",
            sa.Enum(
                "MANAGER",
                "DATA",
                "DOCUMENT",
                "RESEARCH",
                "ANALYSIS",
                "CODING",
                "VISUALIZATION",
                "VERIFICATION",
                "REPORT",
                name="agent_role",
            ),
            nullable=False,
        ),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("input_bindings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("tools", postgresql.ARRAY(sa.String(length=64)), nullable=False),
        sa.Column("condition", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("retry_policy", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("timeout_s", sa.Integer(), nullable=False),
        sa.Column("is_system", sa.Boolean(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "READY",
                "RUNNING",
                "WAITING",
                "COMPLETED",
                "FAILED",
                "SKIPPED",
                "CANCELLED",
                name="node_status",
            ),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("output_id", sa.Uuid(), nullable=True),
        sa.Column("superseded_by_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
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
            "attempts >= 0 AND attempts <= max_attempts",
            name=op.f("ck_workflow_nodes_attempts_bounded"),
        ),
        sa.ForeignKeyConstraint(
            ["superseded_by_id"],
            ["workflow_nodes.id"],
            name=op.f("fk_workflow_nodes_superseded_by_id_workflow_nodes"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"], ["workflows.id"], name=op.f("fk_workflow_nodes_workflow_id_workflows")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_nodes")),
        sa.UniqueConstraint("workflow_id", "key", name=op.f("uq_workflow_nodes_workflow_id_key")),
    )
    op.create_index(
        "ix_workflow_nodes_ready",
        "workflow_nodes",
        ["next_run_at"],
        unique=False,
        postgresql_where=sa.text("status = 'READY'"),
    )
    op.create_index(
        "ix_workflow_nodes_running_lease",
        "workflow_nodes",
        ["lease_expires_at"],
        unique=False,
        postgresql_where=sa.text("status = 'RUNNING'"),
    )
    op.create_index(
        op.f("ix_workflow_nodes_workflow_id"), "workflow_nodes", ["workflow_id"], unique=False
    )
    op.create_table(
        "agent_executions",
        sa.Column("node_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column(
            "agent_role",
            sa.Enum(
                "MANAGER",
                "DATA",
                "DOCUMENT",
                "RESEARCH",
                "ANALYSIS",
                "CODING",
                "VISUALIZATION",
                "VERIFICATION",
                "REPORT",
                name="agent_role",
            ),
            nullable=False,
        ),
        sa.Column("agent_version", sa.String(length=32), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "SUSPENDED", name="attempt_status"
            ),
            nullable=False,
        ),
        sa.Column("input", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("error_kind", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("retryable", sa.Boolean(), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["workflow_nodes.id"],
            name=op.f("fk_agent_executions_node_id_workflow_nodes"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_executions")),
        sa.UniqueConstraint(
            "node_id", "attempt_no", name=op.f("uq_agent_executions_node_id_attempt_no")
        ),
    )
    op.create_index(
        op.f("ix_agent_executions_node_id"), "agent_executions", ["node_id"], unique=False
    )
    op.create_table(
        "approval_requests",
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Enum("PLAN", "TOOL_ACTION", name="approval_kind"), nullable=False),
        sa.Column("tool_name", sa.String(length=64), nullable=True),
        sa.Column("action_summary", sa.Text(), nullable=False),
        sa.Column("params_redacted", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("params_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "risk_level", sa.Enum("LOW", "MEDIUM", "HIGH", name="risk_level"), nullable=False
        ),
        sa.Column("risk_description", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING", "APPROVED", "REJECTED", "EXPIRED", "CANCELLED", name="approval_status"
            ),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["workflow_nodes.id"],
            name=op.f("fk_approval_requests_node_id_workflow_nodes"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_approval_requests_owner_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_approval_requests_task_id_tasks")
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflows.id"],
            name=op.f("fk_approval_requests_workflow_id_workflows"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_requests")),
    )
    op.create_index(
        "ix_approval_requests_owner_id_status",
        "approval_requests",
        ["owner_id", "status"],
        unique=False,
    )
    op.create_index(
        "uq_approval_requests_pending_action",
        "approval_requests",
        ["node_id", "params_hash"],
        unique=True,
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.create_table(
        "workflow_edges",
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("from_node_id", sa.Uuid(), nullable=False),
        sa.Column("to_node_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "from_node_id <> to_node_id", name=op.f("ck_workflow_edges_no_self_loop")
        ),
        sa.ForeignKeyConstraint(
            ["from_node_id"],
            ["workflow_nodes.id"],
            name=op.f("fk_workflow_edges_from_node_id_workflow_nodes"),
        ),
        sa.ForeignKeyConstraint(
            ["to_node_id"],
            ["workflow_nodes.id"],
            name=op.f("fk_workflow_edges_to_node_id_workflow_nodes"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"], ["workflows.id"], name=op.f("fk_workflow_edges_workflow_id_workflows")
        ),
        sa.PrimaryKeyConstraint("from_node_id", "to_node_id", name=op.f("pk_workflow_edges")),
    )
    op.create_index(
        op.f("ix_workflow_edges_to_node_id"), "workflow_edges", ["to_node_id"], unique=False
    )
    op.create_index(
        op.f("ix_workflow_edges_workflow_id"), "workflow_edges", ["workflow_id"], unique=False
    )
    op.create_table(
        "agent_outputs",
        sa.Column("execution_id", sa.Uuid(), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=False),
        sa.Column("output_type", sa.String(length=64), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["agent_executions.id"],
            name=op.f("fk_agent_outputs_execution_id_agent_executions"),
        ),
        sa.ForeignKeyConstraint(
            ["node_id"], ["workflow_nodes.id"], name=op.f("fk_agent_outputs_node_id_workflow_nodes")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_outputs")),
        sa.UniqueConstraint("execution_id", name=op.f("uq_agent_outputs_execution_id")),
    )
    op.create_index(op.f("ix_agent_outputs_node_id"), "agent_outputs", ["node_id"], unique=False)
    op.create_table(
        "approval_decisions",
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=False),
        sa.Column(
            "decision", sa.Enum("APPROVE", "REJECT", name="approval_decision_kind"), nullable=False
        ),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_approval_decisions_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["approval_requests.id"],
            name=op.f("fk_approval_decisions_request_id_approval_requests"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_decisions")),
        sa.UniqueConstraint("request_id", name=op.f("uq_approval_decisions_request_id")),
    )
    op.create_table(
        "execution_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=True),
        sa.Column("execution_id", sa.Uuid(), nullable=True),
        sa.Column(
            "level", sa.Enum("DEBUG", "INFO", "WARNING", "ERROR", name="log_level"), nullable=False
        ),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["agent_executions.id"],
            name=op.f("fk_execution_logs_execution_id_agent_executions"),
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["workflow_nodes.id"],
            name=op.f("fk_execution_logs_node_id_workflow_nodes"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"], ["workflows.id"], name=op.f("fk_execution_logs_workflow_id_workflows")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_execution_logs")),
    )
    op.create_index(
        "ix_execution_logs_workflow_id_id", "execution_logs", ["workflow_id", "id"], unique=False
    )
    op.create_table(
        "model_usage",
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=True),
        sa.Column("execution_id", sa.Uuid(), nullable=True),
        sa.Column(
            "provider",
            sa.Enum("GEMINI", "GROQ", "OPENROUTER", "MISTRAL", "MOCK", name="provider_name"),
            nullable=False,
        ),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error_kind", sa.String(length=64), nullable=True),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["agent_executions.id"],
            name=op.f("fk_model_usage_execution_id_agent_executions"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_model_usage_owner_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"], ["workflows.id"], name=op.f("fk_model_usage_workflow_id_workflows")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_usage")),
    )
    op.create_index(
        "ix_model_usage_owner_id_created_at",
        "model_usage",
        ["owner_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_model_usage_workflow_id"), "model_usage", ["workflow_id"], unique=False
    )
    op.create_table(
        "tool_calls",
        sa.Column("execution_id", sa.Uuid(), nullable=False),
        sa.Column("tool_name", sa.String(length=64), nullable=False),
        sa.Column(
            "risk",
            sa.Enum(
                "READ_ONLY",
                "COMPUTE",
                "EXTERNAL_READ",
                "CODE_EXECUTION",
                "EXTERNAL_WRITE",
                name="tool_risk",
            ),
            nullable=False,
        ),
        sa.Column("input_redacted", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("params_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("output_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("approval_request_id", sa.Uuid(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["approval_request_id"],
            ["approval_requests.id"],
            name=op.f("fk_tool_calls_approval_request_id_approval_requests"),
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["agent_executions.id"],
            name=op.f("fk_tool_calls_execution_id_agent_executions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_calls")),
    )
    op.create_index(
        op.f("ix_tool_calls_execution_id"), "tool_calls", ["execution_id"], unique=False
    )
    op.create_table(
        "verification_reports",
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=False),
        sa.Column("execution_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Enum("PASS", "FAIL", name="verification_status"), nullable=False),
        sa.Column("round_no", sa.Integer(), nullable=False),
        sa.Column("checks", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("issues", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("retry_recommendation", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("limitations", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["agent_executions.id"],
            name=op.f("fk_verification_reports_execution_id_agent_executions"),
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["workflow_nodes.id"],
            name=op.f("fk_verification_reports_node_id_workflow_nodes"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflows.id"],
            name=op.f("fk_verification_reports_workflow_id_workflows"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_verification_reports")),
    )
    op.create_index(
        "ix_verification_reports_workflow_id_created_at",
        "verification_reports",
        ["workflow_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "handoffs",
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("from_node_id", sa.Uuid(), nullable=False),
        sa.Column("to_node_id", sa.Uuid(), nullable=False),
        sa.Column("to_execution_id", sa.Uuid(), nullable=False),
        sa.Column("from_output_id", sa.Uuid(), nullable=False),
        sa.Column("binding", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["from_node_id"],
            ["workflow_nodes.id"],
            name=op.f("fk_handoffs_from_node_id_workflow_nodes"),
        ),
        sa.ForeignKeyConstraint(
            ["from_output_id"],
            ["agent_outputs.id"],
            name=op.f("fk_handoffs_from_output_id_agent_outputs"),
        ),
        sa.ForeignKeyConstraint(
            ["to_execution_id"],
            ["agent_executions.id"],
            name=op.f("fk_handoffs_to_execution_id_agent_executions"),
        ),
        sa.ForeignKeyConstraint(
            ["to_node_id"],
            ["workflow_nodes.id"],
            name=op.f("fk_handoffs_to_node_id_workflow_nodes"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"], ["workflows.id"], name=op.f("fk_handoffs_workflow_id_workflows")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_handoffs")),
    )
    op.create_index(
        op.f("ix_handoffs_to_execution_id"), "handoffs", ["to_execution_id"], unique=False
    )
    op.create_table(
        "results",
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("verification_report_id", sa.Uuid(), nullable=True),
        sa.Column(
            "verification_status",
            sa.Enum("PASS", "FAIL", name="verification_status"),
            nullable=True,
        ),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("report", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("delivered", sa.Boolean(), nullable=False),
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
            "NOT delivered OR verification_status = 'PASS'",
            name=op.f("ck_results_delivered_requires_pass"),
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name=op.f("fk_results_owner_id_users")),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], name=op.f("fk_results_task_id_tasks")),
        sa.ForeignKeyConstraint(
            ["verification_report_id"],
            ["verification_reports.id"],
            name=op.f("fk_results_verification_report_id_verification_reports"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"], ["workflows.id"], name=op.f("fk_results_workflow_id_workflows")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_results")),
        sa.UniqueConstraint("workflow_id", name=op.f("uq_results_workflow_id")),
    )
    op.create_index(
        "ix_results_owner_id_created_at", "results", ["owner_id", "created_at"], unique=False
    )
    op.create_index(op.f("ix_results_task_id"), "results", ["task_id"], unique=False)
    op.create_table(
        "artifacts",
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=True),
        sa.Column("result_id", sa.Uuid(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "REPORT_PDF",
                "REPORT_DOCX",
                "REPORT_MD",
                "DATASET_CSV",
                "DATASET_PARQUET",
                "DATASET_JSON",
                "CHART_SVG",
                "CHART_PNG",
                "CODE_PATCH",
                "CODE_FILE",
                "OTHER",
                name="artifact_kind",
            ),
            nullable=False,
        ),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=127), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_artifacts_size_non_negative")),
        sa.ForeignKeyConstraint(
            ["node_id"], ["workflow_nodes.id"], name=op.f("fk_artifacts_node_id_workflow_nodes")
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_artifacts_owner_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["result_id"], ["results.id"], name=op.f("fk_artifacts_result_id_results")
        ),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], name=op.f("fk_artifacts_task_id_tasks")),
        sa.ForeignKeyConstraint(
            ["workflow_id"], ["workflows.id"], name=op.f("fk_artifacts_workflow_id_workflows")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_artifacts")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_artifacts_storage_key")),
    )
    op.create_index(
        "ix_artifacts_owner_id_task_id", "artifacts", ["owner_id", "task_id"], unique=False
    )
    op.create_index(op.f("ix_artifacts_result_id"), "artifacts", ["result_id"], unique=False)


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index(op.f("ix_artifacts_result_id"), table_name="artifacts")
    op.drop_index("ix_artifacts_owner_id_task_id", table_name="artifacts")
    op.drop_table("artifacts")
    op.drop_index(op.f("ix_results_task_id"), table_name="results")
    op.drop_index("ix_results_owner_id_created_at", table_name="results")
    op.drop_table("results")
    op.drop_index(op.f("ix_handoffs_to_execution_id"), table_name="handoffs")
    op.drop_table("handoffs")
    op.drop_index(
        "ix_verification_reports_workflow_id_created_at", table_name="verification_reports"
    )
    op.drop_table("verification_reports")
    op.drop_index(op.f("ix_tool_calls_execution_id"), table_name="tool_calls")
    op.drop_table("tool_calls")
    op.drop_index(op.f("ix_model_usage_workflow_id"), table_name="model_usage")
    op.drop_index("ix_model_usage_owner_id_created_at", table_name="model_usage")
    op.drop_table("model_usage")
    op.drop_index("ix_execution_logs_workflow_id_id", table_name="execution_logs")
    op.drop_table("execution_logs")
    op.drop_table("approval_decisions")
    op.drop_index(op.f("ix_agent_outputs_node_id"), table_name="agent_outputs")
    op.drop_table("agent_outputs")
    op.drop_index(op.f("ix_workflow_edges_workflow_id"), table_name="workflow_edges")
    op.drop_index(op.f("ix_workflow_edges_to_node_id"), table_name="workflow_edges")
    op.drop_table("workflow_edges")
    op.drop_index(
        "uq_approval_requests_pending_action",
        table_name="approval_requests",
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.drop_index("ix_approval_requests_owner_id_status", table_name="approval_requests")
    op.drop_table("approval_requests")
    op.drop_index(op.f("ix_agent_executions_node_id"), table_name="agent_executions")
    op.drop_table("agent_executions")
    op.drop_index(op.f("ix_workflow_nodes_workflow_id"), table_name="workflow_nodes")
    op.drop_index(
        "ix_workflow_nodes_running_lease",
        table_name="workflow_nodes",
        postgresql_where=sa.text("status = 'RUNNING'"),
    )
    op.drop_index(
        "ix_workflow_nodes_ready",
        table_name="workflow_nodes",
        postgresql_where=sa.text("status = 'READY'"),
    )
    op.drop_table("workflow_nodes")
    op.drop_index("ix_workflow_events_workflow_id_id", table_name="workflow_events")
    op.drop_table("workflow_events")
    op.drop_index("ix_workflows_owner_id_created_at", table_name="workflows")
    op.drop_index(
        "ix_workflows_active_status",
        table_name="workflows",
        postgresql_where=sa.text("status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')"),
    )
    op.drop_table("workflows")
    op.drop_index(op.f("ix_task_files_file_id"), table_name="task_files")
    op.drop_table("task_files")
    op.drop_table("model_routes")
    op.drop_index(
        "ix_knowledge_chunks_search", table_name="knowledge_chunks", postgresql_using="gin"
    )
    op.drop_index("ix_knowledge_chunks_owner_id", table_name="knowledge_chunks")
    op.drop_table("knowledge_chunks")
    op.drop_index("uq_archive_entries_file_path", table_name="archive_entries")
    op.drop_table("archive_entries")
    op.drop_index("ix_tasks_search", table_name="tasks", postgresql_using="gin")
    op.drop_index("ix_tasks_owner_id_status", table_name="tasks")
    op.drop_index("ix_tasks_owner_id_created_at", table_name="tasks")
    op.drop_table("tasks")
    op.drop_index(op.f("ix_refresh_tokens_user_id"), table_name="refresh_tokens")
    op.drop_index(op.f("ix_refresh_tokens_family_id"), table_name="refresh_tokens")
    op.drop_table("refresh_tokens")
    op.drop_table("model_configs")
    op.drop_index("ix_files_search", table_name="files", postgresql_using="gin")
    op.drop_index("ix_files_owner_id_sha256", table_name="files")
    op.drop_index("ix_files_owner_id_created_at", table_name="files")
    op.drop_table("files")
    op.drop_index("ix_audit_logs_user_id_created_at", table_name="audit_logs")
    op.drop_index(op.f("ix_audit_logs_action"), table_name="audit_logs")
    op.drop_table("audit_logs")
    op.drop_table("users")
    op.drop_table("provider_configs")
    op.drop_table("agent_definitions")
    op.execute("DROP TYPE IF EXISTS agent_role")
    op.execute("DROP TYPE IF EXISTS provider_name")
    op.execute("DROP TYPE IF EXISTS file_type")
    op.execute("DROP TYPE IF EXISTS file_status")
    op.execute("DROP TYPE IF EXISTS scan_status")
    op.execute("DROP TYPE IF EXISTS domain")
    op.execute("DROP TYPE IF EXISTS task_status")
    op.execute("DROP TYPE IF EXISTS task_file_role")
    op.execute("DROP TYPE IF EXISTS workflow_status")
    op.execute("DROP TYPE IF EXISTS node_status")
    op.execute("DROP TYPE IF EXISTS attempt_status")
    op.execute("DROP TYPE IF EXISTS approval_kind")
    op.execute("DROP TYPE IF EXISTS risk_level")
    op.execute("DROP TYPE IF EXISTS approval_status")
    op.execute("DROP TYPE IF EXISTS approval_decision_kind")
    op.execute("DROP TYPE IF EXISTS tool_risk")
    op.execute("DROP TYPE IF EXISTS log_level")
    op.execute("DROP TYPE IF EXISTS verification_status")
    op.execute("DROP TYPE IF EXISTS artifact_kind")
