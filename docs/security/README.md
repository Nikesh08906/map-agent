# MAP — Security (implemented controls)

This file records what is **implemented and tested**. The target design is in
`docs/architecture/02-system-architecture.md` §5. Updated at the end of each phase.

## Authentication (Phase 3)

| Control | Implementation | Tests |
|---------|----------------|-------|
| Password hashing | Argon2id (argon2-cffi defaults: t=3, 64 MiB, p=4); hashes upgraded on login if parameters change | `tests/unit/test_security.py` |
| Password policy | ≥ 12 chars, ≤ 128, no leading/trailing spaces, must not contain the email's local part, not trivially repetitive | `test_register_rejects_weak_passwords` |
| Account enumeration | Login returns the same 401 message for unknown email and wrong password; a dummy hash is verified for unknown emails so timing is similar. Registration does reveal that an email is taken (409) — accepted trade-off for usability. | `test_login_failures_are_indistinguishable` |
| Access tokens | JWT HS256, 15 min, checks `iss`, `aud`, `exp`, `nbf`, `typ`; `alg=none` and foreign signatures rejected. Returned in the body and kept in memory by the client (never in a cookie or localStorage). | `test_invalid_access_tokens_are_rejected`, `test_alg_none_is_rejected` |
| Session check | Every authenticated request also checks the user is active and the token's session (refresh family) is still live, so logout, session revocation, password change and reuse detection take effect immediately rather than after 15 minutes. | `test_logout_ends_the_session`, `test_sessions_list_and_revoke` |
| Refresh tokens | 64-char random opaque token; only its SHA-256 is stored. Cookie: `HttpOnly; Secure; SameSite=Strict; Path=/api/v1/auth`. Rotated on every use; absolute session lifetime 14 days is never extended by rotation. | `test_login_sets_hardened_refresh_cookie` |
| Reuse detection | Presenting an already-rotated refresh token revokes the whole session family and is audited. | `test_refresh_rotates_and_detects_reuse` |
| CSRF | Cookie-authenticated endpoints (`/auth/refresh`, `/auth/logout`) require `X-Requested-With: XMLHttpRequest`, which cross-site pages can't send without a CORS preflight; CORS only allows the configured frontend origin. Other endpoints use the `Authorization` header, which browsers never attach automatically. | `test_refresh_requires_csrf_header` |
| Password change | Requires the current password; revokes all other sessions. | `test_password_change_revokes_other_sessions` |
| Disabled accounts | Existing access and refresh tokens stop working immediately. | `test_inactive_user_cannot_use_existing_tokens` |

## Rate limiting

- Login: 5 failed attempts per (IP, email) per 15 minutes → `429` with `Retry-After`. A successful login clears the counter.
- Auth endpoints: 30 requests per minute per IP.
- **Limitation:** counters are kept in each API process's memory. With N API replicas, the effective limit is up to N× higher, and counters reset on restart. Replace `app/security/rate_limit.RateLimiter` with a shared backend (Redis or Postgres) before running multiple replicas on the public internet.
- Client IP comes from the ASGI connection. Behind a proxy, uvicorn's `--proxy-headers` is used and `FORWARDED_ALLOW_IPS` must be set to the proxy's address only, or clients could spoof their IP.

## Authorization and data isolation

- Every resource owned by a user is looked up with the owner's id; a resource owned by someone else returns **404**, never 403, so its existence isn't revealed.
- `tests/integration/test_isolation.py` is the cross-user harness. It **fails automatically** when a new API route with a path parameter is added without an isolation case, so coverage grows with the API.
- **Row-Level Security (Phase 4)** is enabled and forced on every table with an `owner_id`
  (tasks, files, knowledge_chunks, workflows, workflow_events, approval_requests, results,
  artifacts, model_usage). After authentication the API sets the transaction-local
  `app.user_id`; trusted background workers set `app.bypass_rls`. Without either, those tables
  return no rows. This backs up, but does not replace, the owner checks in every repository.
  Tested in `tests/integration/test_row_security.py`.
- **RLS deployment requirement:** PostgreSQL exempts superusers and roles with `BYPASSRLS` from
  all policies. The API and workers must connect as an ordinary role that owns (or is granted
  access to) the tables. On Supabase, create a dedicated role rather than using `postgres`.
- **Fix in Phase 4:** the Phase 3 harness discovered routes in a way that missed routes in
  nested routers, so its coverage check passed without checking anything. It now reads the
  OpenAPI document, asserts it found routes, and covers every task, file and session route.

## File uploads and processing (Phase 4)

| Control | Implementation | Tests |
|---------|----------------|-------|
| Allow-list | Only PDF, DOCX, TXT/LOG, MD, CSV, XLSX, JSON, PNG/JPEG/GIF/WEBP, ZIP and listed source-code extensions. Legacy `.doc`/`.xls`, RAR, 7z, tar and executables are rejected. `GET /files/supported-types` publishes the list. | `tests/unit/test_uploads.py` |
| Content detection | Type comes from the bytes (magic numbers, ZIP members such as `word/document.xml`, UTF-8 validity), and must agree with the extension. The client's `Content-Type` is ignored. | same |
| Size limits | 50 MB per file (configurable), enforced while streaming; JSON bodies capped at 1 MB by middleware that also counts streamed bytes, not just `Content-Length`. | `test_upload_size_limit`, `test_json_body_size_limit` |
| Quota | 2 GB per user (configurable). | `test_storage_quota` |
| Storage keys | `users/<owner>/files/<uuid7>`; the user's file name is stored only as sanitised metadata. | `test_sanitize_filename` |
| ZIP safety | Checked at upload and again before extraction: ≤ 500 entries, ≤ 200 MB total, ≤ 50 MB per entry (real size enforced while streaming, not the declared size), compression ratio ≤ 100, no absolute/`..`/drive paths, no symlinks, no encrypted or nested archives. Members are extracted as separate files and validated like uploads. | `test_unsafe_zips_are_rejected`, `test_zip_members_become_files` |
| Parser isolation | Every parse runs in a fresh `python -I` subprocess with a resident-memory watchdog (the parent samples the child's RSS every 50 ms and kills it past the budget, 1 GB by default; `RLIMIT_AS` is only a backstop at 4x, because native libraries reserve much more virtual memory than they use), CPU-time limit, 64 file descriptors, an empty environment (no secrets) and a wall-clock timeout, so a malicious document can't exhaust the worker. Pillow's decompression-bomb guard is on; openpyxl uses defusedxml; python-docx disables XML entity resolution. | `tests/unit/test_parsing.py` (incl. memory limit and image bomb) |
| Malware scanning | Optional ClamAV (`clamd` INSTREAM). Infected files are marked `REJECTED`, their stored bytes deleted and downloads refused. Without a scanner, files are `NOT_SCANNED`, never `CLEAN`. | `test_infected_file_is_rejected_and_not_downloadable` (scanner stubbed; ClamAV itself is not exercised in CI) |
| Downloads | Authorised stream only; `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox`, `Cache-Control: private, no-store`; each download is audited. | `test_upload_process_and_download_pdf` |
| Durable processing | Files are claimed from Postgres with a 5-minute lease; a crashed worker's file is reclaimed; after 3 attempts it is marked `FAILED` instead of retrying forever. | `test_crashed_processing_is_retried_then_failed` |

## AI provider keys (Phase 5)

- Keys are read only from `MAP_*_API_KEY` environment variables as `SecretStr` (masked in
  `repr` and logs). They are never stored in the database or sent to the frontend.
- Gemini's key goes in the `x-goog-api-key` header, not the URL, so it can't end up in proxy or
  access logs. Others use `Authorization: Bearer`.
- Provider error messages are truncated to 500 characters and never include request headers.
  Tested: `test_http_errors_are_normalised` asserts the key is absent from every error.
- Redirects are not followed, so a misconfigured base URL can't bounce a key elsewhere.
- The mock provider can't be enabled in production (startup check).

## Tools and agents (Phase 6a)

- Agents call tools only through `ToolContext`: node allow-list, input validation, approval by
  hash of the exact input for gated tools, timeouts. Tested in `tests/unit/test_tool_context.py`.
- Tools only read files attached to the task, owned by the user and `READY`; datasets and
  computations live under the task's own storage prefix. Tested in
  `tests/integration/test_tools.py` (other task's file, other user's file and dataset).
- Dataframe operations run in the same resource-limited, environment-free subprocess as the
  parsers, so a huge or hostile table can't exhaust the worker.
- Prompt injection: file contents reach models as data inside typed prompts; model output is
  constrained to typed operation menus, numbers are computed by code, and quotes are checked
  against the source. No 6a tool can write outside the task workspace or reach the network.
- Tool errors never include the underlying exception message (it can echo user data).

## Code execution (Phase 6b)

- User or model code never runs in the API or worker. It runs only in the sandbox-runner's
  throw-away containers (no network, read-only root, nobody user, no capabilities, memory/CPU/
  process/time limits, no host mounts, no secrets). Details and tests:
  [docs/architecture/06-tools-and-agents.md](../architecture/06-tools-and-agents.md#6b-sandbox-runner-code-tools-coding-agent).
- Running tests or scripts needs the user's approval of the exact files (hash of the input).
- **The sandbox-runner holds the Docker socket, which is root-equivalent on its host.** Never
  publish its port; keep it on a private network with the worker only; give it its own VM in
  production; prefer gVisor (`SANDBOX_RUNTIME=runsc`). The runner refuses to start without a
  32+ character token.
- Known limits: Docker's default seccomp profile is used (no custom profile yet); cgroup
  limits depend on the host's cgroup setup; containers share the host kernel unless gVisor is
  used.

## Web access (Phase 6c)

| Control | Implementation | Tested in |
|---|---|---|
| Approval | `web.search` and `web.fetch` both require the user's approval of the exact batch of queries or URLs (hash-bound); the agent's checkpoints make sure approved calls aren't repeated. | `tests/integration/test_research.py` |
| SSRF guard | http(s) only, no URL credentials, ports 80/443, no internal host names; every resolved address must be public (loopback, RFC 1918, link-local incl. `169.254.169.254`, CGNAT, multicast, reserved, IPv6 ULA and IPv4-mapped all refused). | `tests/unit/test_web.py` |
| DNS rebinding | The connection goes to the checked IP; the host name is sent as `Host` and TLS SNI so certificates are still verified against it. Environment proxies are ignored because a proxy would resolve the name again. | `tests/unit/test_web.py` |
| Redirects | Followed manually, max 5, each hop checked again. | `tests/unit/test_web.py` |
| Size and type | Body capped after decompression (2 MB default, gzip bombs truncated); only text-like types read; HTML reduced to text by the standard-library parser, nothing executed. | `tests/unit/test_web.py` |
| Search key | `MAP_SEARCH_API_KEY` is a `SecretStr`, sent only in a header to the fixed provider endpoint, never logged; the approval card shows only the queries. | `tests/unit/test_web.py` |
| Prompt injection | Pages and results are labelled as data in prompts; quotes are checked against fetched text; claims must cite verified findings; numbers in analysis must appear in cited evidence. | `tests/integration/test_research.py`, `test_viz_analysis.py` |
| Charts | Drawn by code from recorded computations; every label XML-escaped; no script, no external references. | `tests/unit/test_viz.py` |

## Audit log

Recorded in `audit_logs`: `auth.register`, `auth.login`, `auth.login_failed`, `auth.logout`,
`auth.refresh_reuse_detected`, `auth.session_revoked`, `auth.password_changed`,
`auth.password_change_failed`, `user.profile_updated`, `file.uploaded`, `file.downloaded`,
`file.deleted`, `task.created`, `task.deleted`. Each row has user, IP, user agent and
request id. Failure records are committed even though the request returns an error.

## Error responses and logging

- All errors are RFC 9457 `application/problem+json` with a request id; no stack traces, SQL or connection details.
- Logs are JSON; keys such as `password`, `token`, `authorization`, `cookie`, `api_key` are redacted.

## Configuration safety

In `production` the app refuses to start with the development JWT secret, a secret shorter than
32 characters, or wildcard CORS.

## Not yet implemented

OCR for scanned PDFs (not planned for v1); the approval API and UI (Phase 8; the tools
already stop and wait for an approval);
email verification and password reset (not in the v1 spec; would need an email provider).
