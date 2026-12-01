# AI providers (Phase 5)

Agents never call a provider directly. They get an `LLMClient` (`app/providers/client.py`),
which picks models, retries, falls back, enforces the workflow budget and records usage.

## Providers

| Provider | Class | Endpoint | Auth |
|----------|-------|----------|------|
| Gemini | `GeminiProvider` | `POST /v1beta/models/{model}:generateContent` | `x-goog-api-key` header |
| Groq, OpenRouter, Mistral | `OpenAICompatibleProvider` | `POST /chat/completions` | Bearer token |
| Mock | `MockProvider` | none (in process, scripted) | none; tests and demos only |

Plain `httpx`, no vendor SDKs (decision D-6). A provider is created only when its key is set.

## Routing

`MAP_LLM_ROUTES` maps an agent role (`manager`, `data`, `report`, ...) to an ordered list of
`PROVIDER:model`; `default` covers roles without an entry. Model names are configuration only,
since providers rename and retire models. Routes are parsed at startup, so a typo fails fast.

## Errors and retries

Every failure becomes a `ProviderError` with one `kind`:

| Kind | Typical cause | What the client does |
|------|---------------|----------------------|
| `rate_limit` | 429 | Retry on the same model (backoff, or `Retry-After` if ≤ 30 s); then next model |
| `timeout` | client timeout, 408, 504 | Retry, then next model |
| `server` | 5xx, malformed or empty response | Retry, then next model |
| `auth` | 401, 403 | Next model straight away |
| `unavailable` | 404 (unknown model), connection failure, provider not configured | Next model straight away |
| `bad_request` | other 4xx | Stop: another model won't fix the request |
| `content_filter` | blocked prompt or output | Stop |
| `invalid_output` | JSON didn't match the schema after one repair | Raised by `structured()` |

Backoff is `base · 2^attempt` capped at `MAP_LLM_BACKOFF_MAX_SECONDS`, with equal jitter
(between half and all of that). Up to `MAP_LLM_MAX_ATTEMPTS` tries per model.

## Structured output

`structured(role, messages, Model)` puts the Pydantic JSON Schema in a system message, asks
for JSON mode, and validates the reply (tolerating code fences and surrounding prose). If it
doesn't validate, the client sends the validation errors back once and asks for a corrected
object; a second failure raises `invalid_output`. Models marked `supports_json_schema` in
`MAP_LLM_MODELS` also get the schema natively (OpenAI-compatible `json_schema` format). For
Gemini only JSON mode is used, because its native schema dialect rejects many Pydantic
schemas; validation stays on our side either way.

## Usage, cost and budgets

- Every call, success or failure, produces a `UsageRecord`. `DbUsageSink`
  (`app/orchestration/usage.py`) writes it to `model_usage` in its own transaction and adds the
  tokens and cost to `workflows.usage_tokens` / `usage_cost_usd` in one atomic UPDATE.
- Cost is computed only from prices configured in `MAP_LLM_MODELS`. No prices are built in,
  because they change; without them cost is recorded as unknown and `Budget.cost_incomplete`
  is set, so a cost budget can't be enforced for those calls.
- `Budget` (tokens, cost, wall clock) is checked before every call and every retry, using a
  rough estimate (characters ÷ 4 plus the output limit). Exceeding it raises
  `BudgetExceededError`, which is never retried. Phase 7 creates one budget per workflow from
  the task settings and the `MAP_BUDGET_*` defaults.

## Testing

- CI: provider adapters against `httpx.MockTransport` for every status and error class
  (`tests/unit/test_providers.py`); client behaviour with `MockProvider`
  (`tests/unit/test_llm_client.py`); usage persistence on Postgres
  (`tests/integration/test_model_usage.py`). None of these say a real provider works.
- Live: `cd backend && uv run pytest -m live tests/live` with keys in the environment. Each
  provider is skipped without its key. **Not run yet: no keys have been provided.**
