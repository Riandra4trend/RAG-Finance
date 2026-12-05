"""In-process sliding-window rate limiter.

Per process (and per replica): sufficient for a modular monolith; put a shared limiter
(e.g. at the reverse proxy) in front when running several replicas.
"""

import logging
import time
from collections import defaultdict, deque

from backend.core import messages
from backend.core.errors import RateLimitError
from backend.logging.throttle import LogThrottle

logger = logging.getLogger(__name__)

KEY_SEPARATOR = ":"


class RateLimiter:
    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._log_throttles: dict[float, LogThrottle] = {}

    def check(self, key: str, *, limit: int, window_seconds: float = 60.0) -> None:
        if limit <= 0:
            return
        now = time.monotonic()
        events = self._events[key]
        while events and now - events[0] > window_seconds:
            events.popleft()
        if len(events) >= limit:
            retry_after = int(window_seconds - (now - events[0])) + 1
            self._log_rejection(key, limit, window_seconds, retry_after)
            raise RateLimitError(messages.RATE_LIMITED, details={"retry_after_seconds": retry_after})
        events.append(now)

    def _log_rejection(self, key: str, limit: int, window_seconds: float, retry_after: int) -> None:
        # One line per key and window: a client hammering the limit does not flood the log.
        throttle = self._log_throttles.setdefault(window_seconds, LogThrottle(window_seconds))
        suppressed = throttle.check(key)
        if suppressed is None:
            return
        logger.warning(
            "rate_limited",
            extra={
                "scope": key.partition(KEY_SEPARATOR)[0],
                "key": key,
                "limit": limit,
                "retry_after_seconds": retry_after,
                "suppressed": suppressed,
            },
        )


rate_limiter = RateLimiter()
