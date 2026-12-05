import time
from collections.abc import Callable

MAX_TRACKED_KEYS = 10_000


class LogThrottle:
    def __init__(self, interval_seconds: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._interval = interval_seconds
        self._clock = clock
        self._last: dict[str, float] = {}
        self._suppressed: dict[str, int] = {}

    def check(self, key: str) -> int | None:
        now = self._clock()
        last = self._last.get(key)
        if last is not None and now - last < self._interval:
            self._suppressed[key] = self._suppressed.get(key, 0) + 1
            return None
        if len(self._last) >= MAX_TRACKED_KEYS:
            self._forget_before(now - self._interval)
        self._last[key] = now
        return self._suppressed.pop(key, 0)

    def _forget_before(self, cutoff: float) -> None:
        for stale in [name for name, seen in self._last.items() if seen < cutoff]:
            self._last.pop(stale, None)
            self._suppressed.pop(stale, None)
