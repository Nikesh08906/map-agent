# MAP — System Architecture

Status: **Draft for review** · Phase 1

## 1. Runtime topology

```
                      ┌──────────────────────────────┐
 Browser (React SPA) ─┤  api  (FastAPI, uvicorn)     │── REST /api/v1/*  + SSE /api/v1/workflows/{id}/events
                      │  - auth, authz, validation   │
                      │  - task/file/approval svc    │
                      │  - SSE notifier (LISTEN)     │
                      └──────────┬───────────────────┘
                                 │ SQLAlchemy (asyncpg)
                      ┌──────────▼───────────────────┐       ┌─────────────────────┐
                      │ PostgreSQL (Supabase)        │       │ Object storage (S3) │
                      │ source of truth: tasks,      │       │ uploads, artifacts  │
                      │ workflows, nodes, events...  │       └─────────▲───────────┘
                      └──────────▲───────────────────┘                 │
                                 │ claim nodes (SKIP LOCKED + lease)   │
                      ┌──────────┴───────────────────┐                 │
                      │ worker  (N replicas)         │─────────────────┘
                      │  - scheduler loop            │── HTTPS ──► LLM providers (Gemini, Groq, ...)
                      │  - agent runtime + tools     │── HTTPS ──► search API / fetch (via SSRF guard)
                      │  - reaper (lease recovery)   │
                      └──────────┬───────────────────┘
                                 │ internal HTTP (token-auth, private network)
                      ┌──────────▼───────────────────┐
                      │ sandbox-runner               │── Docker/gVisor: one throw-away container per run,
                      │  (only holder of docker sock)│   --network none, read-only, non-root, limits
                      └──────────────────────────────┘
```

Three process types, one Python codebase (`backend/app`). The api never runs agents; the
worker never serves HTTP to users; only the sandbox-runner can start containers.

## 2. Layers and module boundaries

Dependencies point **downwards only**. Enforced with `import-linter` contracts in CI.

```
api            → services
services       → repositories, orchestration (only via its public facade), storage
orchestration  → agents (via registry), repositories, policy
agents         → tools (via ToolContext), providers (via LLMClient)
tools          → storage, sandbox client, http guard
providers      → (httpx only)
repositories   → models, db
models/schemas → core
```

| Module (`backend/app/…`) | Owns | Must not |
|--------------------------|------|----------|
| `core/` | settings (pydantic-settings), security primitives (hashing, JWT), error types, ids, clock, **`states.py` (all enums and state machines)** | import anything app-specific |
| `db/` | engine/session factory, base model, transaction helper | contain queries |
| `models/` | SQLAlchemy ORM entities | contain business rules |
| `schemas/` | Pydantic API DTOs (request/response), shared enums | touch the DB |
| `repositories/` | all SQL; **every query on user data takes `owner_id`** | be called from api directly |
| `services/` | use cases: auth, tasks, files, approvals, results, exports, history; transaction boundaries | call LLMs |
| `orchestration/` | `planner` (wraps Manager), `plan_validator`, `dag`, `scheduler`, `executor`, `reaper`, `policy` (risk + approval gates), `budget`, `conditions` | contain agent logic |
| `agents/<name>/` | one package per agent: `contract.py` (input/output models), `agent.py`, `prompts/` | call other agents directly; access DB; read env/secrets |
| `tools/` | `Tool` base, registry, concrete tools (file parsing, data ops, web, sandbox exec, viz render, report render, knowledge search) | bypass `ToolContext` permission checks |
| `providers/` | `LLMProvider` protocol, Gemini, OpenAI-compatible, Mock; `LLMClient` (fallback, retries, budget, usage) | know about agents |
| `storage/` | `ObjectStore` protocol; S3 and local-FS implementations; key layout | expose public URLs |
| `security/` | upload validation, zip guard, URL/SSRF guard, scanner interface, rate limiter, audit log writer | — |
| `workers/` | process entrypoints (`worker`, `reaper`), graceful shutdown | contain business logic |
| `observability/` | logging config, correlation-id middleware/contextvars, metrics registry, health checks | — |
| `api/v1/` | routers, dependency injection (`current_user`), error mapping | contain business rules |

Frontend (`frontend/src/…`) is feature-sliced: `features/<area>/{api,components,routes,hooks}`;
shared primitives in `components/ui`; generated API types in `types/api.gen.ts` (never edited by hand);
`services/http.ts` is the only place that talks to the network (auth refresh, error normalisation).

## 3. End-to-end execution flow

```
1  POST /tasks {goal, instructions, settings, file_ids}         → Task CREATED
2  service validates ownership of file_ids, files must be READY → Task QUEUED, Workflow v1 PLANNING
3  worker picks the planning job
     Manager.plan(goal, file manifest, domain profiles, available agents/tools)
       → Plan (Pydantic)  ──► plan_validator (acyclic, known agents, bindings, limits)
                          ──► policy.inject_gates (approval nodes for risky tools)
                          ──► code appends mandatory Verification → Report tail
     persist nodes + edges                                       → Workflow PLANNED
4  if require_plan_approval: ApprovalRequest(kind=PLAN)         → Task WAITING_FOR_APPROVAL
   user approves                                                 → Task RUNNING, Workflow RUNNING
5  scheduler loop (every worker):
     mark nodes READY whose deps are COMPLETED/SKIPPED and condition holds
     claim READY node (SKIP LOCKED, lease 60s, heartbeat 20s)   → Node RUNNING, AgentExecution attempt n
     executor: build AgentInput from upstream outputs (typed handoff records)
               check budget → agent.run(input, ToolContext)
               tool call needing approval → ApprovalRequest, Node WAITING, lease released
               success → output validated against contract, persisted → Node COMPLETED
               error   → retryable? backoff & READY again : Node FAILED
     every transition → workflow_events row + NOTIFY → SSE to browser
6  Verification node runs (deterministic checks + LLM judge)    → VerificationReport PASS/FAIL
     FAIL & repair budget left → Manager.repair(plan, report): adds/re-runs specific nodes
                                 (new attempt rows, history preserved) → back to 5
     FAIL & no budget          → Workflow FAILED, Task FAILED (results kept as "unverified", not delivered)
7  PASS → Report node builds Report + artifacts (PDF/DOCX/CSV/JSON/SVG) → Result persisted
                                                                 → Workflow COMPLETED, Task COMPLETED
8  user views results, downloads artifacts (authorised stream from storage)
```

Cancellation: `POST /workflows/{id}/cancel` sets `cancel_requested_at`; scheduler stops
claiming; running nodes observe the flag at every LLM/tool boundary (cooperative) and the
sandbox-runner kills containers (hard); pending nodes → CANCELLED; task → CANCELLED.

Recovery after restart: on startup and every 30 s the reaper finds RUNNING nodes with expired
leases → attempt marked `FAILED(reason=lease_expired)` → node back to READY if retries remain.
Planning jobs use the same lease mechanism. Nothing lives only in memory.

## 4. Concurrency and transactions

- One DB transaction per state transition; transition + event row written together (outbox pattern), `NOTIFY` issued after commit.
- State changes use optimistic concurrency: `UPDATE … SET status=:new, version=version+1 WHERE id=:id AND status=:expected AND version=:v`. Zero rows ⇒ concurrent change ⇒ re-read, never overwrite.
- Parallelism: per-workflow cap (`MAX_PARALLEL_NODES`, default 4) and per-worker cap; nodes in the same workflow with no dependency run concurrently across workers.
- LLM/tool calls happen **outside** DB transactions.

## 5. Security architecture (summary; full doc in `docs/security/` in Phase 3)

- **AuthN**: Argon2id; JWT access (15 min, HS256 with rotated secret, `aud`/`iss`/`exp` checked); refresh token rotation with family revocation on reuse; logout revokes family. Login rate-limited per IP+email; generic error messages.
- **AuthZ**: every repository read/write on user data filters by `owner_id`; resources not owned return **404** (no existence leak). Tested by the cross-user test suite (E2E #15) covering every endpoint.
- **CSRF**: access token in `Authorization` header (not cookie); refresh cookie is `SameSite=Strict`, path-scoped to `/api/v1/auth/refresh`, plus required `X-Requested-With` header.
- **CORS**: explicit allow-list from config; credentials only for the frontend origin.
- **Uploads**: allow-list by magic bytes + extension agreement; per-file and per-user quotas; storage keys are random UUIDs (never user filenames); original filename stored as metadata, sanitised for `Content-Disposition`.
- **Agents/tools**: `ToolContext` carries owner, workflow, node, allowed tools, approval grants; every tool call is checked, logged, and time-limited. Agents never see secrets, DB handles or storage credentials.
- **Prompt-injection**: untrusted content wrapped in explicit data blocks; system prompts state that data cannot change instructions; tool selection is constrained to the node's allow-list; policy decides approvals.
- **SSRF**: URL guard resolves DNS, blocks private/loopback/link-local/metadata ranges, re-checks after redirects (max 3), http/https only, size + time limits, content-type allow-list.
- **Secrets**: environment only; `.env.example` with no values; secrets never logged (structlog redaction processor).
- **Audit log**: logins, failed logins, approvals/rejections, downloads, cancellations, admin actions.
- **Errors**: RFC 9457 problem+json; no stack traces or SQL in responses.

## 6. Deployment shape (Phase 12 detail)

- `docker-compose.yml` (dev): postgres, minio, clamav, api, worker, sandbox-runner, frontend (vite).
- Production: containers for api, worker (≥1), sandbox-runner (on a host with gVisor), static frontend on any CDN/static host; Supabase Postgres + Storage. Alembic migrations run as a one-off release step.
- Health: `/api/v1/health/live` (process up) and `/api/v1/health/ready` (DB + storage reachable, migrations at head).
