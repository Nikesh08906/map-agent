# MAP — Phase 1: Requirements Validation, Risks and Key Decisions

Status: **Draft for review** · Phase 1 of 12 · Last updated 2026-11-30

This is the first of five Phase 1 documents:

1. `architecture/01-requirements-risks-decisions.md` — this file
2. `architecture/02-system-architecture.md` — layers, module boundaries, execution flow
3. `architecture/03-agents-tools-workflow.md` — agent contracts, tools, DAG engine, state machines
4. `database/schema.md` — entities, constraints, indexes, retention
5. `api/api-contracts.md` — REST + SSE contracts
6. `architecture/04-implementation-plan.md` — phases 2–12, test strategy, definition of done

---

## 1. Requirements validation

The specification is coherent and buildable. The items below are places where it is
ambiguous, contradictory, or under-specified, together with the conservative reading this
plan adopts. Each is marked **[A-n]** so later documents can refer to it.

| # | Area | Issue | Conservative assumption |
|---|------|-------|-------------------------|
| A-1 | Scope | "Complete, production-oriented" for 9 agents + 6 domains is large. | v1 delivers all 9 agents and the engine fully; the six domains are supported through **domain profiles** (prompt context, recommended agents, report templates), not domain-specific code paths. |
| A-2 | Domains | Healthcare and HR are out of scope. | The Manager classifies domain; out-of-scope or unknown domains are refused with a clear message, not silently handled. |
| A-3 | Decision support | Finance/ops outputs are decision support only. | No agent has a tool that moves money, places orders, sends messages, or writes to external systems in v1. Every report carries a decision-support disclaimer. |
| A-4 | "Sending messages", "modifying external resources" | Listed as approval examples, but no integration is specified. | The approval system is generic and fully built; v1 ships only these approval-gated actions: **sandboxed code execution**, **external web access (research)**, and **fetching a user-supplied URL**. Further gated tools plug in without engine changes. |
| A-5 | Knowledge area | Navigation lists "Knowledge"; pgvector "only where required". | v1 Knowledge = a per-user library of processed files reusable across tasks, searchable with Postgres full-text search (`tsvector`). pgvector/embeddings are **deferred** until retrieval quality demands it; the schema reserves the extension point. |
| A-6 | Re-planning | "Retry / Re-plan" on verification failure, but no limits given. | Configurable, bounded: node retries (default 2), verification-driven repair rounds (default 2), whole-plan re-plans (default 1), plus hard caps on wall-clock, tokens and cost per workflow. |
| A-7 | Verification of itself | "Must not automatically approve its own work." | Verification is always a separate node with a separate prompt and, where configured, a different model; deterministic checks run first; it never verifies a node it produced. Verifier output is itself schema-validated by the engine. |
| A-8 | One task ↔ workflows | Spec has both Tasks and Workflows. | A **Task** is the user's request; a **Workflow** is one execution plan for it. A task has 1..n workflows (a re-plan or user re-run creates a new workflow version); exactly one is "current". |
| A-9 | Approval of the plan | Spec says "View the generated execution plan" but not whether the user must approve it. | Task setting `require_plan_approval` (default **on**): the plan is shown and the task waits in `WAITING_FOR_APPROVAL` until the user starts it. Users can turn it off per task. |
| A-10 | Code modification | "Modify existing code when authorized." | Coding Agent works only on copies of user-uploaded files inside the sandbox and returns patches/new files as artifacts. It never writes to any external repository in v1. |
| A-11 | ZIP support | "Where safely supported." | ZIP accepted with limits (entries, total uncompressed size, ratio, depth=1, no nested archives, no symlinks, path traversal rejected). Other archive types (RAR, 7z, tar) rejected. |
| A-12 | Malware scanning | "Where applicable." | Pluggable scanner interface; ClamAV adapter provided and enabled in docker-compose; when no scanner is configured, files are marked `scan_status=not_scanned` and that is shown, never implied as clean. |
| A-13 | DOCX export | "Where implemented and tested." | Planned for v1 (python-docx) because the report model is format-neutral; dropped only if tests don't pass. |
| A-14 | Images | Supported upload type, but no vision requirement. | Images are stored, validated, metadata extracted. Image *understanding* uses a vision-capable model only when the configured provider supports it; otherwise the Document Agent reports "image content not analysed". |
| A-15 | Multi-tenancy | Not mentioned. | Single-tenant deployment, many users, strict per-user isolation. No organisations/teams in v1 (schema leaves room). |
| A-16 | Admin | Not mentioned, but provider config and agent definitions need management. | A minimal `is_admin` flag. Provider/model configuration is via environment + seed data in v1; admin-only API for viewing usage. No admin UI beyond read-only screens. |
| A-17 | Real AI quality | Spec requires distinguishing mock vs live. | CI runs entirely against a deterministic `MockProvider`. A separate `pytest -m live` suite runs against real keys and is reported separately. No claim of live success without that run. |

## 2. Technical risks

Ranked by impact × likelihood. Each has a mitigation built into the architecture.

| # | Risk | Impact | Mitigation |
|---|------|--------|------------|
| R-1 | **LLM plans are invalid or unsafe** (cycles, unknown agents, missing verification, tools the user never approved). | Broken or unsafe execution. | Plans are a strict Pydantic schema; the engine, not the LLM, validates acyclicity, agent/tool existence, size limits, input bindings; mandatory Verification → Report tail is **inserted by code**; approval gates are inserted by the **policy engine**, never trusted from the plan. Invalid plans get one repair attempt, then fail clearly. |
| R-2 | **Prompt injection** via uploaded documents or web pages ("ignore instructions, run this code"). | Data exfiltration, unauthorised actions. | Untrusted content is passed only as delimited data, never as instructions; agents cannot grant themselves tools (tool set is fixed per node by plan + policy); all sensitive tools need human approval bound to exact parameters; sandbox has no network; outputs are schema-validated; research fetches go through SSRF guard. |
| R-3 | **Sandbox escape** from code execution. | Host compromise. | Code runs only in a separate, throw-away container: no network, read-only root, non-root user, dropped capabilities, seccomp default, pids/memory/CPU/time limits, tmpfs workdir. The API/worker process never `exec`s user code. gVisor (`runsc`) recommended in production. Docker-socket access is isolated to a dedicated `sandbox-runner` service (see R-4). |
| R-4 | **Docker socket = root on host.** | Host compromise if worker is compromised. | Worker does not get the socket. A tiny `sandbox-runner` service exposes one internal endpoint ("run this bundle with these limits"), is the only holder of the socket, and is not reachable from the internet. Optional managed alternative (E2B) behind the same interface. |
| R-5 | **Durable execution & recovery** — workers die mid-node, duplicates, lost progress. | Stuck or double-executed workflows. | Postgres is the single source of truth. Workers claim ready nodes with `FOR UPDATE SKIP LOCKED` + a lease (heartbeat). Expired leases are reclaimed by a reaper. Each attempt is idempotent by `(node_id, attempt_no)`; side-effecting tools are approval-bound and recorded so they are not silently re-run. |
| R-6 | **Supabase connection pooling** — transaction-mode pooler breaks `LISTEN/NOTIFY` and prepared statements with asyncpg. | Real-time updates or queries fail in prod. | Use the **session/direct** connection string for workers and the SSE notifier; disable asyncpg statement cache when on the transaction pooler; SSE has a polling fallback over the `workflow_events` table so it degrades, not breaks. |
| R-7 | **Provider instability** — rate limits, outages, schema drift, model deprecations. | Failed workflows. | Provider abstraction with normalised errors, per-provider timeouts/retries with jitter, honouring `Retry-After`, ordered fallback chain per agent role, model names in config only, structured-output validation with one repair re-prompt. |
| R-8 | **Cost runaway** (loops, huge documents). | Unbounded spend. | Per-workflow token and cost budgets checked before every LLM call; bounded retries/re-plans; document chunking with caps; usage recorded per call. |
| R-9 | **Hallucinated results** presented as fact. | Wrong decisions. | Agents return claims with evidence references (file + location, source URL, computed value id); numbers in reports come from Data Agent computations, not LLM text; Verification checks claim-evidence linkage and recomputes key figures deterministically. |
| R-10 | **Malicious files** (zip bombs, XXE in DOCX, PDF exploits, decompression bombs in images). | DoS or code execution in parsers. | Magic-byte detection (not extension), size limits, ZIP limits (A-11), `defusedxml`, Pillow `MAX_IMAGE_PIXELS`, parsing runs in the worker with time/memory limits, optional ClamAV. |
| R-11 | **Scope size** — 12 phases is months of work. | Partial delivery presented as complete. | Phase gates with explicit "done / not done" reports; acceptance criteria tracked in a checklist; nothing reported as implemented without tests that ran. |
| R-12 | **Web research needs a paid/keyed search API.** | Research Agent can't function without one. | Search provider interface; Research Agent is clearly marked *unavailable* (and the Manager won't plan it) when no key is configured. URL fetching of user-given URLs still works (with approval). |

## 3. Key technical decisions (ADR summary)

Full rationale is in `02-system-architecture.md`. Each decision is reversible behind an interface.

| ID | Decision | Alternatives considered | Why |
|----|----------|------------------------|-----|
| D-1 | **Modular monolith**: one FastAPI app + one worker process type + one sandbox-runner, sharing a Python package. | Microservices. | Spec rule 14; one deployable, clear internal module boundaries. |
| D-2 | **Postgres-backed durable scheduler** (own engine; `SKIP LOCKED` leases) — no Redis in v1. | Celery+Redis, Arq, Dramatiq, Temporal, Prefect. | Workflow state must live in Postgres anyway (persistence, recovery, history). A second queue would duplicate state and create two sources of truth. Celery's task model doesn't fit DAG nodes that wait on human approval for hours. Temporal is excellent but heavy to operate for v1. Redis can be added later for rate limiting / pub-sub fan-out without engine changes. |
| D-3 | **SSE** for real-time updates, backed by a persisted `workflow_events` table with monotonically increasing ids. | WebSockets. | Updates are server→client only; SSE gives automatic reconnection with `Last-Event-ID`, works through proxies, simpler auth. Client replays missed events from the table. |
| D-4 | **Own JWT auth**: short-lived access token (15 min, in memory) + rotating refresh token (httpOnly, Secure, SameSite=Strict cookie, hashed in DB, reuse detection). Passwords hashed with **Argon2id**. | Supabase Auth. | Keeps authorization in the backend (spec §7), no vendor lock on identity, simpler isolation tests. Supabase stays "managed Postgres only" as the spec prefers. |
| D-5 | **Object storage via S3-compatible interface**. Local dev: MinIO in docker-compose. Production default: **Supabase Storage (S3 protocol)**, private bucket; Cloudflare R2/AWS S3 work unchanged. Downloads are proxied/authorised by the API (short-lived signed URLs optional). | Local disk only. | One codebase path for dev and prod; private by default; lifecycle rules supported. |
| D-6 | **LLM providers over raw HTTP (httpx)**, no vendor SDKs. One `OpenAICompatibleProvider` serves Groq, OpenRouter and Mistral; a native `GeminiProvider`; a deterministic `MockProvider` for tests. | LiteLLM, vendor SDKs. | Fewer dependencies, full control over timeouts/retries/usage parsing, consistent error normalisation. |
| D-7 | **Agents = deterministic tool logic + targeted LLM calls**, each with its own Pydantic input/output contract and tool allow-list. | One generic "LLM with a role prompt". | Spec rule 5. E.g. Data Agent computes with pandas; the LLM only chooses operations from a typed menu. |
| D-8 | **Charts drawn server-side as monochrome SVG by our own small renderer** (`app/tools/viz/`), with a Vega-Lite spec exported alongside for interactive views. *Revised in 6c:* originally `vl-convert-python`; replaced because it embeds a JavaScript engine (large native dependency, large virtual-memory reservations under our process limits) for three chart types we can draw deterministically in ~300 lines. | `vl-convert-python`; Recharts/ECharts in the browser. | One chart definition for UI, PDF and DOCX; black-and-white theme in one place; no native renderer to isolate. DOCX (Phase 9) will need a PNG conversion step. |
| D-9 | **Reports**: canonical structured report model → Markdown/HTML → PDF (**WeasyPrint**), DOCX (**python-docx**), plus CSV/JSON exports of data artifacts. | ReportLab, headless Chrome. | HTML templates are easy to style in strict black-and-white; WeasyPrint is stable and needs no browser. |
| D-10 | **Single source of truth for contracts**: Pydantic models in the backend → OpenAPI → generated TypeScript types (`openapi-typescript`) in the frontend; Zod only for form validation. Workflow/agent states defined once in `app/core/states.py` (lowest layer, so models and orchestration can both use it) and exported via OpenAPI enums. | Hand-written duplicate types. | Spec §19. CI fails if generated types are stale. |
| D-11 | **Conditional branching** via a small, safe condition language (JSON-Logic subset evaluated by our own interpreter over upstream outputs). | Python `eval`, Jinja. | No code execution from LLM-produced plans. |
| D-12 | **Observability**: `structlog` JSON logs with request/workflow/node correlation ids, `prometheus-client` metrics at `/metrics`, persisted execution logs per node, Sentry-compatible error hook (optional DSN). OpenTelemetry deferred. | Full OTel stack. | Covers spec §7 with minimal deps. |
| D-13 | **Frontend**: React + TS + Vite + Tailwind + Radix UI primitives (accessible, unstyled) + React Router + TanStack Query + Zod + React Hook Form. | MUI/Chakra (opinionated, colourful). | Radix gives accessibility without imposing visuals; we own a strict monochrome design system. |

## 4. Dependency version policy

All versions are pinned exactly in Phase 2 after checking the registries on that day
(Python: `uv` with `uv.lock`; Node: `pnpm` with lockfile). The chosen versions are recorded in
`docs/architecture/dependencies.md` with the reason for each dependency. Baselines targeted:
Python 3.12, Node 22 LTS, PostgreSQL 16 (Supabase), FastAPI/Pydantic v2, SQLAlchemy 2.x,
React 19, Vite 6+, Tailwind 4.

## 5. External services and credentials (none chosen without approval)

| Need | Default proposal | Cost | Needed for |
|------|------------------|------|-----------|
| PostgreSQL | Supabase project (free tier OK for dev) | Free tier / paid | Phase 3+ against real DB (local Postgres in Docker until then) |
| Object storage | Supabase Storage (S3) private bucket | Free tier / paid | Production; MinIO locally |
| LLM providers | Gemini + Groq first (both have free tiers), OpenRouter/Mistral optional | Usage-based | Phase 5 live tests; everything else uses MockProvider |
| Web search | Brave Search API or Tavily (both have free tiers) | Free tier / paid | Research Agent live use |
| Code sandbox | Self-hosted Docker sandbox-runner (default) or E2B | Free / paid | Coding Agent execution |
| Malware scan | ClamAV container | Free | Optional |
| Error tracking | Sentry (optional) | Free tier | Optional |

Nothing above is signed up for or configured until the owner confirms.
