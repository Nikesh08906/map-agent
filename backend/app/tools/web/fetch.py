"""Fetch one public web page safely: SSRF checks on every hop, pinned IP, size and time caps."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from urllib.parse import urljoin

import httpx
from pydantic import BaseModel

from app.security.url_guard import BlockedURLError, Resolver, check_url, default_resolver
from app.tools.web.extract import html_to_text, normalise_text

MAX_REDIRECTS = 5
MAX_TEXT_CHARS = 60_000
REDIRECTS = frozenset({301, 302, 303, 307, 308})
TEXT_TYPES = frozenset(
    {"text/plain", "text/markdown", "application/json", "text/xml", "application/xml", "text/csv"}
)
HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})


class FetchError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class FetchedPage(BaseModel):
    url: str
    final_url: str
    status: int
    content_type: str
    title: str | None
    text: str
    truncated: bool
    sha256: str  # of the bytes received
    fetched_at: datetime


async def fetch_page(
    url: str,
    *,
    max_bytes: int,
    timeout_s: float,
    user_agent: str,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver = default_resolver,
) -> FetchedPage:
    # trust_env=False: no proxy from the environment, so the connection really goes to the
    # address we checked (a proxy would resolve the name again on its own).
    async with httpx.AsyncClient(
        transport=transport,
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(timeout_s, connect=min(timeout_s, 5.0)),
    ) as client:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            try:
                checked = await check_url(current, resolver)
            except BlockedURLError as exc:
                raise FetchError("blocked_url", exc.reason) from None
            extensions = {"sni_hostname": checked.host} if checked.url.startswith("https") else {}
            request = client.build_request(
                "GET",
                checked.pinned_url,
                headers={
                    "Host": checked.host_header,
                    "User-Agent": user_agent,
                    "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
                    "Accept-Encoding": "gzip, deflate",
                },
                extensions=extensions,
            )
            try:
                response = await client.send(request, stream=True)
            except httpx.TimeoutException:
                raise FetchError("timeout", "The page took too long to respond.") from None
            except httpx.HTTPError:
                raise FetchError("unreachable", "The page could not be reached.") from None
            try:
                if response.status_code in REDIRECTS:
                    location = response.headers.get("location")
                    if not location:
                        raise FetchError("bad_redirect", "Redirect without a location.")
                    current = urljoin(checked.url, location)
                    continue
                if response.status_code >= 400:
                    code = response.status_code
                    raise FetchError("http_error", f"The site answered HTTP {code}.")
                content_type = (
                    response.headers.get("content-type", "").split(";")[0].strip().lower()
                )
                if content_type not in HTML_TYPES | TEXT_TYPES:
                    raise FetchError(
                        "unsupported_type",
                        f"Content type {content_type or 'unknown'!r} is not read.",
                    )
                body, truncated = await _read_capped(response, max_bytes)
            except httpx.TimeoutException:
                raise FetchError("timeout", "The page took too long to respond.") from None
            except httpx.HTTPError:
                raise FetchError("unreachable", "The page could not be read.") from None
            finally:
                await response.aclose()
            decoded = body.decode(response.charset_encoding or "utf-8", errors="replace")
            if content_type in HTML_TYPES:
                title, text = html_to_text(decoded)
            else:
                title, text = None, normalise_text(decoded)
            if len(text) > MAX_TEXT_CHARS:
                text, truncated = text[:MAX_TEXT_CHARS], True
            return FetchedPage(
                url=url,
                final_url=checked.url,
                status=response.status_code,
                content_type=content_type,
                title=title,
                text=text,
                truncated=truncated,
                sha256=hashlib.sha256(body).hexdigest(),
                fetched_at=datetime.now(UTC),
            )
    raise FetchError("too_many_redirects", "The page redirected too many times.")


async def _read_capped(response: httpx.Response, max_bytes: int) -> tuple[bytes, bool]:
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():  # decompressed; caps the inflated size too
        chunks.append(chunk)
        size += len(chunk)
        if size >= max_bytes:
            return b"".join(chunks)[:max_bytes], True
    return b"".join(chunks), False
