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
| python-multipart | 0.0.33 | Multipart upload parsing for FastAPI (Phase 4) |
| boto3 | 1.44.3 | S3-compatible object storage client (Phase 4) |
| pypdf | 7.1.0 | PDF text and metadata extraction (Phase 4) |
| python-docx | 1.2.0 | DOCX reading (Phase 4) and the Word report export (Phase 9) |
| weasyprint | 70.0 | PDF report export from our escaped HTML (Phase 9, D-9). Needs Pango/HarfBuzz system libraries (installed in the Dockerfile and CI). Runs in the isolated runner with a URL fetcher that refuses every resource |
| cairosvg | 2.9.1 | Our chart SVGs to PNG for the Word export (Phase 9). Needs libcairo; `unsafe=False` refuses external files and XML entities |
| openpyxl | 3.1.5 | XLSX reading (Phase 4) |
| defusedxml | 0.7.1 | Hardened XML parsing; openpyxl uses it automatically when installed |
| pillow | 13.0.0 | Image validation, metadata and decompression-bomb protection (Phase 4) |
| pandas | 3.1.1 | Data Agent operations, run only inside the isolated data runner (Phase 6) |
| pyarrow | 26.0.1 | Parquet storage of intermediate datasets (Phase 6) |

## Backend development

| Package | Version | Why |
|---------|---------|-----|
| pytest | 9.2.0 | Test runner |
| pytest-asyncio | 1.5.0 | Async tests |
| asgi-lifespan | 2.1.0 | Runs app startup/shutdown in tests |
| moto[s3] | 5.2.5 | In-process S3 mock for storage tests (not a live integration) |
| pandas-stubs | 3.1.0.261029 | Type stubs for mypy |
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
| @playwright/test | 1.63.0 | Browser end-to-end tests (Phase 11); matches the Chromium build Playwright 1.63 installs |
| prettier | 3.10.1 | Formatting |
| vitest | 5.1.0, jsdom 31.0.1 | Unit and component tests |
| @testing-library/react 16.3.3, jest-dom 7.0.1, user-event 14.6.10 | | Component testing |
| @types/react 19.3.0, @types/react-dom 19.3.0, @types/node 22.19.1 | | Types |

## Planned (added in the phase that needs them, with versions checked then)

Jinja2 is not needed: the report HTML is built in code with every value escaped. Radix UI primitives, React Hook Form, openapi-typescript, Playwright (Phase 10–11).

## Storage decision (Phase 4)

MinIO no longer publishes free pre-built images, so local development uses the filesystem
backend on a Docker volume instead of a local S3 server. The S3 backend is exercised in tests
against moto (an in-process mock) and is the production default against Supabase Storage's S3
endpoint. A live check against a real bucket still has to be run once credentials exist.

## sandbox-runner (`sandbox-runner/pyproject.toml`)

fastapi 0.163.1, uvicorn 0.54.0, pydantic 2.14.3, pydantic-settings 2.16.3 (same pins as the
backend); dev: pytest 9.2.0, pytest-asyncio 1.5.0, httpx 0.28.1, ruff 0.17.5, mypy 2.4.1. The
Docker CLI comes from the `docker:29.0.4-cli` image. The job image installs ruff 0.17.5 and
pytest 9.2.0 on `python:3.12.12-slim-bookworm`.

## Container images

| Image | Tag | Use |
|-------|-----|-----|
| postgres | 16.11-bookworm | Local and CI database |
| node | 22.21.1-bookworm-slim | Local frontend dev server |
| clamav/clamav | 1.4.7 | Optional malware scanning (`--profile scan`) |
| python | 3.12.12-slim-bookworm | Base of the sandbox job image and the runner |
| docker | 29.0.4-cli | Docker CLI copied into the runner image |
