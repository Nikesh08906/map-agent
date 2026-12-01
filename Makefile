.PHONY: setup check backend-check frontend-check up down

setup:            ## install backend and frontend dependencies
	cd backend && uv sync --frozen
	cd frontend && pnpm install --frozen-lockfile

backend-check:    ## lint, format, types, architecture contracts, tests
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy \
		&& uv run lint-imports && uv run pytest

frontend-check:   ## lint, format, types, tests, production build
	cd frontend && pnpm lint && pnpm format:check && pnpm typecheck && pnpm test && pnpm build

check: backend-check frontend-check

up:
	docker compose up --build

down:
	docker compose down
