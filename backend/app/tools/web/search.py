"""Web search through a configured provider API (Brave Search or Tavily).

Only the fixed provider endpoints are called, with the key in a header. Results are untrusted
text: titles and snippets go to the model as data and are never followed automatically.
"""

from __future__ import annotations

from typing import Any

import httpx
from pydantic import BaseModel

BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
TAVILY_URL = "https://api.tavily.com/search"


class SearchError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class SearchHit(BaseModel):
    title: str
    url: str
    snippet: str
    published: str | None = None


async def search(
    provider: str,
    api_key: str,
    query: str,
    *,
    count: int,
    timeout_s: float,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[SearchHit]:
    async with httpx.AsyncClient(
        transport=transport, timeout=timeout_s, follow_redirects=False
    ) as client:
        try:
            if provider == "brave":
                response = await client.get(
                    BRAVE_URL,
                    params={"q": query, "count": count, "safesearch": "moderate"},
                    headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
                )
            elif provider == "tavily":
                response = await client.post(
                    TAVILY_URL,
                    json={"query": query, "max_results": count, "search_depth": "basic"},
                    headers={"Authorization": f"Bearer {api_key}"},
                )
            else:
                raise SearchError("not_configured", f"Unknown search provider {provider!r}.")
        except httpx.TimeoutException:
            raise SearchError("timeout", "The search provider timed out.", retryable=True) from None
        except httpx.HTTPError:
            raise SearchError("unreachable", "The search provider could not be reached.") from None
        if response.status_code == 429:
            raise SearchError(
                "rate_limited", "The search provider is rate limiting.", retryable=True
            )
        if response.status_code in (401, 403):
            raise SearchError("auth", "The search API key was rejected.")
        if response.status_code >= 400:
            raise SearchError(
                "provider_error",
                f"The search provider answered HTTP {response.status_code}.",
                retryable=response.status_code >= 500,
            )
        try:
            data = response.json()
        except ValueError:
            raise SearchError("provider_error", "The search provider sent invalid JSON.") from None
    hits = _brave(data) if provider == "brave" else _tavily(data)
    return hits[:count]


def _text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _ok_url(url: str) -> bool:
    return url.startswith(("https://", "http://")) and len(url) <= 2048


def _brave(data: Any) -> list[SearchHit]:
    results = (data.get("web") or {}).get("results") or [] if isinstance(data, dict) else []
    return [
        SearchHit(
            title=_text(r.get("title"), 300),
            url=r["url"],
            snippet=_text(r.get("description"), 1000),
            published=_text(r.get("age"), 50) or None,
        )
        for r in results
        if isinstance(r, dict) and isinstance(r.get("url"), str) and _ok_url(r["url"])
    ]


def _tavily(data: Any) -> list[SearchHit]:
    results = data.get("results") or [] if isinstance(data, dict) else []
    return [
        SearchHit(
            title=_text(r.get("title"), 300),
            url=r["url"],
            snippet=_text(r.get("content"), 1000),
            published=_text(r.get("published_date"), 50) or None,
        )
        for r in results
        if isinstance(r, dict) and isinstance(r.get("url"), str) and _ok_url(r["url"])
    ]
