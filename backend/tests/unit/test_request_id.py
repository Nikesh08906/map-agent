from __future__ import annotations

from app.observability.context import sanitize_request_id


def test_valid_client_request_id_is_kept() -> None:
    assert sanitize_request_id("abc-12345678") == "abc-12345678"


def test_unsafe_request_ids_are_replaced() -> None:
    for bad in [None, "", "short", "has space in it", "x" * 200, "inject\nnewline-123"]:
        result = sanitize_request_id(bad)
        assert result != bad
        assert len(result) == 32
