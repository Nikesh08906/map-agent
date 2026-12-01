# Dependencies

Policy: every direct dependency is pinned to an exact version that had been public for at
least two weeks when it was chosen (backend enforces this with `exclude-newer` in
`backend/pyproject.toml`). Transitive versions are locked in `backend/uv.lock` and
`frontend/pnpm-lock.yaml`. A dependency is added only with a reason recorded here.

Pinned on 2026-11-30 (Phase 2).

## Runtimes and tools

| Tool | Version | Notes |
|------|---------|-------|
| Python | 3.12 | `backend/.python-version` |
| uv | 0.11.32 | Python package manager; lockfile `uv.lock` |
| Node.js | 22 LTS | |
| pnpm | 10.28.0 | `packageManager` field in `frontend/package.json` |
| PostgreSQL | 16.11 | `postgres:16.11-bookworm` locally and in CI; Supabase in production |

## Backend runtime

| Package | Version | Why |
|---------|---------|-----|
| fastapi | 0.163.1 | HTTP API and OpenAPI generation |
| uvicorn[standard] | 0.54.0 | ASGI server |
| pydantic | 2.14.3 | Typed contracts (API, agents, plans) |
| pydantic-settings | 2.16.3 | Environment-based configuration |
| sqlalchemy[asyncio] | 2.1.8 | ORM and query layer |
| asyncpg | 0.32.0 | Async PostgreSQL driver |
| alembic | 1.20.1 | Schema migrations |
| structlog | 26.1.0 | Structured JSON logging |
| prometheus-client | 0.26.0 | `/metrics` |
| httpx | 0.28.1 | Outbound HTTP (LLM providers, research tools) and test client |
| argon2-cffi | 25.1.0 | Argon2id password hashing (Phase 3) |
| pyjwt | 2.15.1 | Access-token signing and validation (Phase 3) |
| email-validator | 2.4.0 | Email validation for Pydantic `EmailStr` (Phase 3) |

## Backend development

| Package | Version | Why |
|---------|---------|-----|
| pytest | 9.2.0 | Test runner |
| pytest-asyncio | 1.5.0 | Async tests |
| asgi-lifespan | 2.1.0 | Runs app startup/shutdown in tests |
| ruff | 0.17.5 | Lint and format |
| mypy | 2.4.1 | Static typing (strict) |
| import-linter | 2.16 | Enforces module boundaries from `02-system-architecture.md` |

## Frontend runtime

| Package | Version | Why |
|---------|---------|-----|
| react, react-dom | 19.3.1 | UI |
| react-router | 8.5.1 | Routing |
| @tanstack/react-query | 5.107.1 | Server state, cache invalidation from SSE |
| zod | 4.6.7 | Response and form validation |

## Frontend development

| Package | Version | Why |
|---------|---------|-----|
| vite | 8.3.8 | Dev server and bundler |
| @vitejs/plugin-react | 6.3.0 | React support for Vite |
| tailwindcss, @tailwindcss/vite | 4.3.5 | Styling with monochrome design tokens |
| typescript | 6.0.3 | TypeScript 7 exists but typescript-eslint 8.72 supports `<6.1` |
| eslint | 10.15.0, @eslint/js 10.0.1, typescript-eslint 8.72.2, eslint-plugin-react-hooks 7.1.1, eslint-plugin-react-refresh 0.5.8, globals 17.14.0 | Linting |
| prettier | 3.10.1 | Formatting |
| vitest | 5.1.0, jsdom 31.0.1 | Unit and component tests |
| @testing-library/react 16.3.3, jest-dom 7.0.1, user-event 14.6.10 | | Component testing |
| @types/react 19.3.0, @types/react-dom 19.3.0, @types/node 22.19.1 | | Types |

## Planned (added in the phase that needs them, with versions checked then)

python-multipart, pypdf, python-docx, openpyxl, pandas, pyarrow,
defusedxml, Pillow, S3 client (Phase 4) · vl-convert-python, WeasyPrint, Jinja2 (Phases 6 and 9) ·
Radix UI primitives, React Hook Form, openapi-typescript, Playwright (Phase 10–11).

## Open item: local S3-compatible storage image

MinIO no longer publishes free pre-built container images, so the local object store is chosen
in Phase 4 (candidates: a pinned last-published MinIO image, SeaweedFS or Garage). The storage
code depends only on the S3 API, so this choice doesn't affect application code. Production
default remains Supabase Storage over its S3 protocol.
