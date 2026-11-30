# Tools and agents (Phase 6)

Phase 6 is delivered in three parts: **6a** (this document's current scope) tool framework,
file, data and knowledge tools, Data and Document agents, agent catalogue; **6b** sandbox-runner
and the Coding agent; **6c** web, visualization and the remaining agents.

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
