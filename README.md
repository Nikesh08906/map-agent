# MAP — Multi-Agent Task Automation Platform

MAP lets a user describe a goal, attach files, and have a coordinated set of specialised AI
agents plan, execute, verify and report on the work. The user can watch real execution
progress, approve sensitive actions, and download verified deliverables.

> **Status: all 12 phases built.** The web app and API cover the whole flow. A user signs
> in, describes a goal and attaches files. The Manager Agent plans the steps, and the user can
> approve the plan. Specialised agents do the work in dependency order (in parallel where
> possible), and sensitive tool calls wait for approval. The Verification Agent checks the
> result, with up to two targeted repair rounds, and only a verified report is delivered, as
> PDF, Word, CSV or JSON. Progress streams live, users' data is isolated by the API and by
> row-level security, and work survives worker crashes. Every automated test uses a scripted
> model: no real AI provider, search API or Supabase project has been run yet. See the
> [acceptance checklist](docs/acceptance-checklist.md) for what is verified and how.

## Documentation

- [Deployment](docs/deployment/README.md): production install with Docker Compose and Supabase
- [User guide](docs/user-guide/README.md)
- [Acceptance checklist](docs/acceptance-checklist.md): each requirement mapped to code and tests
- Architecture: [requirements and decisions](docs/architecture/01-requirements-risks-decisions.md),
  [system](docs/architecture/02-system-architecture.md),
  [agents and workflow](docs/architecture/03-agents-tools-workflow.md),
  [providers](docs/architecture/05-providers.md),
  [tools and agents](docs/architecture/06-tools-and-agents.md),
  [orchestration](docs/architecture/07-orchestration.md),
  [frontend and E2E](docs/architecture/08-frontend.md),
  [dependencies](docs/architecture/dependencies.md)
- [API contracts](docs/api/api-contracts.md) (live OpenAPI at `/api/docs`),
  [database schema](docs/database/schema.md), [security](docs/security/README.md)

## Repository layout

```
backend/         FastAPI application (Python 3.12, uv)
  app/           api · services · orchestration · agents · tools · providers · storage · ...
  migrations/    Alembic migrations
  tests/         unit and integration tests
frontend/        React + TypeScript + Vite + Tailwind (pnpm)
  src/           app · features · components · services (Zod-validated API client)
  tests/         vitest;  e2e/  Playwright against the real stack
sandbox-runner/  isolated code execution service
docs/            architecture, API, database, security, deployment, user guide
infrastructure/  database bootstrap and the production database role
scripts/         smoke-prod.sh (production stack smoke test)
docker-compose.yml       local development
docker-compose.prod.yml  production (see docs/deployment)
```

Module boundaries are enforced in CI by `import-linter` (see `backend/pyproject.toml`).

## Prerequisites

- Docker with Compose v2, **or** for running without containers: Python 3.12, [uv](https://docs.astral.sh/uv/) 0.11+, Node.js 22.22.2+, pnpm 10, PostgreSQL 16.

## Quick start (Docker)

```bash
cp .env.example .env
docker compose up --build
```

- Web app: http://localhost:5173
- The `file-worker` service processes uploads (scanning, text extraction, indexing).
- The `workflow-worker` service plans tasks and runs their agents; scale it with
  `docker compose up --scale workflow-worker=3`. Agents need an AI provider key in `.env`.
- `sandbox-runner` runs code jobs in throw-away containers; set `MAP_SANDBOX_TOKEN` in `.env` first.
- Optional malware scanning: set `MAP_CLAMAV_HOST=clamav` in `.env` and run `docker compose --profile scan up`.
- API docs: http://localhost:8000/api/docs
- Readiness: http://localhost:8000/api/v1/health/ready

## Running without Docker

```bash
cp .env.example .env            # point MAP_DATABASE_URL at your Postgres
make setup
cd backend && uv run alembic upgrade head
cd backend && uv run uvicorn --factory app.main:create_app --reload
cd backend && uv run python -m app.workers.file_processor   # in another terminal
cd backend && uv run python -m app.workers.workflow_worker  # and another
cd frontend && pnpm dev         # proxies /api to http://localhost:8000
```

## Checks

```bash
make check            # everything CI runs
make backend-check    # ruff, format, mypy (strict), import contracts, pytest
make frontend-check   # eslint, prettier, tsc, vitest, production build
make e2e              # Playwright against the real backend (needs Postgres, database map_e2e)
scripts/smoke-prod.sh # build and smoke-test the production compose stack (needs Docker)
```

Backend tests that need a database use `MAP_TEST_DATABASE_URL`
(default `postgresql+asyncpg://map:map@localhost:5432/map_test`; Compose creates `map_test`).
Tests marked `live` call real external providers and are excluded by default.

## Configuration

All settings come from environment variables prefixed `MAP_`; see [.env.example](.env.example).
No secrets are committed. In production the app refuses to start with the development JWT
secret or wildcard CORS.

## Documentation

- [Requirements, risks and decisions](docs/architecture/01-requirements-risks-decisions.md)
- [System architecture](docs/architecture/02-system-architecture.md)
- [Agents, tools and workflow engine](docs/architecture/03-agents-tools-workflow.md)
- [Implementation plan](docs/architecture/04-implementation-plan.md)
- [Dependencies](docs/architecture/dependencies.md)
- [Database design](docs/database/schema.md)
- [API contracts](docs/api/api-contracts.md)
- [Security controls](docs/security/README.md)
