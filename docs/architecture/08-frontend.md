# 08 — Frontend (Phase 10)

The web app in `frontend/` is a React 19 + TypeScript single-page app built with Vite and
styled with Tailwind using a strict monochrome token set (`src/styles/index.css`). It talks
only to the MAP API under `/api/v1`; in development Vite proxies `/api` to the backend so the
refresh cookie stays same-origin and `SameSite=Strict`.

## Layout

```
src/
  app/          router, query client, not-found page
  layouts/      AppLayout (navigation, pending-approval count, sign out, server status)
  components/ui shared primitives: Button, Field, TextInput, TextArea, PageHeader,
                StatusBadge, ErrorNotice, Loading, Empty, ServerStatus
  features/
    auth/       AuthProvider, context (useAuth), RequireAuth, Login and Register pages
    tasks/      NewTaskPage, TasksPage, TaskDetailPage
    workflows/  useWorkflowEvents (live SSE), WorkflowView, ActivityLog, levels()
    approvals/  ApprovalCard, ApprovalsPage
    results/    ResultsPage, ResultPage, ReportView, ChartImage
    agents/     AgentsPage
    knowledge/  KnowledgePage, FilePicker
    settings/   SettingsPage (profile, password, sessions)
  services/
    http.ts     apiFetch / apiRequest: auth header, one shared refresh on 401, problem+json
    session.ts  in-memory access token store
    auth.ts     login, register, refresh, logout, me
    events.ts   SSE parser and followWorkflow()
    api/        Zod schemas and one function per endpoint
  lib/          formatting and form helpers
```

## Decisions

- **Every response is validated.** `apiRequest` parses JSON with a Zod schema; a response that
  does not match becomes an `ApiError("invalid_response")` instead of rendering unchecked data.
  Field names mirror the backend's Pydantic models; the schemas were cross-checked against the
  generated OpenAPI document.
- **Tokens never touch storage.** The access token lives in memory (`session.ts`). On load the
  `AuthProvider` calls `POST /auth/refresh` once (httpOnly cookie plus the
  `X-Requested-With` CSRF header). A 401 anywhere triggers one shared refresh and one retry;
  if the refresh fails the token store empties and the app returns to the sign-in page.
- **Post-login redirects are same-app only** (`safeNext` rejects `//host`, `/\host` and
  absolute URLs).
- **Live progress uses fetch, not EventSource**, because EventSource cannot send the
  `Authorization` header and tokens must not go in URLs. `followWorkflow` parses
  `text/event-stream` incrementally, sends `Last-Event-ID` on reconnect, ignores ids it has
  already seen, honours the server's `retry`, backs off on errors (capped at 30 s), and stops
  at the server's `end` event or on a 403/404.
- **Events only trigger refetches.** `useWorkflowEvents` maps event families to TanStack Query
  keys (`node.*` → workflow; `workflow.*`/`task.*` → workflow, task, result; `approval.*` →
  approvals, workflow, task; `export.*` → result) and invalidates them in a 250 ms batch. The
  screen always shows server state, never state inferred from an event payload.
- **Reports render from structure, not HTML.** `ReportView` renders the `ReportDocument`
  (summary, sections, recommendations, limitations, sources) as React elements. Evidence URLs
  are links only for `http(s)`, with `rel="noopener noreferrer nofollow"`. Chart SVGs are
  fetched with the auth header and shown through `<img>` from a blob URL, so a chart can never
  run script or load sub-resources in the page (the server also checks SVGs).
- **Downloads** go through `fetch` with the auth header and a temporary blob URL, so no
  download token appears in a URL or the browser history.
- **Status is shape and text, not colour:** ■ done, □ in progress or waiting, ✕ failed,
  always with the status word.
- **Destructive actions ask in place.** Deleting a file shows Delete / Keep inline; cancelling
  a task is a separate, explicit button. Approvals show the exact action, parameters and risk
  text before Approve / Reject.

## Screens

| Route | Screen | Data |
| --- | --- | --- |
| `/login`, `/register` | Sign in, create account | `/auth/login`, `/auth/register` |
| `/` | New task: goal, instructions, files (upload or pick READY files), formats, plan-approval toggle | `/files`, `POST /tasks` |
| `/tasks` | Search and filter tasks | `/tasks?q&status&cursor` |
| `/tasks/:id` | Task: goal, waiting approvals inline, result summary, plan by stage, activity log, run picker, cancel, run again | `/tasks/{id}`, `/workflows/{id}`, SSE, `/approvals?task_id`, `/tasks/{id}/result` |
| `/approvals` | Approval inbox (waiting or all) | `/approvals`, `POST /approvals/{id}/decision` |
| `/results`, `/results/:id` | Result history; report, verification, downloads, on-demand exports | `/results`, `/results/{id}`, `/artifacts/{id}/download`, `POST /exports` |
| `/agents` | Agent catalogue | `/agents` |
| `/knowledge` | File library: upload, search, delete | `/files` |
| `/settings` | Profile, password, signed-in sessions | `/users/me`, `/users/me/password`, `/auth/sessions` |

The implementation plan sketched the task page with tabs; it shipped as one page with
sections (approvals and result first, then plan, then activity) because the person usually
needs to see what is waiting for them before the plan detail.

## Tests

`pnpm test` runs vitest with jsdom against a fake API (`tests/utils.tsx: mockApi`), so the
tests exercise the real routing, auth flow, query cache and SSE parser without a server:

- `events.test.ts`: SSE parsing across split chunks, comments, multi-line data, `retry`;
  `followWorkflow` sends the token and `Last-Event-ID`, drops already-seen ids, stops at `end`,
  gives up on 404.
- `AppLayout.test.tsx`: session restore from the refresh cookie; signed-out redirect to sign
  in and back to the original page; the bearer token and CSRF header are sent.
- `tasks.test.tsx`: creating a task sends the exact body and opens it; the task page shows the
  plan by stage and live activity, and approving a tool action posts the decision.
- `results.test.tsx`: the report renders from structure, only http(s) evidence is linked,
  and requesting an export posts the right body.
- `lib.test.ts`, `http.test.ts`, `ServerStatus.test.tsx`: helpers, the HTTP layer, readiness.

Not covered here: a real browser against a real backend. That is Phase 11 (Playwright).

## End-to-end tests (Phase 11)

`pnpm e2e` (in `frontend/`) runs Playwright in Chromium against the real stack:

- `backend/tests/e2e/serve.py` starts the API, the file processor and the workflow engine in
  one process on port 8001, after resetting and migrating the `map_e2e` database. The only
  stand-in is the model: a scripted mock returns fixed, valid JSON for each agent. Uploads,
  scanning hook, file processing, RLS, the engine's leases and state machine, the data
  computation, chart rendering, verification, report delivery, PDF export in the isolated
  renderer, SSE and cookies are all real.
- The web app is the production build served by `vite preview`, which proxies `/api` to it.

| Spec | What it proves |
| --- | --- |
| `auth.spec.ts` | Signed-out redirect and return to the requested page; a reload keeps the session through the httpOnly refresh cookie; sign out ends it; a wrong password is refused. |
| `task-flow.spec.ts` | Upload a CSV and wait for READY; create a task with plan approval; the plan appears with live activity; approve it; the run completes; the result shows the report, a passing verification and the chart; the PDF downloads and starts with `%PDF-`; the result is listed. A second user cannot open the first user's task. |

Passing E2E tests say the product works end to end with a well-behaved model. They say
nothing about the quality of a real model's plans or reports; no real provider has been run.

Prerequisites: Postgres with a `map` role (`MAP_E2E_DATABASE_URL`, default
`postgresql+asyncpg://map:map@localhost:5432/map_e2e`, database must exist), the backend
environment (`uv sync`; `MAP_E2E_PYTHON` picks the interpreter, default `.venv/bin/python`),
the Pango/Cairo libraries for PDF export, and a Chromium for Playwright. CI runs the suite in
the `e2e` job and keeps the HTML report when it fails.
