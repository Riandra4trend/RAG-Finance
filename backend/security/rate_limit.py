"""In-process sliding-window rate limiter.

Per process (and per replica): sufficient for a modular monolith; put a shared limiter
(e.g. at the reverse proxy) in front when running several replicas.
"""

import time
from collections import defaultdict, deque

from backend.core.errors import RateLimitError


class RateLimiter:
    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, *, limit: int, window_seconds: float = 60.0) -> None:
        if limit <= 0:
            return
        now = time.monotonic()
        events = self._events[key]
        while events and now - events[0] > window_seconds:
            events.popleft()
        if len(events) >= limit:
            retry_after = int(window_seconds - (now - events[0])) + 1
            raise RateLimitError(
                "Too many requests. Please wait a moment and try again.",
                details={"retry_after_seconds": retry_after},
            )
        events.append(now)


rate_limiter = RateLimiter()
