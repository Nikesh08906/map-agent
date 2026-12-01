# Acceptance checklist

The specification lists 20 acceptance criteria. This file maps each one to the code that
implements it and the automated tests that check it. Test paths are relative to `backend/`
(pytest) or `frontend/` (vitest in `tests/`, Playwright in `e2e/`).

**How the tests reach the AI:** every automated test uses a scripted mock model. The tests
therefore prove that MAP's own logic works: planning validation, orchestration, verification,
security, persistence, the UI. They do not prove anything about the quality of a real
model's plans or writing. No live provider, search API, Supabase project or S3 bucket was
available while MAP was built (see the last section).

| # | Criterion | Where it lives | Evidence |
| --- | --- | --- | --- |
| 1 | Register and log in | `app/api/v1/auth.py`, `app/services/auth.py`; `features/auth` | `test_auth.py` (registration, weak passwords, hardened refresh cookie, indistinguishable failures, rate limit, refresh rotation and reuse detection, sessions, password change); `e2e/auth.spec.ts` |
| 2 | Create a task from a high-level goal | `app/api/v1/tasks.py`; `NewTaskPage` | `test_tasks.py::test_create_task_*`; `tests/tasks.test.tsx`; `e2e/task-flow.spec.ts` |
| 3 | Upload supported files | `app/api/v1/files.py`, `app/workers/file_processor.py` | `test_files.py` (processing, spoofed and unsupported types, unsafe archives, ZIP members, infected files, size limit, crash retry); `e2e/task-flow.spec.ts` |
| 4 | The Manager understands the goal | `app/agents/manager` | `test_engine.py::test_manager_is_given_the_goal_files_and_only_available_agents`. How well a real model understands a goal depends on the live model and is untested. |
| 5 | The Manager creates a valid plan | `app/orchestration/plan.py` (validator) | `test_engine.py::test_invalid_plan_is_repaired_once_then_rejected` (cycles, unknown roles, unavailable agents and bad dependencies are refused) |
| 6 | The right specialised agents are selected | `Engine.available_roles`, plan validator | Only available agents are offered to the Manager (test above), and plans that use any other role are refused (#5); `test_agents.py::test_agent_catalogue` |
| 7 | Dependencies execute correctly | `app/orchestration/engine.py` | `test_engine.py::test_full_run_*`, `test_independent_steps_run_in_parallel`, `test_condition_skips_a_step` |
| 8 | Agents exchange structured outputs | `app/agents/contracts.py`, hand-off inputs in the engine | `test_engine.py::test_full_run_*` (Data's computations feed Visualization, Analysis, Verification and Report); `test_verification_report.py` |
| 9 | Execution state is persisted | `workflows`, `workflow_nodes`, `agent_executions`, `workflow_events` tables; `app/orchestration/state.py` | `tests/unit/test_states.py` (every transition); `test_workflow_api.py::test_workflow_view_and_events` |
| 10 | Users monitor real progress | SSE `/workflows/{id}/events/stream`; `useWorkflowEvents` | `test_workflow_api.py`; `tests/events.test.ts` (resume with `Last-Event-ID`); `e2e/task-flow.spec.ts` (live activity while the run waits for approval) |
| 11 | Bounded retries for failed work | `EngineConfig`, node `max_attempts`, repair rounds | `test_engine.py::test_retryable_failure_is_retried`; `test_approvals.py::test_repairs_are_bounded` |
| 12 | Sensitive operations need approval | `app/tools/context.py`, `app/api/v1/approvals.py` | `test_engine.py::test_sensitive_tool_suspends_the_step`; `test_approvals.py` (approve, reject, expire, plan and tool); `tests/tasks.test.tsx`; `e2e/task-flow.spec.ts` |
| 13 | Verification checks independently | `app/agents/verification` (deterministic checks, then a separate judgement) | `test_verification_report.py::test_tampering_and_gaps_fail_verification`, `::test_data_agent_claims_pass_the_deterministic_checks` |
| 14 | Wrong results cannot be marked complete | `set_task(..., verified=True)` guard, DB check on results | `test_engine.py::test_verification_fail_blocks_delivery`; `test_states.py::test_workflow_cannot_complete_without_verification_and_reporting`; the completion-guard test |
| 15 | The Report Agent produces verified deliverables | `app/agents/report`, `app/orchestration/exports.py` | `test_verification_report.py::test_report_cites_claims_and_escapes_model_text`; `test_results.py::test_delivered_result_with_every_export`; `tests/unit/test_export.py` |
| 16 | Inspect and download results | `app/api/v1/results.py`; `ResultPage` | `test_results.py`; `tests/results.test.tsx`; `e2e/task-flow.spec.ts` (PDF downloaded, starts with `%PDF-`) |
| 17 | Previous workflow history | `GET /tasks`, `/tasks/{id}/workflows`, `/results` | `test_tasks.py::test_history_search_filters_and_pagination`; `test_results.py::test_rerun_starts_a_new_version` |
| 18 | No access to other users' data | Ownership checks in every service, plus FORCEd row-level security | `test_isolation.py` (every owned route, enforced by `test_every_owned_resource_route_is_covered`); `test_row_security.py`; `e2e/task-flow.spec.ts` (second user); `scripts/smoke-prod.sh` (production connects as a non-bypassing role) |
| 19 | Recovery from worker or app restarts | Leases plus the reaper in the engine; leased exports; file-processing retries | `test_engine.py::test_lost_worker_is_recovered`, `::test_two_workers_never_take_the_same_step`; `test_files.py::test_crashed_processing_is_retried_then_failed` |
| 20 | Deployable with documented instructions | `docs/deployment/README.md`, `docker-compose.prod.yml`, `frontend/Dockerfile` | CI `deploy-smoke` job builds both images and runs the production stack (`scripts/smoke-prod.sh`) |

## Deliverables

| Deliverable | Location |
| --- | --- |
| Frontend | `frontend/` ([notes](architecture/08-frontend.md)) |
| Backend, nine agents, orchestration | `backend/app/` ([architecture](architecture/02-system-architecture.md), [agents](architecture/06-tools-and-agents.md), [orchestration](architecture/07-orchestration.md)) |
| Schema and migrations | `backend/migrations/`, [database](database/schema.md) |
| Auth, approvals, verification, reports, exports | see the criteria above |
| AI provider abstraction | `backend/app/providers/` ([providers](architecture/05-providers.md)) |
| Tool framework, sandbox | `backend/app/tools/`, `sandbox-runner/` |
| Observability | JSON logs with request ids, `/health/live` and `/health/ready`, `model_usage` |
| Automated tests | `backend/tests`, `sandbox-runner/tests`, `frontend/tests`, `frontend/e2e` |
| Docker and local development | `docker-compose.yml`, `Makefile`, `.env.example` |
| Production deployment | `docker-compose.prod.yml`, `.env.production.example`, [deployment](deployment/README.md) |
| API, security docs, user guide | [API](api/api-contracts.md), [security](security/README.md), [user guide](user-guide/README.md) |

## Not verified, and why

| Item | Status |
| --- | --- |
| Real AI providers (Gemini, Groq, OpenRouter, Mistral) | Implemented, with request and response handling tested against recorded shapes. Never called live: no keys were provided. |
| Web research (Brave, Tavily) | Implemented and tested with fakes. The Research Agent shows as unavailable until a key is set. |
| Supabase Postgres and Storage | Same SQL and S3 protocol as the tested local setup. Not run against a live project. |
| Sandbox under gVisor | Escape tests run under Docker's default runtime in CI. gVisor is documented, not tested. |
| Re-planning after a rejected plan | Not automatic. A rejected plan cancels the run, and the user can **Run again** with new instructions. |
