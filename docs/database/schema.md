# MAP — Database Design (PostgreSQL 16)

Status: **Implemented** (Phase 3) as SQLAlchemy 2.x models in `backend/app/models/` and migration `0001`. Deviations from the Phase 1 draft: `files.metadata` is mapped as `file_metadata` in Python; `agent_executions` gained a `SUSPENDED` attempt status (paused for approval); enums live in `app/core/states.py`; `tasks.current_workflow_id` has no FK constraint (avoids a cycle, maintained by the service layer). Phase 4 (migration `0002`) adds `files.scan_detail`, `parent_file_id` (ZIP members), `processing_attempts`, `lease_owner`, `lease_expires_at`, `processed_at` and the `ix_files_processing_queue` partial index, and enables forced RLS (§9) on every owner-scoped table; see docs/security/README.md for the non-superuser role requirement.

Conventions: `id uuid pk default gen_random_uuid()` (UUIDv7 generated in app for index locality);
`created_at`, `updated_at timestamptz not null default now()`; enums as Postgres enum types
generated from `orchestration/states.py`; JSON payloads as `jsonb` validated by Pydantic before write;
`version int` on state-bearing rows for optimistic concurrency. All FKs `ON DELETE RESTRICT`
unless stated; user deletion is a soft-delete + retention job (no cascading hard deletes without
explicit authorisation, spec rule 21).

## 1. Identity

| Table | Columns (beyond conventions) | Constraints / indexes |
|-------|-----------------------------|-----------------------|
| `users` | email `citext`, password_hash, display_name, is_active, is_admin, email_verified_at, last_login_at, deleted_at | `unique(email)` |
| `refresh_tokens` | user_id→users, family_id uuid, token_hash (sha256), issued_at, expires_at, revoked_at, replaced_by_id→self, user_agent, ip | `unique(token_hash)`, idx(user_id), idx(family_id) |
| `audit_logs` | user_id (nullable), action, target_type, target_id, ip, user_agent, details jsonb, request_id | idx(user_id, created_at), idx(action) — append-only |

## 2. Tasks and files

| Table | Columns | Constraints / indexes |
|-------|---------|-----------------------|
| `tasks` | owner_id→users, title, goal text, instructions text, domain enum (nullable until planned), settings jsonb (require_plan_approval, export_formats, budgets), status task_status, current_workflow_id→workflows (deferrable), search tsvector (generated from title+goal), completed_at, version | idx(owner_id, created_at desc), idx(owner_id, status), GIN(search) |
| `files` | owner_id→users, storage_key (unique), original_name, content_type, detected_type enum, size_bytes, sha256, status enum(UPLOADED, SCANNING, PROCESSING, READY, REJECTED, FAILED), scan_status enum(clean, infected, not_scanned, error), error_code, error_message, metadata jsonb (pages, sheets, columns, dims), extracted_text_key (storage), search tsvector, expires_at | `unique(storage_key)`, idx(owner_id, created_at), idx(owner_id, sha256), GIN(search) |
| `task_files` | task_id→tasks, file_id→files, role enum(input, reference) | pk(task_id, file_id); trigger/service check that both share owner_id |
| `archive_entries` | file_id→files (zip), entry_path, child_file_id→files | unique(file_id, entry_path) |

Files are user-level (reusable across tasks → Knowledge library, assumption A-5).

## 3. Workflow engine

| Table | Columns | Constraints / indexes |
|-------|---------|-----------------------|
| `agent_definitions` | role enum, version, display_name, description, input_schema jsonb, output_schema jsonb, allowed_tools text[], default_model_route, is_enabled | unique(role, version) — seeded from code at startup, read-only via API |
| `workflows` | task_id→tasks, owner_id (denormalised for isolation), version_no, status workflow_status, plan jsonb (validated Plan), plan_rationale, replan_of_id→self, repair_rounds int, budget jsonb, usage_tokens, usage_cost_usd numeric(12,6), cancel_requested_at, started_at, finished_at, failure_reason, lease_owner, lease_expires_at (for planning), version | unique(task_id, version_no), idx(owner_id, created_at), partial idx(status) where status in active states |
| `workflow_nodes` | workflow_id→workflows, key, agent_role, objective, input_bindings jsonb, tools text[], condition jsonb, retry_policy jsonb, timeout_s, is_system (verify/report/gate), status node_status, attempts int, max_attempts int, next_run_at, lease_owner, lease_expires_at, output_id→agent_outputs, superseded_by_id→self, version | unique(workflow_id, key), **idx(status, next_run_at) where status='READY'** (claim), idx(lease_expires_at) where status='RUNNING' (reaper) |
| `workflow_edges` | workflow_id, from_node_id→nodes, to_node_id→nodes | pk(from_node_id, to_node_id), check(from≠to); acyclicity enforced by validator before insert |
| `agent_executions` | node_id→nodes, attempt_no, agent_role, agent_version, status, input jsonb, error_kind, error_message, retryable bool, started_at, finished_at, duration_ms, worker_id | unique(node_id, attempt_no), idx(node_id) |
| `agent_outputs` | execution_id→agent_executions, node_id, output_type, payload jsonb (contract-validated), summary | unique(execution_id) |
| `handoffs` | workflow_id, from_node_id, to_node_id, to_execution_id, binding jsonb, payload_ref (agent_output id + jsonpath) | idx(to_execution_id) — records exactly what each agent received |
| `tool_calls` | execution_id, tool_name, risk, input_redacted jsonb, params_hash, output_summary jsonb, status, approval_request_id→approval_requests (nullable), duration_ms | idx(execution_id) |
| `execution_logs` | workflow_id, node_id (nullable), execution_id (nullable), level, message, data jsonb, request_id | idx(workflow_id, id) |
| `workflow_events` | id **bigserial**, workflow_id, owner_id, type (task.status, node.status, approval.requested, log, verification, result.ready…), payload jsonb | idx(workflow_id, id) — SSE replay via `Last-Event-ID`; also outbox |

## 4. Approvals, verification, results

| Table | Columns | Constraints / indexes |
|-------|---------|-----------------------|
| `approval_requests` | owner_id, task_id, workflow_id, node_id (nullable for PLAN), kind enum(PLAN, TOOL_ACTION), tool_name, action_summary, params_redacted jsonb, params_hash, risk_level enum(low, medium, high), risk_description, status enum(PENDING, APPROVED, REJECTED, EXPIRED, CANCELLED), expires_at, applied_at (engine acted on the decision; migration 0003) | idx(owner_id, status), partial unique(node_id, params_hash) where status='PENDING', partial idx(created_at) where applied_at is null |
| `approval_decisions` | request_id→approval_requests (unique), decided_by→users, decision enum(APPROVE, REJECT), comment, ip, user_agent | unique(request_id); immutable (no update grants for app role) |
| `verification_reports` | workflow_id, node_id, execution_id, status enum(PASS, FAIL), checks jsonb, issues jsonb, retry_recommendation jsonb, limitations jsonb, round_no | idx(workflow_id, created_at) |
| `results` | task_id, workflow_id (unique), owner_id, verification_report_id→verification_reports, verification_status, summary, report jsonb (ReportDocument), delivered bool | **check(not delivered or verification_status='PASS')**, idx(owner_id, created_at) |
| `exports` | owner_id, task_id, result_id→results, format check(pdf, docx, csv, json), status enum(PENDING, RUNNING, DONE, FAILED, EXPIRED), on_demand, attempts, artifact_ids jsonb, error, lease_owner, lease_expires_at, finished_at (migration 0004) | idx(result_id), partial idx(created_at) where status in (PENDING, RUNNING); RLS like the other owned tables |
| `artifacts` | owner_id, task_id, workflow_id, node_id, result_id (nullable), kind enum(report_pdf, report_docx, report_md, dataset_csv, dataset_parquet, dataset_json, chart_svg, chart_png, code_patch, code_file, other), storage_key unique, filename, content_type, size_bytes, sha256, expires_at | idx(owner_id, task_id), idx(result_id) |

## 5. Providers and usage

| Table | Columns | Constraints / indexes |
|-------|---------|-----------------------|
| `provider_configs` | name enum(gemini, groq, openrouter, mistral, mock), base_url, is_enabled, timeout_s, max_retries, rate_limit_rpm — **no keys** (keys stay in env/secret store) | unique(name) |
| `model_configs` | provider_id, model_name, purpose tags, supports_json_schema, supports_vision, context_window, input_cost_per_mtok, output_cost_per_mtok, is_enabled | unique(provider_id, model_name) |
| `model_routes` | agent_role, priority, model_config_id | unique(agent_role, priority) — fallback chain |
| `model_usage` | owner_id, workflow_id, execution_id, provider, model, prompt_tokens, completion_tokens, cost_usd (nullable if unknown), latency_ms, status, error_kind, request_id | idx(workflow_id), idx(owner_id, created_at) |

## 6. Knowledge (v1 = full-text; embeddings deferred)

`files.search` + `knowledge_chunks(file_id, owner_id, ordinal, text, source_span jsonb, search tsvector)` with
GIN index. If semantic retrieval is later justified: `CREATE EXTENSION vector` and
`knowledge_embeddings(chunk_id, model, embedding vector(n))` with HNSW index — a pure additive migration.

## 7. Transaction boundaries

- Register/login/refresh: single transaction incl. audit row.
- Task create: task + task_files + workflow(v1, PLANNING) + event in one transaction.
- Plan persist: workflow plan + nodes + edges + gate approvals + event in one transaction.
- Every node transition: node row + execution row + event row.
- Approval decision: decision + request status + node/task transition + event + audit.
- Result delivery: result + artifacts + workflow/task COMPLETED + event.

## 8. Retention (configurable defaults)

| Data | Default |
|------|---------|
| Uploaded files not linked to any task | 7 days |
| Files & artifacts of tasks | until user deletes the task, or 180 days of inactivity (configurable; disabled by default) |
| execution_logs, workflow_events | 90 days (summaries stay on nodes) |
| refresh_tokens expired/revoked | 30 days after expiry |
| audit_logs | 1 year |
| model_usage | 1 year (aggregated monthly after) |

Retention runs as a scheduled worker job, in batches, logged, with a dry-run mode. Storage
objects are deleted after their DB rows (orphan sweeper handles the reverse).

## 9. Isolation in the database

Primary control is the application layer (every repository method requires `owner_id`).
Defence in depth: `owner_id` denormalised on every user-data table, and Postgres Row-Level
Security policies keyed on `current_setting('app.user_id')` set per transaction — enabled in
Phase 3 if the Supabase pooler mode supports `SET LOCAL` reliably (it does in transaction mode);
otherwise documented as not enabled.
