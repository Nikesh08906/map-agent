"""Error model shared by all layers, rendered as RFC 9457 problem+json by the API layer."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base for expected, user-presentable errors. Never carries secrets or internals."""

    status_code: int = 400
    code: str = "bad_request"
    title: str = "Bad request"

    def __init__(self, detail: str | None = None, *, extra: dict[str, Any] | None = None) -> None:
        super().__init__(detail or self.title)
        self.detail = detail or self.title
        self.extra = extra or {}


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"
    title = "Not found"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"
    title = "Conflict"


class InvalidStateTransitionError(ConflictError):
    code = "invalid_state_transition"
    title = "Invalid state transition"


class UnauthenticatedError(AppError):
    status_code = 401
    code = "unauthenticated"
    title = "Authentication required"


class ForbiddenError(AppError):
    status_code = 403
    code = "forbidden"
    title = "Forbidden"


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"
    title = "Too many requests"

    def __init__(self, retry_after: int, detail: str | None = None) -> None:
        super().__init__(detail or "Too many requests. Try again later.")
        self.retry_after = retry_after
