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
- Postgres Row-Level Security is **not enabled yet** (defence-in-depth, planned once task and file endpoints exist in Phase 4).

## Audit log

Recorded in `audit_logs`: `auth.register`, `auth.login`, `auth.login_failed`, `auth.logout`,
`auth.refresh_reuse_detected`, `auth.session_revoked`, `auth.password_changed`,
`auth.password_change_failed`, `user.profile_updated`. Each row has user, IP, user agent and
request id. Failure records are committed even though the request returns an error.

## Error responses and logging

- All errors are RFC 9457 `application/problem+json` with a request id; no stack traces, SQL or connection details.
- Logs are JSON; keys such as `password`, `token`, `authorization`, `cookie`, `api_key` are redacted.

## Configuration safety

In `production` the app refuses to start with the development JWT secret, a secret shorter than
32 characters, or wildcard CORS.

## Not yet implemented

File upload validation, archive safety, malware scanning (Phase 4); tool permissions, sandboxed
code execution, SSRF guard, prompt-injection boundaries (Phase 6); approvals (Phase 8);
email verification and password reset (not in the v1 spec; would need an email provider).
