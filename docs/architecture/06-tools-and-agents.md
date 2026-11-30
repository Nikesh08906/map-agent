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

## 6c: web research, charts, analysis

### Web tools (`tools/web/`, `tools/web_tools.py`, `security/url_guard.py`)

Both web tools have risk `EXTERNAL_READ` and **require approval**: search queries are sent to
a third party and fetched URLs reveal what the task is about. Each call takes a batch (up to
5 queries or 8 URLs), so the user approves one card per step; the approval is bound to the
exact batch by its hash.

- `web.search` calls Brave Search or Tavily (`MAP_SEARCH_PROVIDER`, `MAP_SEARCH_API_KEY`).
  Only the fixed provider endpoint is called, the key goes in a header, results with non-http
  URLs are dropped. With no key, the tool reports `search_unavailable` and the catalogue shows
  the Research Agent as unavailable.
- `web.fetch` goes through the SSRF guard on **every hop**: http(s) only, no credentials in
  the URL, ports 80/443 only, no `localhost`/`.local`/`.internal` names, and every address the
  name resolves to must be public (loopback, private, link-local incl. cloud metadata, CGNAT,
  multicast, reserved, IPv6 ULA and IPv4-mapped forms are refused). The request then goes to
  the **checked IP**, with the real host name in the `Host` header and as TLS SNI (so the
  certificate is still checked against the name), which defeats DNS rebinding. Redirects are
  followed by hand (max 5), each one checked again. Proxies from the environment are ignored
  for the same reason. Bodies are capped after decompression (2 MB default), only text, HTML,
  JSON, XML and CSV are read, and HTML is reduced to text with the standard-library parser
  (scripts, styles, templates and SVG dropped; nothing is executed or fetched).

### Research Agent (`agents/research/`)

Plan queries, `web.search` (approval), choose sources from the numbered results,
`web.fetch` (approval), extract findings per page with exact quotes, then synthesise. Every
step is checkpointed, so the re-runs after each approval continue where they stopped: no
repeated model calls and, importantly, no repeated web calls. Code checks each quote against
the fetched text; unverified findings never reach the synthesis. Synthesised statements must
cite verified findings or they are dropped, and they come out as `supported` (the quotes are
checked; whether they imply the statement is the Verification Agent's call). Sources record
the final URL, fetch time and a SHA-256 of the bytes received.

### Charts (`tools/viz/`, `tools/viz_tools.py`)

`viz.render` draws a bar (vertical or horizontal), line or scatter chart from a **recorded
computation's** rows; the model never supplies numbers. Columns are checked against the real
table, rows without numeric values are skipped and counted, and point counts are capped. The
renderer is pure Python: a small SVG with every label XML-escaped, monochrome (series differ
by shade, dash pattern and marker shape), plus the same chart as a Vega-Lite spec for
interactive display. No browser engine or native renderer is involved. Charts are stored in
the task workspace (`work/charts/<id>.svg` and `.json`); Phase 7 publishes the ones in the
final result as artifacts.

### Visualization Agent (`agents/visualization/`)

Reads the computations it is given (`data.get_computation`), shows the model their columns
and a sample of rows, and lets it propose up to N charts by table number. Invalid proposals
(unknown table or column, unsupported type) are skipped with a warning.

### Analysis Agent (`agents/analysis/`)

Takes the objective and numbered evidence items (claims from earlier steps with their
confidence) and returns insights and recommendations. Code enforces: every statement cites
known evidence or is dropped; every number in a statement must appear in the cited evidence,
otherwise it is marked `uncertain` with a warning; anything resting on uncertain evidence is
uncertain. An inference is at most `supported`.

### Tests

- `tests/unit/test_web.py`: blocked address classes and URLs, IP pinning and `Host`/SNI,
  redirect re-checks (including a redirect to cloud metadata), redirect loops, the
  decompressed size cap against a gzip bomb, fetch errors, Brave and Tavily parsing.
- `tests/unit/test_viz.py`: spec rules, column checks, escaping (well-formed SVG with a
  `<script>` label rendered as text), scales, Vega-Lite export.
- `tests/integration/test_research.py`: both approval stops, checkpoint reuse (one search,
  one fetch, one planning call across three runs), an internal URL never contacted, an
  invented quote caught, an uncited statement dropped.
- `tests/integration/test_viz_analysis.py`: a chart drawn from a real aggregation with the
  pandas numbers, invalid proposals skipped; analysis citation and number checks.

None of this was run against a real search API or real websites in this phase: there is no
search key yet, and this environment's outbound traffic goes through a proxy, which the
fetcher deliberately does not use.

## 6d: verification and report

### Verification Agent (`agents/verification/`)

Input: the goal, optional acceptance criteria (the goal itself is used if none), and the
claims to check, each tagged with the step that produced it. Two layers:

1. **Deterministic checks, per claim** (checkpointed):
   - `has_evidence` (blocker): a claim without evidence fails.
   - `recompute` (blocker): every cited computation is re-run in the isolated data runner
     and must give the recorded digest; the stored result must also still match its recorded
     digest, so editing a stored result is caught.
   - `numbers_match` (blocker): every number in a computation-backed claim must appear in
     that computation's confirmed result, its typed spec, or its table's row/column counts.
     Numbers compare canonically (`1,590` = `1590.0`) and a claim may round a value to its
     own precision (`33.3` from `33.333`). The free-text description is not used.
   - `has_quote` (warning): file and URL evidence should carry the quoted passage.
   - `confidence` (warning): claims their producer marked uncertain.
2. **Model judgement, per criterion**: `met`, `partial` or `not_met`, citing claims. A `met`
   or `partial` verdict that cites nothing is downgraded to `not_met`; a missing verdict is
   `not_met`.

**PASS** needs no blocker and every criterion met. Otherwise **FAIL**, with a
`retry_recommendation`: the roles to re-run (from the judge's suggestion and from the steps
whose claims failed blockers) and concrete instructions. Phase 7 uses it for the bounded
retry loop. Web quotes are not re-fetched here (that would need another approval); they were
checked against the page at fetch time.

### Report Agent (`agents/report/`)

The model drafts title, executive summary, sections (with chart placement), recommendations
and limitations, citing claims by number. Code keeps a paragraph only if it cites known
claims and every number in it appears in those claims; others are dropped with a warning.
Unverified results get a "Not verified" banner and a first limitation. The output is a
structured `ReportDocument` (plain text, for PDF and DOCX in Phase 9) and Markdown with
footnote citations and a sources list built from the claims' evidence. All model text is
escaped when rendered to Markdown, so it can't produce HTML, links, images, headings or
tables; charts are referenced as `chart:<id>` for the renderer to resolve.

### Tests

`tests/integration/test_verification_report.py`:
- Real Data Agent output passes every deterministic check.
- A claim with a changed number, a claim without evidence, and a computation whose stored
  result was edited each produce exactly the expected blocker. An uncited `met` verdict is
  downgraded, and the retry recommendation names the right roles.
- The report drops uncited and invented-number paragraphs, escapes injected Markdown and
  HTML, and builds the footnotes.

`numbers_in` and `number_supported` are also unit-tested in `test_viz_analysis.py`.
