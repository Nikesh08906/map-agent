# Throw-away execution image for untrusted Python. Started only by the sandbox-runner, with
# no network, a read-only root filesystem, a tmpfs work directory and strict limits.
FROM python:3.12.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp PIP_NO_CACHE_DIR=1
RUN pip install --no-cache-dir ruff==0.17.5 pytest==9.2.0 \
    && rm -rf /root/.cache
COPY entry.sh /usr/local/bin/sandbox-entry
RUN chmod 0755 /usr/local/bin/sandbox-entry
USER 65534:65534
WORKDIR /work
ENTRYPOINT ["/usr/local/bin/sandbox-entry"]
