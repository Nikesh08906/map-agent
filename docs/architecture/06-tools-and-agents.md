# Tools and agents (Phase 6)

Phase 6 is delivered in three parts: **6a** tool framework, file, data and knowledge tools,
Data and Document agents, agent catalogue; **6b** sandbox-runner, code tools and the Coding
agent; **6c** web, visualization and the remaining agents.

## Tool framework (`app/tools/`)

- `Tool[In, Out]` (`base.py`): typed input and output models, a `risk` (`ToolRisk`),
  `requires_approval`, `timeout_s`, and `run(inp, runtime)`.
- `ToolRuntime`: per-node services built by the executor: owner, task, the task's file ids,
  database, object store, settings, scratch directory.
- `ToolContext` (`context.py`) is the only way an agent calls a tool. For every call it:
  1. rejects tools outside the node's allow-list (`tool_not_allowed`);
  2. validates the input (`invalid_input`);
  3. for approval-gated tools, requires a grant for the SHA-256 of the exact canonical input,
     so changing any parameter needs a new approval (`ApprovalRequiredError` suspends the node);
  4. runs with a timeout (`timeout`, retryable);
  5. checks the output type, wraps unexpected exceptions as `tool_failed` without their
     message (it may echo user data), and emits a `ToolCallEvent` with a truncated summary.
- `Workspace` (`workspace.py`): task-scoped storage under
  `users/<owner>/tasks/<task>/work/` for datasets (Parquet + JSON metadata) and recorded
  computations. Input files must be attached to the task, owned by the user and `READY`.

## Tools in 6a

| Tool | Risk | What it does |
|------|------|--------------|
| `file.read_tabular` | read-only | CSV (delimiter sniffed; thousands and decimal-comma aware), XLSX sheet, or JSON records → dataset |
| `file.read_document` | read-only | Extracted text chunks in order with page/paragraph/line spans, paged by size |
| `file.read_image_meta` | read-only | Image format and dimensions (no content analysis) |
| `knowledge.search` | read-only | Postgres full-text search over the task's documents only |
| `data.profile` | compute | Types, missing values, duplicates, statistics, top values, sample rows |
| `data.clean` | compute | Trim, type conversion, fill/drop missing, de-duplicate → new dataset (original kept) |
| `data.aggregate` | compute | Group-by with sum/mean/median/min/max/count/nunique/std, filters, sort |
| `data.rank` | compute | Top/bottom N rows or groups |
| `data.anomalies` | compute | IQR or z-score outliers |
| `data.query` | read-only | Filtered, sorted row selection |
| `data.recompute` | compute | Re-runs a recorded computation and compares result hashes |

All dataframe work runs in the **isolated data runner** (`app/tools/data/runner.py`), a fresh
`python -I` process with memory, CPU, file-size and descriptor limits and no environment, the
same mechanism as the Phase 4 parsers (`app/tools/isolation.py`). Every aggregate, ranking,
anomaly check and query is recorded as a `Computation` (spec, result, result hash) that claims
cite as evidence and `data.recompute` can re-run.

## Agents in 6a (`app/agents/`)

Common contract (`contracts.py`): every output has `summary`, `claims` (each with evidence
and a confidence), `artifacts`, `warnings`, `limitations`. `AgentContext` carries the tool
context, LLM client, log sink and cancellation token; agents never import the database.

**Data Agent** (`data/agent.py`). Loads each table (up to 5 sheets per workbook), profiles it,
and asks the model to choose operations from the typed menu (`app/tools/data/specs.py`),
referring to datasets by alias. The model never produces numbers: it sees the schema and a
few sample rows and returns specs. Operations with unknown or non-numeric columns become
warnings rather than failures. Claims are written by code from the computation results, each
citing its computation id, so every figure is traceable and re-computable.

**Document Agent** (`document/agent.py`). Reads up to ~190k characters per document in
windows of ~24k; per window the model returns key points and requested fields, each with a
verbatim quote and chunk number. Code checks every quote against that chunk (whitespace- and
case-insensitive). A missing quote makes the claim `uncertain` and adds a warning; verified
ones are `supported` and cite `file_id#chunk=N;page=P`. Images get metadata only, with the
limitation stated.

Both prompts tell the model that file contents are data, not instructions. The main defence
against prompt injection is structural: outputs are typed, numbers are computed, quotes are
checked, and these agents' tools are read-only or compute-only.

## Agent catalogue

`GET /api/v1/agents` (authenticated) lists all nine roles with description, version, tools,
whether each is implemented, and whether it can run now (implemented and at least one
provider configured on its model route). Agents not built yet are listed as such, with the
phase that delivers them.

## Testing

- `tests/unit/test_data_ops.py`: exact numbers on a fixture with known answers, CSV formats,
  row caps, and the isolated runner including its memory limit.
- `tests/unit/test_tool_context.py`: allow-list, validation, approval by exact-input hash,
  timeout, error wrapping, event redaction.
- `tests/integration/test_tools.py`: every tool against Postgres and storage, task/user
  scoping, recompute detecting changed data.
- `tests/integration/test_agents.py`: both agents with a scripted MockProvider, and the
  catalogue endpoint. These check the deterministic parts only; how well a real model picks
  operations or summarises is not tested until live runs with keys.

## 6b: sandbox-runner, code tools, Coding agent

### sandbox-runner (`sandbox-runner/`)

A separate service and the only component with the Docker socket. The worker calls
`POST /v1/runs` with a bearer token (constant-time compared). A job is a mode (`lint`,
`test`, `execute`), a set of files (≤ 200 files, ≤ 256 KB each, ≤ 1 MB total, plain relative
paths), and for `execute` an entrypoint and arguments; `test` arguments can only select tests,
never pass pytest options. There is no free-form command line.

Each job gets a new container from `map-sandbox-python:0.1.0` (Python 3.12, ruff, pytest):

| Control | Setting |
|---------|---------|
| Network | `--network none` (loopback only) |
| Filesystem | read-only root; tmpfs `/work` (64 MB) and `/tmp` (16 MB, noexec); nothing mounted from the host; files arrive as a tar on stdin |
| User | uid/gid 65534 (nobody); `--cap-drop ALL`; `no-new-privileges` |
| Resources | 512 MB memory, no swap; 1 CPU; 128 processes; 256 open files; 32 MB max file size |
| Time | job timeout (≤ 120 s), then `docker kill`; container removed (`--rm`) |
| Output | stdout/stderr capped at 64 KB each, drained so the job can't block |
| Environment | the image's own variables only; no secrets |
| Optional | `SANDBOX_RUNTIME=runsc` runs jobs under gVisor |

Escape tests (`sandbox-runner/tests/test_isolation.py`) run real containers and check: runs
as nobody, network blocked and no interfaces besides loopback, root filesystem not writable,
no secrets in the environment, memory limit kills, timeout kills, fork limit holds, output
capped, lint and test modes work. CI builds the image and runs them (they fail, not skip, when
`SANDBOX_REQUIRE_DOCKER=1`).

### Code tools

| Tool | Risk | Approval |
|------|------|----------|
| `file.read_source` | read-only | no |
| `code.lint` | compute (ruff parses, never runs code) | no |
| `code.run_tests` | code execution | **yes**, for the exact files and targets |
| `code.execute` | code execution | **yes**, for the exact files, entrypoint and arguments |

Approval summaries list file paths, sizes and SHA-256 prefixes, so the user approves exactly
what will run. Without `MAP_SANDBOX_URL`/`MAP_SANDBOX_TOKEN`, the tools report
`sandbox_unavailable` and nothing runs anywhere.

### Coding Agent (`agents/coding/`)

Modes: generate, modify, review, test, document, debug (Python is linted and tested; other
languages get generation and review only, stated as a limitation). The model returns complete
files, tests and findings. Code then rejects unsafe paths, checks Python syntax with
`ast.parse` (parsing only), builds a unified diff against the originals, lints in the sandbox,
and runs tests through `code.run_tests`. The first time, that raises `ApprovalRequiredError`
and the node waits. The proposal is **checkpointed** per node, so the run after approval reuses
the same files, which therefore match the approved hash; changed files would need a new
approval. Test results are parsed from pytest's summary line and reported as verified claims.

Tests: `tests/integration/test_coding.py` (approval gating, checkpoint reuse, diffs, unsafe
paths, syntax errors, no-sandbox behaviour) against a stand-in for the runner API, and
`tests/integration/test_sandbox_live.py`, which runs the backend client against a real runner
when `MAP_TEST_SANDBOX_URL` is set (run locally for this phase; not in CI).
