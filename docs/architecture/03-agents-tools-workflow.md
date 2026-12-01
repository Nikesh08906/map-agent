# MAP — Agents, Tools and the Workflow Engine

Status: **Draft for review** · Phase 1

## 1. Common agent contract

```python
class AgentRole(StrEnum):
    MANAGER, DATA, DOCUMENT, RESEARCH, ANALYSIS, CODING, VISUALIZATION, VERIFICATION, REPORT

class Agent(Protocol[In, Out]):
    role: ClassVar[AgentRole]
    version: ClassVar[str]                  # bump when prompt/logic changes; stored per execution
    input_model: ClassVar[type[In]]         # Pydantic
    output_model: ClassVar[type[Out]]       # Pydantic
    allowed_tools: ClassVar[frozenset[str]] # hard ceiling; plan can narrow, never widen
    default_timeout_s: ClassVar[int]
    async def run(self, inp: In, ctx: AgentContext) -> Out: ...

class AgentContext:              # built by the executor, never by the agent
    owner_id, task_id, workflow_id, node_id, attempt_no
    tools: ToolContext           # permission-checked tool invoker
    llm: LLMClient               # budget-aware, role-specific model routing
    log: BoundLogger             # writes execution_logs + structlog
    cancel: CancellationToken    # checked at every await boundary
```

Every output model extends `AgentOutputBase`:

```python
class Evidence(BaseModel):
    kind: Literal["file", "url", "computation", "agent_output"]
    ref: str                      # file_id#page=3, url, computation_id, node_id
    excerpt: str | None
class Claim(BaseModel):
    text: str; evidence: list[Evidence]; confidence: Literal["verified","supported","uncertain"]
class AgentOutputBase(BaseModel):
    summary: str
    claims: list[Claim] = []
    artifacts: list[ArtifactRef] = []      # produced files (stored before return)
    warnings: list[str] = []
    limitations: list[str] = []
```

Errors are typed: `AgentInputError` (not retryable), `ToolError(retryable: bool)`,
`ProviderError(kind=rate_limit|timeout|server|auth|invalid_output|content_filter)`,
`ApprovalRequired(action)` (suspends the node), `BudgetExceeded`, `Cancelled`.
The executor maps each to a node transition; nothing is swallowed.

## 2. The nine agents

Each agent's distinct value is its deterministic machinery; LLM calls are narrow and typed.

| Agent | Input (key fields) | Output (key fields) | Deterministic core | LLM used for | Tools |
|-------|-------------------|---------------------|--------------------|--------------|-------|
| **Manager** | goal, instructions, file manifest (type, size, columns/pages), domain profiles, agent catalogue, limits | `Plan`: domain, complexity, nodes[], edges[], conditions, rationale; or `Refusal` | plan validation, gate injection, mandatory tail, repair diffing | goal understanding, decomposition, agent selection, repair proposals | `knowledge.search` (read) |
| **Data** | file_ids or dataset refs, requested operations | `DatasetProfile` (schema, dtypes, nulls, duplicates, stats), cleaned dataset artifact (Parquet + CSV), `ComputationResult[]` with ids | pandas/pyarrow: load, profile, clean, aggregate, group, rank, anomaly (IQR/z-score) — all operations from a typed menu | choosing operations from the menu given the goal and schema (never computing numbers) | `file.read_tabular`, `data.*` |
| **Document** | file_ids, extraction goal | `DocumentExtraction`: sections with page/paragraph refs, summary, extracted fields (schema-guided), tables | pypdf / python-docx / text decoding; chunking with source spans | summarising chunks, schema-guided extraction, generating documentation | `file.read_document`, `file.read_image_meta` |
| **Research** | questions, constraints, allowed domains | `ResearchFindings`: findings with source URL, retrieval time, quote; verified vs uncertain split | search → fetch → readability extraction → de-dup → citation binding | query formulation, relevance ranking, summarising with mandatory citations | `web.search`, `web.fetch` (**approval-gated**) |
| **Analysis** | upstream outputs (findings, computations, extractions), question | `AnalysisResult`: insights, comparisons, recommendations, each a `Claim` with evidence; reasoning summary | evidence index; rejects claims without evidence refs | interpretation, comparison, recommendation | `knowledge.search`, `data.query` (read-only on produced datasets) |
| **Coding** | spec, source files (copies), mode (generate/modify/debug/review/test/doc) | `CodeResult`: files/patch artifacts, review findings, test files, run results | language detection, unified-diff generation, linters (ruff, eslint where available) inside sandbox | code generation/modification/review | `code.lint`, `code.run_tests` and `code.execute` (**approval-gated**, sandbox only) |
| **Visualization** | dataset refs + computations, intent | `VisualizationResult`: Vega-Lite specs, rendered SVG/PNG artifacts, alt text | spec builder from typed chart menu (bar, line, scatter, table-heatmap); monochrome theme; data bound from datasets, not LLM | choosing chart type/encodings from menu, titles/alt text | `viz.render` |
| **Verification** | original goal + required deliverables, all upstream outputs, plan | `VerificationReport`: status PASS/FAIL, checks[] (name, passed, evidence, detail), issues[] (severity, node_id), retry_recommendation (nodes to redo + reason), limitations | schema checks, deliverable presence, recomputation of cited computations, claim→evidence existence, code tests result, consistency of numbers across outputs, policy checks | goal-satisfaction judgement and unsupported-claim detection (separate prompt; different model if configured) | `data.recompute`, `code.run_tests` (read-only re-run), `knowledge.search` |
| **Report** | verified outputs, verification report, format list, domain template | `ReportResult`: `ReportDocument` (structured sections), artifacts: PDF, DOCX, MD, CSV/JSON of datasets | template rendering (Jinja2 → HTML → WeasyPrint; python-docx), references section from evidence, metadata (task, models, timestamps, verification status), disclaimer | writing narrative sections from verified claims only | `report.render_*` |

Verification never runs on its own output; Report runs only when the latest Verification node
for the workflow is PASS (enforced by the engine, not by the agent).

## 3. Tool framework

```python
class Risk(StrEnum): READ_ONLY, COMPUTE, EXTERNAL_READ, CODE_EXECUTION, EXTERNAL_WRITE
class Tool(Protocol[In, Out]):
    name: ClassVar[str]; input_model; output_model
    risk: ClassVar[Risk]
    requires_approval: ClassVar[bool]   # policy may tighten, never loosen
    timeout_s: ClassVar[int]
    async def __call__(self, inp: In, ctx: ToolRuntime) -> Out
```

`ToolContext.call(name, input)`: checks node allow-list → policy (approval grant exists and
matches the **hash of the exact input**) → validates input → runs with timeout → validates
output → logs (inputs redacted) → returns. Missing grant raises `ApprovalRequired`.

Initial tools: `file.read_tabular`, `file.read_document`, `file.read_image_meta`,
`data.profile|clean|aggregate|rank|anomalies|query|recompute`, `web.search`, `web.fetch`,
`code.lint`, `code.run_tests`, `code.execute`, `viz.render`, `report.render_pdf|docx|md`,
`knowledge.search`.

## 4. Plan schema and validation

```python
class PlanNode(BaseModel):
    key: str                        # unique within plan, e.g. "profile_sales"
    agent: AgentRole                # not MANAGER
    objective: str
    inputs: list[InputBinding]      # {from_node: key, field: jsonpath} or {file_id}
    tools: list[str] | None         # narrows agent.allowed_tools
    condition: Condition | None     # JSON-Logic subset over upstream outputs
    retry: RetryPolicy | None       # bounded by global max
    timeout_s: int | None
class Plan(BaseModel):
    domain: Domain; complexity: Literal["simple","moderate","complex"]
    nodes: list[PlanNode]; rationale: str; deliverables: list[Deliverable]
```

Validator (pure function, fully unit-tested): unique keys; known agents; tools ⊆ allowed;
acyclic (Kahn); every binding points to an upstream ancestor; files belong to the task;
node count ≤ 20, depth ≤ 10; deliverables reachable. Then code adds `verify` (depends on all
leaves) and `report` (depends on `verify`). Policy inserts approval requirements for any node
whose tools include an approval-gated tool.

## 5. State machines (single source: `app/core/states.py`)

**Task**
```
CREATED → QUEUED → RUNNING → COMPLETED
                 ↘ WAITING_FOR_APPROVAL ⇄ RUNNING
any non-terminal → FAILED | CANCELLED
QUEUED → WAITING_FOR_APPROVAL (plan approval)
```
**Workflow** (internal detail of a task's current execution):
`PLANNING → PLANNED → RUNNING ⇄ WAITING → VERIFYING → REPORTING → COMPLETED`; any → `FAILED|CANCELLED`.
Task state is derived from its current workflow by a single function, so they can't diverge.

**Node / agent execution** (spec's agent execution states)
```
PENDING → READY → RUNNING → COMPLETED
                   ↘ WAITING (approval) → READY (approved) | CANCELLED (rejected → policy decides FAILED/SKIPPED)
         RUNNING → READY (retryable failure, attempts left) | FAILED
PENDING → SKIPPED (condition false or upstream skipped and node not required)
any non-terminal → CANCELLED
```
Terminal states: COMPLETED, FAILED, SKIPPED, CANCELLED. Transitions not in the table raise
`InvalidTransition` and are never persisted. Each attempt is its own `agent_executions` row.

## 6. Retries, repair, re-plan, budgets

| Level | Trigger | Default limit | Behaviour |
|-------|---------|---------------|-----------|
| Provider call | 429/5xx/timeout | 3 tries, exp. backoff + jitter, honour Retry-After; then fallback model | inside LLMClient |
| Structured output | invalid JSON/schema | 1 repair re-prompt | then `ProviderError(invalid_output)` |
| Node attempt | retryable error or lease expiry | 2 retries (3 attempts) | new attempt row, backoff 5s·2ⁿ |
| Verification repair | FAIL with `retry_recommendation` | 2 rounds | the engine adds copies of the flagged steps and everything downstream (`load_r1`, `verify_r1`, …) with the verifier's instructions; superseded nodes and outputs kept (deterministic, no Manager call; see 07-orchestration.md) |
| Re-plan | repair impossible / Manager decides | 1 | new workflow version for the task |
| Budgets | per workflow | 30 min wall clock, 400k tokens, cost cap from config | `BudgetExceeded` → workflow FAILED with explanation |

A task can never be COMPLETED while its latest verification is FAIL — enforced by a
transition guard (`set_task(..., verified=True)` is required to complete) and a DB check (`results.verification_status = 'PASS'` required for
`delivered=true`).

## 7. Approval model

- `ApprovalRequest`: kind (`PLAN`, `TOOL_ACTION`), node, tool, **action summary**, exact parameters (redacted view), `params_hash`, risk level + human-readable risk text, expiry (24 h for tools, 7 days for plans; an expired tool request is treated as rejected, an expired plan cancels the run).
- Decision: approve/reject + optional comment, by the task owner only, recorded with time and request metadata; immutable.
- A grant authorises exactly one `(node_id, tool, params_hash)`; changed parameters need a new approval. AI output can never create a decision.
