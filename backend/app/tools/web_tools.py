"""web.search and web.fetch. Both send data to third parties, so both need approval.

Each call takes a batch (several queries or URLs) so the user approves one card per step,
not one per page. What was approved is exactly what runs: the approval is bound to the
hash of the input.
"""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.states import ToolRisk
from app.security.url_guard import default_resolver
from app.tools.base import Tool, ToolError, ToolRuntime
from app.tools.web.fetch import FetchedPage, FetchError, fetch_page
from app.tools.web.search import SearchError, SearchHit, search

MAX_QUERIES = 5
MAX_URLS = 8


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WebSearchInput(_In):
    queries: list[str] = Field(min_length=1, max_length=MAX_QUERIES)
    results_per_query: int = Field(default=5, ge=1, le=10)

    @field_validator("queries")
    @classmethod
    def _clean(cls, value: list[str]) -> list[str]:
        out = [" ".join(q.split()) for q in value]
        if any(not 2 <= len(q) <= 400 for q in out):
            raise ValueError("each query must be 2 to 400 characters")
        return out


class QueryResults(BaseModel):
    query: str
    hits: list[SearchHit]
    error: str | None = None


class WebSearchOutput(BaseModel):
    provider: str
    results: list[QueryResults]


class WebSearchTool(Tool[WebSearchInput, WebSearchOutput]):
    name: ClassVar[str] = "web.search"
    description: ClassVar[str] = (
        "Search the web through the configured search API. The queries are sent to that "
        "provider, so each batch needs your approval."
    )
    risk: ClassVar[ToolRisk] = ToolRisk.EXTERNAL_READ
    requires_approval: ClassVar[bool] = True
    timeout_s: ClassVar[int] = 90
    input_model = WebSearchInput
    output_model = WebSearchOutput

    async def run(self, inp: WebSearchInput, rt: ToolRuntime) -> WebSearchOutput:
        provider, key = rt.settings.search_provider, rt.settings.search_api_key
        if not provider or not key:
            raise ToolError("search_unavailable", "No web search API is configured.")
        results: list[QueryResults] = []
        for query in inp.queries:
            try:
                hits = await search(
                    provider,
                    key.get_secret_value(),
                    query,
                    count=inp.results_per_query,
                    timeout_s=rt.settings.web_fetch_timeout_seconds,
                    transport=rt.search_transport,
                )
            except SearchError as exc:
                if exc.code == "auth":
                    raise ToolError("search_auth", exc.message) from None
                results.append(QueryResults(query=query, hits=[], error=exc.message))
                continue
            results.append(QueryResults(query=query, hits=hits))
        return WebSearchOutput(provider=provider, results=results)


class WebFetchInput(_In):
    urls: list[str] = Field(min_length=1, max_length=MAX_URLS)

    @field_validator("urls")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        out = list(dict.fromkeys(u.strip() for u in value))
        if any(not u.startswith(("http://", "https://")) or len(u) > 2048 for u in out):
            raise ValueError("URLs must be http(s) and at most 2048 characters")
        return out


class PageResult(BaseModel):
    url: str
    page: FetchedPage | None = None
    error_code: str | None = None
    error: str | None = None


class WebFetchOutput(BaseModel):
    pages: list[PageResult]


class WebFetchTool(Tool[WebFetchInput, WebFetchOutput]):
    name: ClassVar[str] = "web.fetch"
    description: ClassVar[str] = (
        "Download public web pages and extract their text. Private and internal addresses "
        "are refused. Each batch of URLs needs your approval."
    )
    risk: ClassVar[ToolRisk] = ToolRisk.EXTERNAL_READ
    requires_approval: ClassVar[bool] = True
    timeout_s: ClassVar[int] = 180
    input_model = WebFetchInput
    output_model = WebFetchOutput

    async def run(self, inp: WebFetchInput, rt: ToolRuntime) -> WebFetchOutput:
        pages: list[PageResult] = []
        for url in inp.urls:
            try:
                page = await fetch_page(
                    url,
                    max_bytes=rt.settings.web_fetch_max_bytes,
                    timeout_s=rt.settings.web_fetch_timeout_seconds,
                    user_agent=rt.settings.web_user_agent,
                    transport=rt.web_transport,
                    resolver=rt.web_resolver or default_resolver,
                )
            except FetchError as exc:
                pages.append(PageResult(url=url, error_code=exc.code, error=exc.message))
                continue
            pages.append(PageResult(url=url, page=page))
        return WebFetchOutput(pages=pages)

    def summarize(self, inp: WebFetchInput) -> dict[str, Any]:
        return {"urls": inp.urls}
