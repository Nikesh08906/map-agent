# Orchestration (Phase 7)

How a task becomes a plan, how the plan runs, and how the engine stays correct when workers
crash or run side by side. Code: `backend/app/orchestration/`, `app/agents/manager/`,
`app/repositories/workflows.py`, `app/workers/workflow_worker.py`.

## Lifecycle

```
POST /tasks ──► workflow PLANNING ──(Manager + validator)──► PLANNED
                                                    │ require_plan_approval
                                                    ├──► PLAN approval, task WAITING_FOR_APPROVAL (decided in Phase 8)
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
    node goes to `WAITING` and the task to `WAITING_FOR_APPROVAL` (decisions: Phase 8);
  - failure: the node fails, pending nodes are cancelled, the workflow and task fail.
- **Delivery**: after REPORT, a `Result` is written with `delivered = (verification == PASS)`,
  plus the Markdown report and chart SVGs as artifacts. A FAIL keeps the report for
  inspection but does not deliver it, and the workflow fails (the repair loop is Phase 8).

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

## Not done yet

- Approval decisions, resume after approval, and starting a plan-approved workflow from the
  API (Phase 8). The engine side (`start_workflow`, approval lookup by input hash) exists.
- Repair loop after verification FAIL using its `retry_recommendation` (Phase 8).
- Behaviour with real models is untested: every agent test uses the scripted mock.
