# Orchestration (Phases 7 and 8)

How a task becomes a plan, how the plan runs, and how the engine stays correct when workers
crash or run side by side. Code: `backend/app/orchestration/`, `app/agents/manager/`,
`app/repositories/workflows.py`, `app/workers/workflow_worker.py`.

## Lifecycle

```
POST /tasks ──► workflow PLANNING ──(Manager + validator)──► PLANNED
                                                    │ require_plan_approval
                                                    ├──► PLAN approval, task WAITING_FOR_APPROVAL ──approve──► RUNNING
                                                    │                                         reject/expire ──► CANCELLED
                                                    ▼
                                                RUNNING ──► VERIFYING ──► REPORTING ──► COMPLETED
                                                    │ any step fails (after retries), budget, verification FAIL
                                                    └──► FAILED            cancel ──► CANCELLED
```

## Planning

1. A worker leases a `PLANNING` workflow (`FOR UPDATE SKIP LOCKED`, lease 2 min).
2. The **Manager Agent** gets the goal, instructions, the task's ready files (name, type,
   size), and the catalogue of agents *available right now* (provider configured, search key
   present, and so on). It returns a `PlanProposal`: domain, rationale, success criteria, and
   up to 12 worker steps, each with a role, objective, `depends_on`, files, role-specific
   `params`, and an optional `condition` ("run only if step X produced charts").
3. **`validate_plan`** (code, not a model) checks: unique keys, known and available roles,
   no system roles, dependencies exist, no cycles, files belong to the task and suit the role
   (e.g. DATA takes CSV/XLSX), params use only the keys the role allows, conditions point at
   dependencies, and inputs can exist (charts need a DATA step before them). It then
   appends the fixed tail: `verify` (VERIFICATION, depends on every worker step) and `report`
   (REPORT, depends on `verify`). These two are `is_system` and always present.
4. On validation errors the Manager gets one repair round with the exact error list. A second
   invalid plan fails the workflow with the errors as the reason.
5. Nodes and edges are stored, `plan.ready` is emitted, and either a PLAN approval request is
   created (default) or the workflow starts.

## Running steps

- **Promotion** (`_promote`) runs to a fixpoint after every change: a `PENDING` node whose
  dependencies are all finished becomes `READY`, or `SKIPPED` when its condition is false or
  it has nothing to work on (`NoInputError`). Skips propagate.
- **Claiming** (`claim_ready_node`): find a workflow with due `READY` nodes, lock the workflow
  row, then take one of its nodes with `SKIP LOCKED`. Several workers (and the `concurrency`
  slots within one worker) therefore run independent steps of the same workflow in parallel.
- **Inputs are built by code** (`inputs.build_input`) from stored ancestor outputs, never
  written by a model. Each piece is recorded as a `Handoff` row (`from` step, what was taken:
  claims, computations, charts, status), so every input can be traced.
- **Execution**: each attempt is an `AgentExecution` row. The agent runs with a budgeted LLM
  client, the node's allowed tools only, workspace checkpoints (so a re-run after an approval
  does not repeat model or web calls), a timeout, and a watcher that renews the lease and
  stops the step when cancellation is requested.
- **Outcomes**:
  - ok: output stored as `AgentOutput`; VERIFICATION also stores a `VerificationReport`;
  - retryable error: back to `READY` with exponential backoff, at most `max_attempts` (3);
  - approval needed: a `TOOL_ACTION` approval is created for the exact tool input (hash), the
    node goes to `WAITING` and the task to `WAITING_FOR_APPROVAL` (see Approvals below);
  - failure: the node fails, pending nodes are cancelled, the workflow and task fail.
- **Delivery**: after REPORT, a `Result` is written with `delivered = (verification == PASS)`,
  plus the Markdown report and chart SVGs (with their size and SHA-256) as artifacts. Only a
  PASS completes the task: `set_task` refuses COMPLETED unless the caller passes
  `verified=True`, and the database refuses a delivered result without PASS. A FAIL first
  tries a repair round (below); when none is left, the report is kept for inspection but not
  delivered, and the workflow fails.

## Approvals (Phase 8)

- The API only records decisions: `POST /approvals/{id}/decision` writes an immutable
  `approval_decisions` row, sets the request's status, emits `approval.decided` and audits it,
  locking the workflow before the request (the engine's lock order).
- The engine applies them in `apply_decisions` on every tick, each exactly once
  (`approval_requests.applied_at`). Expired pending requests become `EXPIRED` first.
  - PLAN approved: the workflow starts. PLAN rejected or expired: pending nodes are cancelled
    and the workflow and task become CANCELLED, with the comment in the reason.
  - TOOL_ACTION decided: the waiting step goes back to READY (waiting never counts against
    its retries). It runs again from its checkpoints; at the tool call, the gate finds the
    decision for that exact input hash: approved runs the tool once; rejected or expired
    raises a non-retryable `approval_rejected` tool error (logged as `denied`), so the agent
    carries on without the tool or the step fails with "The user declined …". A declined
    call is never asked again.
  - The task returns to RUNNING when no step is waiting any more.
- AI output can never create a decision: decisions come only from the owner's API call.

## Repair after a failed verification (Phase 8)

When Verification returns FAIL with a `retry_recommendation` (roles to redo, instructions)
and the workflow has repair rounds left (`max_repair_rounds`, 2):

1. `repair.plan_repair` picks the live worker steps with those roles and everything
   downstream of them (always including verify and report).
2. The engine adds copies of those nodes, keyed `<key>_r<round>`, wired to the copies or to
   the original nodes that are still valid. Finished nodes are never reopened (terminal
   states have no exits). Originals that had not run yet (the old report) are SKIPPED as
   superseded; finished ones stay as they are, with their outputs, for the audit trail.
3. The redone steps get the verifier's instructions appended to their objective
   ("The previous attempt did not pass verification. Address these points: …").
4. The workflow returns to RUNNING, `repair.started` is emitted, and the copies run as usual.
   Delivery uses the verification that the final report depends on.

If no live step matches the recommendation, or the rounds are used up, the FAIL stands.
This is deterministic rather than a second Manager call: the verifier already names the
roles and the fixes, and a code path is easier to test and to bound.

## Correctness under concurrency and crashes

- **Durable state only in Postgres.** Workers hold nothing that is not also in a row.
- **Leases** on planning workflows and running nodes. The reaper marks a step whose lease
  expired as `worker_lost` and returns it to `READY` (or fails it after `max_attempts`). A
  worker that finishes after losing its lease has its result discarded.
- **Lock order** is the same in every transaction: workflow, then task, then nodes, then
  approvals. Claims and the reaper read candidates without locks and then lock in this order.
  (An earlier version locked a node before its workflow and deadlocked under parallel load;
  the parallel-steps test caught it.)
- **Events in the same transaction.** Every status change goes through `state.py`, which checks
  the transition table and writes a `workflow_events` row in the same transaction, so the
  event stream cannot disagree with the tables.
- **Cancellation**: `POST /tasks/{id}/cancel` sets `cancel_requested_at`. Workers cancel
  pending and ready nodes, close pending approvals, and stop running steps through the
  watcher; once nothing is running the workflow and task become `CANCELLED`.

## Exports (Phase 9)

Delivery queues one `exports` row per format in the task's `export_formats`; the API can
queue more on demand. `ExportRunner` runs in the same worker loop as the steps (one job per
tick, concurrently with them), claiming jobs with a lease (5 min, 3 attempts):

- **PDF**: the `ReportDocument` is turned into one HTML page in code (every value escaped,
  strict black-and-white CSS, chart SVGs inline), then WeasyPrint renders it.
- **DOCX**: python-docx, black styles; charts converted to PNG with CairoSVG.
- **CSV / JSON**: the recorded computations, cited tables first; no re-computation.

PDF and DOCX run in the isolated runner (`python -I`, empty environment, 768 MB RSS watchdog,
90 s, scratch directory). WeasyPrint gets a URL fetcher that refuses everything, CairoSVG
runs with `unsafe=False`, and chart files must pass a check that refuses scripts, links,
external references and DTDs before either renderer sees them. Each file is stored next to
the result and recorded as an artifact with its size and SHA-256. On-demand exports expire
after 30 days; `sweep()` deletes their objects and rows and marks the job `EXPIRED`.

The Report Agent also gets a short **domain profile** (audience, usual sections, emphasis)
for the task's domain (IT, finance, e-commerce, marketing, manufacturing, logistics,
general). Profiles shape structure only; facts still come only from checked claims.

## Live progress

`GET /workflows/{id}/events/stream` (SSE) replays events after `Last-Event-ID` and then polls
for new ones; see [API contracts §3](../api/api-contracts.md).

## Workers

`python -m app.workers.workflow_worker` (Compose service `workflow-worker`). Each worker loops:
reap expired leases, apply cancellations, plan one workflow, run up to
`MAP_WORKFLOW_WORKER_CONCURRENCY` steps. Scale by running more workers.

## Tests (`tests/integration/test_engine.py`, `test_workflow_api.py`)

Against real Postgres and storage with the scripted mock model (no real AI is called):
full run with dependency order and delivery; independent steps overlapping in time; invalid
plan repaired once, and rejected after a second failure; plan approval holding the workflow;
conditional skip; bounded retries; verification FAIL blocking delivery; sensitive tool
suspending a step; cancellation stopping a 30-second step within seconds; recovery after a
worker dies mid-step; two workers never running the same step; workflow view, JSON event
paging, SSE replay with `Last-Event-ID`; cancel API; other users get 404 on every route.

Phase 8 (`tests/integration/test_approvals.py`, `tests/unit/test_repair.py`): plan approved
through the API then run to completion; owner-only listing and decisions; one decision per
request; plan rejected with a comment, and plan expired; tool approved then run exactly
once after resume; tool rejected, with an agent that fails and one that copes, and no second
request; a FAIL repaired in one round, with the fix instructions in the redone step's prompt
and the superseded nodes visible in the API; repairs bounded at two rounds; a task cannot
complete without verification.

## Not done yet

- Re-planning a rejected plan with the person's comment (today a rejection cancels the run;
  re-running the task is Phase 9 with the results and history screens' API).
- Behaviour with real models is untested: every agent test uses the scripted mock.
