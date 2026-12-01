# syntax=docker/dockerfile:1
# The sandbox-runner is the only service with access to the Docker socket. Keep it on a
# private network; it authenticates callers with SANDBOX_TOKEN.
FROM docker:29.0.4-cli AS dockercli

FROM python:3.12.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
RUN pip install --no-cache-dir uv==0.11.32
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-install-project --no-dev
COPY runner ./runner
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8080
CMD ["uvicorn", "--factory", "runner.app:create_app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
