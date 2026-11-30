# MAP — Multi-Agent Task Automation Platform

MAP lets a user describe a goal, attach files, and have a coordinated set of specialised AI
agents plan, execute, verify and report on the work. The user can watch real execution
progress, approve sensitive actions, and download verified deliverables.

> **Status: Phase 11 of 12 (end-to-end tests).** The backend is functionally complete: database,
> authentication, file upload and safe processing, tasks, row-level security, the AI provider
> layer, the tool framework, the isolated code sandbox, SSRF-guarded web access, all nine
> agents and the workflow engine. A task is planned by the Manager Agent, the person approves
> the plan and any sensitive tool call, steps run in dependency order (in parallel where
> possible), a failed verification triggers up to two targeted repair rounds, and only a
> verified report is delivered: as Markdown, PDF and Word, with CSV/JSON data exports and
> authorised downloads. The web app covers sign-in, creating tasks with files, live progress
> over SSE, approvals, results with downloads, the agent catalogue, the file library and
> account settings ([frontend notes](docs/architecture/08-frontend.md)). Playwright tests drive
> the whole flow in a real browser against the real backend; deployment (Phase 12) remains. See
> [the implementation plan](docs/architecture/04-implementation-plan.md).

## Repository layout

```
backend/         FastAPI application (Python 3.12, uv)
  app/           api · services · orchestration · agents · tools · providers · storage · ...
  migrations/    Alembic migrations
  tests/         unit and integration tests
frontend/        React + TypeScript + Vite + Tailwind (pnpm)
docs/            architecture, API, database, security, deployment, user guide
infrastructure/  container and database bootstrap files
docker-compose.yml
```

Module boundaries are enforced in CI by `import-linter` (see `backend/pyproject.toml`).

## Prerequisites

- Docker with Compose v2, **or** for running without containers: Python 3.12, [uv](https://docs.astral.sh/uv/) 0.11+, Node.js 22, pnpm 10, PostgreSQL 16.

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
