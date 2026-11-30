# MAP — Implementation Plan (Phases 2–12)

Status: **Draft for review** · Phase 1

Each phase ends with: code integrated, tests **actually run** (output recorded in the phase
report), docs updated, and a "complete / not complete / known limitations" report. No phase is
declared done on mocked behaviour where live behaviour is claimed.

| Phase | Deliverables | Exit criteria (tests that must pass) | Depends on |
|-------|-------------|--------------------------------------|-----------|
| **2 Repo & infra** | Monorepo per spec §9 (+ `sandbox-runner/`); `uv` + pinned Python deps; `pnpm` + pinned Node deps; ruff, mypy (strict on `app/`), import-linter, pytest + pytest-asyncio + testcontainers; ESLint, Prettier, Vitest + Testing Library, Playwright; docker-compose (postgres, minio, clamav, api, worker, sandbox-runner, frontend); `.env.example`; GitHub Actions CI; `dependencies.md` | `make check` green locally and in CI; `/health/live` responds in compose | repo access |
| **3 DB & auth** | All Phase-1 tables as models + initial Alembic migration; repositories with mandatory `owner_id`; register/login/refresh/logout/sessions; Argon2id; rate limiting; audit log; problem+json errors; correlation ids | unit: hashing, JWT, rotation & reuse detection; integration: auth flows; DB: constraints & migrations up/down on real Postgres; **cross-user isolation harness** (parametrised over every route, grows each phase) | 2 |
| **4 Tasks & files** | Storage abstraction (S3/MinIO, local FS); streaming upload; magic-byte validation, quotas, ZIP guard, ClamAV adapter; async file processing job (metadata, text extraction); task create/list/search/get/delete; task state machine | file validation suite incl. zip bomb, traversal, wrong magic, oversize, corrupted PDF/DOCX; task lifecycle transitions (valid + invalid) | 3 |
| **5 Providers** | `LLMProvider` protocol; Gemini, OpenAI-compatible (Groq/OpenRouter/Mistral), Mock; structured output + repair; retries/backoff/Retry-After; fallback chains; token & cost tracking; budgets | mock-transport tests for every error class; `pytest -m live` per provider **only with keys**, reported separately | 3 |
| **6 Agents & tools** | Tool framework + registry + ToolContext permission checks; all tools; nine agents with contracts and prompts; agent catalogue API; sandbox-runner service | per-agent tests with MockProvider and fixture files (deterministic numbers asserted); tool permission/approval-required tests; sandbox escape tests (network blocked, fs read-only, limits enforced) | 4, 5 |
| **7 Orchestration** | Planner + validator + gate injection + mandatory tail; scheduler (SKIP LOCKED leases), executor, handoffs, conditions interpreter, retries, cancellation, reaper, budgets; `workflow_events` + SSE | E2E-engine tests: dependency order, parallel execution (timing + overlap assertion), conditional skip, bounded retry, cancellation mid-run, **worker kill → recovery**, invalid plans rejected | 6 |
| **8 Approvals & verification** | Approval requests/decisions/expiry; plan approval; Verification agent deterministic checks + judge; repair rounds; re-plan; completion guard | sensitive tool blocks until approved; reject path; params change requires new approval; verification FAIL prevents completion; repair bounded | 7 |
| **9 Results & reporting** | Report agent templates (6 domain profiles); PDF/DOCX/MD; CSV/JSON exports; artifacts & downloads; history endpoints; retention job | golden-file tests for reports (text content + structure); download authz; export formats open/parse correctly | 8 |
| **10 Frontend** | Monochrome design system (tokens, Radix-based primitives); auth screens; task composer (goal + files); plan review; live workflow view (DAG list/graph, node detail, logs); approvals inbox; results & downloads; history/search; agents catalogue; knowledge library; settings | Vitest component/form tests per spec §14; axe accessibility checks; generated API types up to date | 3–9 (can start after 7 against real API) |
| **11 Integration & E2E** | Playwright suite for all 15 spec E2E scenarios against docker-compose with MockProvider; live smoke run with real keys if provided | all 15 scenarios green; isolation suite green; SSE reconnect test | 10 |
| **12 Deploy & docs** | Production Dockerfiles, compose/infra templates, Supabase setup guide, storage bucket policy, worker scaling, gVisor guide, monitoring setup, README, API/DB/security/architecture docs, user guide, handover checklist mapped to acceptance criteria | clean-environment install following README only; acceptance checklist reviewed item by item | 11 |

## Proposed UI screens (Phase 10 detail, designed around user needs)

1. **New task** (home): one large goal field, optional instructions, file drop zone with per-file status, export formats, "Review plan first" toggle, Create.
2. **Task** page: header (goal, status), three tabs — *Plan & progress* (ordered node list grouped by stage; parallel nodes shown side by side; each row: agent, objective, status, attempts, duration), *Activity* (logs/events), *Result*.
3. **Approvals**: inbox of pending requests with exact action, parameters, risk text; Approve / Reject with comment; history.
4. **History**: searchable, filterable table of tasks with status.
5. **Results**: delivered reports with downloads.
6. **Agents**: catalogue with responsibilities, tools, availability.
7. **Knowledge**: file library and search.
8. **Settings**: profile, password, sessions.

Black text on white, gray-500 secondary text, gray-200 dividers, black primary buttons, no
colour accents; status is communicated by text + icon shape (not colour), which also helps accessibility.

## Rough effort

Phases 2–4: ~1 build session each; 5–6: ~2; 7–8: ~2–3 (the hardest part); 9: ~1; 10: ~2–3;
11–12: ~2. Real-provider and deployment steps depend on the credentials listed in
`01-requirements-risks-decisions.md` §5.
