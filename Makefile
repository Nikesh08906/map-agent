.PHONY: setup check backend-check frontend-check sandbox-check sandbox-image e2e up down

setup:            ## install backend and frontend dependencies
	cd backend && uv sync --frozen
	cd sandbox-runner && uv sync --frozen
	cd frontend && pnpm install --frozen-lockfile

backend-check:    ## lint, format, types, architecture contracts, tests
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy \
		&& uv run lint-imports && uv run pytest

frontend-check:   ## lint, format, types, tests, production build
	cd frontend && pnpm lint && pnpm format:check && pnpm typecheck && pnpm test && pnpm build

e2e:              ## Playwright against the real stack (needs Postgres and database map_e2e)
	cd frontend && MAP_E2E_PYTHON='uv run python' pnpm e2e

sandbox-image:    ## build the image the sandbox-runner starts for each job
	docker build -t map-sandbox-python:0.1.0 sandbox-runner/images/python

sandbox-check:    ## sandbox-runner lint, types, tests (escape tests need Docker + sandbox-image)
	cd sandbox-runner && uv run ruff check . && uv run ruff format --check . && uv run mypy \
		&& uv run pytest

check: backend-check sandbox-check frontend-check

up:
	docker compose up --build

down:
	docker compose down
