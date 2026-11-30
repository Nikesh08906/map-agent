# Deploying MAP

This guide takes MAP from a clean machine to a running production install. The tested path
is one Linux host running Docker Compose, with Supabase for PostgreSQL and file storage. Every
part is an ordinary container, so the same images run on any container platform.

```
              HTTPS                       Docker network (not published)
 browser ──► TLS proxy ──► web :8080 ──► api :8000 ──► PostgreSQL (Supabase)
                           (nginx +       file-worker ─► Object storage (Supabase S3)
                            static app)   workflow-worker ×N ─► AI providers, sandbox-runner
```

- **web**: the built React app served by nginx. It proxies `/api` to the API, so the app and
  API share one origin and the refresh cookie stays `SameSite=Strict`. It also sets the
  security headers (CSP, `nosniff`, `frame-ancestors 'none'`).
- **api**: the FastAPI app. It is stateless, so you can run several behind `web`.
- **file-worker**: scans and processes uploads.
- **workflow-worker**: plans tasks and runs agent steps. Scale it out freely: work is claimed
  from Postgres with leases, and a crashed worker's steps are taken over when the lease
  expires.
- **migrate**: runs `alembic upgrade head` once, before the others start.
- **sandbox-runner** (optional): runs the Coding Agent's code in throw-away containers.

`scripts/smoke-prod.sh` brings this exact stack up in a throw-away project and checks it.
The `deploy-smoke` job in CI runs it on every pull request.

## 1. Prerequisites

- A Linux host with Docker Engine 24+ and the Compose plugin. 2 vCPU and 4 GB RAM is enough
  for a small team; add memory per extra workflow worker.
- A domain name, and a TLS terminator in front of port 8080 (Caddy, nginx, Traefik or a
  cloud load balancer).
- A Supabase project, or any PostgreSQL 16 plus any S3-compatible bucket.
- At least one AI provider key: Gemini, Groq, OpenRouter or Mistral. Without one, no agent
  can run, and the Agents page says so.

## 2. Database (Supabase)

1. Create the project. In **Project Settings > Database**, copy the **session mode**
   connection string (port 5432). The transaction pooler (port 6543) also works, but then set
   `MAP_DATABASE_DISABLE_STATEMENT_CACHE=true`.
2. Create MAP's own database role. Row-level security does not apply to superusers or
   `BYPASSRLS` roles, and Supabase's `postgres` role has `BYPASSRLS`. Connected as
   `postgres`, users' rows would only be separated by application code. Run this once, as
   `postgres`:

   ```sh
   psql "postgresql://postgres:<password>@db.<ref>.supabase.co:5432/postgres" \
     -v app_password="$(openssl rand -hex 24)" -f infrastructure/postgres/app-role.sql
   ```

   The script creates `map_app` (login, no superuser, no `BYPASSRLS`), installs `citext`, and
   lets `map_app` create tables in `public`. It stops with an error if the role could bypass
   RLS. Keep the password you passed: it goes in `MAP_DATABASE_URL`.
3. Migrations run as `map_app`, so `map_app` owns MAP's tables. The policies are `FORCE`d,
   so they apply to the owner too.

**Backups:** Supabase takes daily backups on paid plans. For a self-hosted database, schedule
`pg_dump`, keep copies off the host, and test a restore.

## 3. File storage (Supabase Storage)

1. In **Storage**, create a bucket named `map-private` and leave **Public** off. MAP never
   serves files from the bucket directly: every download goes through the API, which checks
   ownership first.
2. In **Storage > S3 Connection**, enable the S3 protocol and create an access key. Copy the
   endpoint (`https://<ref>.supabase.co/storage/v1/s3`), the region, the key id and the
   secret.
3. Bucket policy: only that key needs access. Do not add public read policies.

Any S3-compatible store works the same way (AWS S3, Cloudflare R2, MinIO). Set
`MAP_S3_ENDPOINT_URL` for anything except AWS.

## 4. Configure

```sh
git clone https://github.com/Nikesh08906/map-agent.git && cd map-agent
cp .env.production.example .env.production
chmod 600 .env.production
```

Fill in `.env.production`. Every setting is described in `.env.example`.

| Setting | Value |
| --- | --- |
| `MAP_DATABASE_URL` | `postgresql+asyncpg://map_app:<password>@db.<ref>.supabase.co:5432/postgres` |
| `MAP_JWT_SECRET` | `openssl rand -hex 32` (changing it later signs everyone out) |
| `MAP_CORS_ALLOW_ORIGINS` | your public origin, e.g. `https://map.example.com` |
| `MAP_STORAGE_BACKEND`, `MAP_S3_*` | `s3` and the values from step 3 |
| `MAP_GEMINI_API_KEY` (etc.) | at least one provider key; optional `MAP_LLM_ROUTES` per agent |
| `MAP_SANDBOX_URL`, `MAP_SANDBOX_TOKEN` | only if you run the sandbox (section 7) |
| `MAP_SEARCH_PROVIDER`, `MAP_SEARCH_API_KEY` | optional; turns on the Research Agent |

The API refuses to start in production if any of these is true:

- `MAP_JWT_SECRET` is shorter than 32 characters or still the development value.
- CORS allows `*`.
- S3 keys are missing while S3 storage is selected.
- The mock AI provider is enabled.
- A sandbox URL is set without a token.

## 5. Start

```sh
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
docker compose -f docker-compose.prod.yml --env-file .env.production ps
curl -fsS http://127.0.0.1:8080/api/v1/health/ready   # {"status":"ok",...}
```

The order is automatic. `migrate` runs first, and `api` and the workers wait for it to finish
successfully. If a migration fails, nothing else starts. Check the cause with
`docker compose ... logs migrate`.

Point your TLS terminator at `127.0.0.1:8080` and forward `X-Forwarded-Proto` and
`X-Forwarded-For`. A minimal Caddy example:

```
map.example.com {
  reverse_proxy 127.0.0.1:8080 {
    flush_interval -1   # stream Server-Sent Events immediately
  }
}
```

Open the site, create the first account, and check the **Agents** page: each agent shows
whether it is available, and why not if it isn't.

## 6. Operate

- **Scale workers:** add `--scale workflow-worker=3` to the `up` command. Each worker runs
  `MAP_WORKFLOW_WORKER_CONCURRENCY` steps at once (default 4).
- **Upgrade:** `git pull`, then the same `up -d --build`. Migrations run before the new API
  starts. Workers stop on SIGTERM; a step cut off mid-run is retried by another worker when
  its lease expires.
- **Health:** `GET /api/v1/health/live` checks the process, and `GET /api/v1/health/ready`
  checks the database and storage. The containers have Docker health checks too.
- **Logs:** every service writes JSON lines to stdout, with a `request_id` on API requests.
  The same id is sent to the browser in `X-Request-ID` and shown in error messages, so a
  user's report leads straight to the log line. Ship stdout to any collector (Loki,
  CloudWatch, Datadog). Model usage and cost per call are recorded in the database
  (`model_usage`).
- **Monitoring:** alert on readiness failures, on `engine.tick_failed` and
  `worker.stopped` log events, and on tasks stuck in `RUNNING` (the API's task list filters
  by status).
- **Retention:** on-demand exports expire after 30 days, and the workflow worker deletes
  them.

## 7. Code sandbox (optional)

The Coding Agent runs generated Python only inside the sandbox-runner. The runner holds the
Docker socket, which is root-equivalent on its host, so:

- Run it on a **separate VM** that holds nothing else. Install gVisor there and set
  `SANDBOX_RUNTIME=runsc`.
- Build the job image there: `docker build -t map-sandbox-python:0.1.0
  sandbox-runner/images/python`.
- Start the runner with a 32+ character `SANDBOX_TOKEN`. Expose its port only to the
  workflow workers, over a private network.
- On the MAP host, set `MAP_SANDBOX_URL` and `MAP_SANDBOX_TOKEN`.

For a single-host install you can use `--profile sandbox`. Read
[docs/security](../security/README.md) first: anyone who compromises the runner owns the
host.

## 8. Malware scanning (optional)

Add `--profile scan` and set `MAP_CLAMAV_HOST=clamav`. Without a scanner, files are marked
`NOT_SCANNED` (never "clean") and still go through type, size and archive checks.

## 9. Single host without Supabase

Add `--profile db` to run PostgreSQL in Compose. Set `POSTGRES_PASSWORD` and
`MAP_APP_DB_PASSWORD` in `.env.production`, and point `MAP_DATABASE_URL` at
`map_app@postgres:5432/map`. The `map_app` role is created on the volume's first start. With
`MAP_STORAGE_BACKEND=local`, files live in the `storage` volume; back it up along with the
database.

## 10. Checklist before going live

- [ ] `.env.production` is mode 600 and not in version control.
- [ ] MAP connects as `map_app`. The smoke script checks this; on Supabase, run
      `select rolbypassrls from pg_roles where rolname='map_app'`, which must return `f`.
- [ ] The bucket is private.
- [ ] TLS in front, and only the TLS proxy can reach port 8080.
- [ ] At least one AI provider key, and the Agents page shows agents as available.
- [ ] Backups are scheduled and a restore has been tested.
- [ ] Log shipping and the readiness alert are set up.
- [ ] If the Coding Agent is on: the sandbox is on its own VM, with gVisor.

## What has and has not been verified

- In CI, the `deploy-smoke` job builds both images from their Dockerfiles and runs the
  production compose stack with a local PostgreSQL. It checks migrations as `map_app`, the
  nginx proxy, the security headers, and sign-up and sign-in.
- The full product flow, from upload to plan approval to verified report to PDF download,
  is covered by the Playwright suite against the real backend with a scripted model.
- Not verified: a live Supabase project, a live S3 bucket, and real AI providers. No
  credentials were available while MAP was built. The integrations are implemented and
  unit-tested against fakes, and their failure modes are reported clearly at runtime, but
  run them once against your own accounts before relying on them.
