"""SSRF guard, page fetching and search parsing, against stand-in DNS and HTTP (no network)."""

from __future__ import annotations

import gzip
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.security.url_guard import BlockedURLError, Resolver, check_url, is_public
from app.tools.web.extract import html_to_text
from app.tools.web.fetch import FetchedPage, FetchError, fetch_page
from app.tools.web.search import SearchError, search

PUBLIC = "93.184.215.14"


def resolver(table: dict[str, list[str]]) -> Resolver:
    async def resolve(host: str, port: int) -> list[str]:
        if host not in table:
            raise OSError("no such host")
        return table[host]

    return resolve


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.3.4",
        "192.168.1.1",
        "169.254.169.254",  # cloud metadata
        "100.64.0.1",  # CGNAT
        "0.0.0.0",  # noqa: S104 - an address under test, not a bind
        "224.0.0.1",
        "::1",
        "fd00::1",  # unique local
        "fe80::1",
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
        "::ffff:10.0.0.1",
        "2001:db8::1",  # documentation range
    ],
)
def test_non_public_addresses(address: str) -> None:
    assert not is_public(address)


def test_public_addresses() -> None:
    assert is_public(PUBLIC)
    assert is_public("2606:4700:4700::1111")


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("file:///etc/passwd", "only http and https"),
        ("gopher://example.com/", "only http and https"),
        ("http://user:pw@example.com/", "credentials"),
        ("http://example.com:8080/", "ports 80 and 443"),
        ("http://localhost/", "internal host names"),
        ("http://db.internal/", "internal host names"),
        ("http://127.0.0.1/", "private or reserved"),
        ("http://[::1]/", "private or reserved"),
        ("http://2130706433/", "could not be resolved"),  # decimal IP is a name to us
        ("http://rebind.test/", "private or reserved"),  # one of its addresses is private
        ("http://missing.test/", "could not be resolved"),
        ("http:///nohost", "no host"),
    ],
)
async def test_blocked_urls(url: str, reason: str) -> None:
    dns = resolver({"rebind.test": [PUBLIC, "10.0.0.1"]})
    with pytest.raises(BlockedURLError) as info:
        await check_url(url, dns)
    assert reason in info.value.reason


async def test_checked_url_pins_the_address() -> None:
    checked = await check_url("HTTPS://Example.COM/a?b=1#frag", resolver({"example.com": [PUBLIC]}))
    assert checked.url == "https://example.com/a?b=1"
    assert checked.pinned_url == f"https://{PUBLIC}/a?b=1"
    assert checked.host_header == "example.com"
    v6 = await check_url("http://v6.test/", resolver({"v6.test": ["2606:4700:4700::1111"]}))
    assert v6.pinned_url == "http://[2606:4700:4700::1111]/"


def test_html_to_text() -> None:
    html = (
        "<html><head><title> Q3 &amp; results</title><script>steal()</script></head>"
        "<body><nav>Menu</nav><p>Revenue   <b>grew</b> 12%.</p><style>p{}</style>"
        "<div>Line one<br>line two</div><template><p>hidden</p></template></body></html>"
    )
    title, text = html_to_text(html)
    assert title == "Q3 & results"
    assert "steal" not in text and "hidden" not in text and "p{}" not in text
    assert "Revenue grew 12%." in text
    assert "Line one\nline two" in text


DNS = resolver({"example.com": [PUBLIC], "evil.test": ["169.254.169.254"]})


async def _fetch(handler: Callable[[httpx.Request], httpx.Response], **kw: Any) -> FetchedPage:
    options: dict[str, Any] = {"max_bytes": 100_000, "timeout_s": 5, "user_agent": "test-agent"}
    options.update(kw)
    return await fetch_page(
        options.pop("url", "https://example.com/page"),
        transport=httpx.MockTransport(handler),
        resolver=DNS,
        **options,
    )


async def test_fetch_connects_to_the_checked_ip_with_the_real_host() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=b"<title>T</title><p>Hello</p>",
        )

    page = await _fetch(handler)
    assert (page.title, page.text, page.status) == ("T", "Hello", 200)
    assert page.final_url == "https://example.com/page"
    request = seen[0]
    assert request.url.host == PUBLIC
    assert request.headers["host"] == "example.com"
    assert request.extensions["sni_hostname"] == "example.com"
    assert len(page.sha256) == 64


async def test_redirect_to_internal_address_is_refused() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://evil.test/latest/meta-data"})

    with pytest.raises(FetchError) as info:
        await _fetch(handler)
    assert info.value.code == "blocked_url"


async def test_redirects_are_followed_and_rechecked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(301, headers={"location": "/new"})
        return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"moved here")

    page = await _fetch(handler, url="https://example.com/old")
    assert page.final_url == "https://example.com/new"
    assert page.text == "moved here"

    def loop(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "/again"})

    with pytest.raises(FetchError) as info:
        await _fetch(loop)
    assert info.value.code == "too_many_redirects"


async def test_size_cap_applies_to_decompressed_bytes() -> None:
    bomb = gzip.compress(b"a" * 5_000_000)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "text/plain", "content-encoding": "gzip"}, content=bomb
        )

    page = await _fetch(handler, max_bytes=50_000)
    assert page.truncated
    assert len(page.text) <= 50_000


async def test_fetch_errors() -> None:
    def binary(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/zip"}, content=b"PK")

    with pytest.raises(FetchError) as info:
        await _fetch(binary)
    assert info.value.code == "unsupported_type"

    with pytest.raises(FetchError) as info:
        await _fetch(lambda r: httpx.Response(404))
    assert info.value.code == "http_error"

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(FetchError) as info:
        await _fetch(down)
    assert info.value.code == "unreachable"


async def test_brave_and_tavily_results_are_parsed() -> None:
    def brave(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-subscription-token"] == "k"
        assert request.url.params["q"] == "solar output"
        return httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {"title": "A", "url": "https://a.test/", "description": "aa", "age": "1d"},
                        {"title": "Bad", "url": "javascript:alert(1)"},
                    ]
                }
            },
        )

    hits = await search(
        "brave", "k", "solar output", count=5, timeout_s=5, transport=httpx.MockTransport(brave)
    )
    assert [(h.title, h.url, h.snippet, h.published) for h in hits] == [
        ("A", "https://a.test/", "aa", "1d")
    ]

    def tavily(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer k"
        assert json.loads(request.content)["max_results"] == 2
        return httpx.Response(
            200, json={"results": [{"title": "T", "url": "https://t.test/", "content": "tt"}]}
        )

    hits = await search(
        "tavily", "k", "q", count=2, timeout_s=5, transport=httpx.MockTransport(tavily)
    )
    assert hits[0].snippet == "tt"

    with pytest.raises(SearchError) as info:
        await search(
            "brave", "bad", "q", count=1, timeout_s=5,
            transport=httpx.MockTransport(lambda r: httpx.Response(401)),
        )  # fmt: skip
    assert info.value.code == "auth"
    with pytest.raises(SearchError) as info:
        await search(
            "brave", "k", "q", count=1, timeout_s=5,
            transport=httpx.MockTransport(lambda r: httpx.Response(429)),
        )  # fmt: skip
    assert info.value.retryable
