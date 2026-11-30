"""In-process sliding-window rate limiter.

Limits are per API process. With several API replicas the effective limit is multiplied by
the replica count; a shared (Redis/Postgres) backend can replace this class without changing
callers. Documented in docs/security/README.md.
"""

from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from threading import Lock


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def _prune(self, key: str, window: float, now: float) -> deque[float]:
        hits = self._hits[key]
        while hits and hits[0] <= now - window:
            hits.popleft()
        return hits

    def retry_after(self, key: str, limit: int, window_seconds: float) -> int | None:
        """Seconds until another hit is allowed, or None if under the limit (no hit recorded)."""
        now = time.monotonic()
        with self._lock:
            hits = self._prune(key, window_seconds, now)
            if len(hits) < limit:
                return None
            return max(1, math.ceil(hits[0] + window_seconds - now))

    def hit(self, key: str, window_seconds: float) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(key, window_seconds, now).append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)
