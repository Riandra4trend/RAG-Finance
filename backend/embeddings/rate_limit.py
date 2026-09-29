"""Process-wide pacing for embedding requests.

Gemini's free tier counts every *text* inside a ``batchEmbedContents`` call as one
request (community-reported: about 100 per minute and 1,000 per day for each project and
model), next to an input-token budget per minute. Every worker of the process shares one
limiter per provider, model and API key, so N documents embedded concurrently never send
more than the quota accepts, and an HTTP 429 seen by one worker pauses all of them
instead of letting every worker retry in the same second.

A sliding 60-second window is used instead of a token bucket: a bucket holding a full
minute of capacity lets up to twice the limit through within one 60 s window (the full
bucket at the end of one minute plus its refill), which Google rejects.
"""

import asyncio
import hashlib
import time
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from datetime import time as day_time
from zoneinfo import ZoneInfo

WINDOW_SECONDS = 60.0
# Gemini's per-day quotas reset at midnight Pacific time.
QUOTA_TIMEZONE = ZoneInfo("America/Los_Angeles")


def next_daily_reset(now: datetime | None = None) -> datetime:
    """The next midnight Pacific time (when per-day quotas reset), in UTC."""
    local = (now or datetime.now(timezone.utc)).astimezone(QUOTA_TIMEZONE)
    midnight = datetime.combine(local.date() + timedelta(days=1), day_time.min, tzinfo=QUOTA_TIMEZONE)
    return midnight.astimezone(timezone.utc)


class RateLimitWaitTooLong(Exception):
    def __init__(self, wait_seconds: float) -> None:
        super().__init__(f"The embedding rate limit requires waiting {wait_seconds:.0f}s.")
        self.wait_seconds = wait_seconds


class EmbeddingRateLimiter:
    """Texts and estimated tokens per sliding minute, plus a shared 429 cool-down.

    ``0`` means unlimited on that dimension. ``clock`` and ``sleep`` are injectable so the
    pacing can be tested without waiting; ``sleep`` defaults to ``asyncio.sleep`` looked
    up at call time.
    """

    def __init__(
        self,
        *,
        requests_per_minute: int = 0,
        tokens_per_minute: int = 0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self.requests_per_minute = max(0, requests_per_minute)
        self.tokens_per_minute = max(0, tokens_per_minute)
        self._clock = clock
        self._sleep = sleep
        self._sent: deque[tuple[float, int, int]] = deque()  # (sent at, texts, tokens)
        self._cooldown_until = float("-inf")
        # Wall-clock time until which no request should be sent at all (daily quota gone).
        self.blocked_until: datetime | None = None
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    async def acquire(self, *, texts: int, tokens: int, max_wait: float | None = None) -> float:
        """Wait until a request of ``texts``/``tokens`` fits the window, then record it.

        Callers are served in arrival order (the lock is FIFO), so a large batch is never
        starved by small ones. Returns the seconds waited; raises ``RateLimitWaitTooLong``
        instead of waiting beyond ``max_wait``.
        """
        async with self._get_lock():
            started = self._clock()
            while True:
                now = self._clock()
                self._expire(now)
                wait = max(self._cooldown_until - now, self._window_wait(now, texts, tokens))
                if wait <= 0:
                    self._sent.append((now, texts, tokens))
                    return now - started
                if max_wait is not None and now - started + wait > max_wait:
                    raise RateLimitWaitTooLong(wait)
                await (self._sleep or asyncio.sleep)(wait)

    def record(self, *, texts: int, tokens: int) -> None:
        """Count a request sent without waiting (queries must never queue behind ingestion)."""
        now = self._clock()
        self._expire(now)
        self._sent.append((now, texts, tokens))

    def cool_down(self, seconds: float) -> None:
        """Pause every caller for ``seconds`` (called on any HTTP 429)."""
        self._cooldown_until = max(self._cooldown_until, self._clock() + seconds)

    def cooldown_remaining(self) -> float:
        return max(0.0, self._cooldown_until - self._clock())

    def block_until(self, when: datetime) -> None:
        if self.blocked_until is None or when > self.blocked_until:
            self.blocked_until = when

    def is_blocked(self, now: datetime | None = None) -> bool:
        if self.blocked_until is not None and (now or datetime.now(timezone.utc)) >= self.blocked_until:
            self.blocked_until = None
        return self.blocked_until is not None

    # -- internals --------------------------------------------------------------------------

    def _get_lock(self) -> asyncio.Lock:
        # A lock is bound to one event loop; tests (and asyncio.run callers) start new ones.
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    def _expire(self, now: float) -> None:
        while self._sent and now - self._sent[0][0] >= WINDOW_SECONDS:
            self._sent.popleft()

    def _window_wait(self, now: float, texts: int, tokens: int) -> float:
        """Seconds until enough of the window expires for this request to fit."""
        wait = 0.0
        for position, limit, cost in ((1, self.requests_per_minute, texts), (2, self.tokens_per_minute, tokens)):
            if limit <= 0:
                continue
            # A request larger than the limit is sent alone once the window is empty.
            excess = sum(entry[position] for entry in self._sent) + min(cost, limit) - limit
            if excess <= 0:
                continue
            freed = 0
            for entry in self._sent:
                freed += entry[position]
                if freed >= excess:
                    wait = max(wait, entry[0] + WINDOW_SECONDS - now)
                    break
        return wait


_SHARED: dict[str, EmbeddingRateLimiter] = {}


def limiter_key(provider: str, model: str, api_key: str | None) -> str:
    """Quotas are per project and model; the key identifies the project without storing it."""
    digest = hashlib.sha256((api_key or "").encode()).hexdigest()[:16]
    return f"{provider}:{model}:{digest}"


def shared_limiter(key: str, *, requests_per_minute: int, tokens_per_minute: int) -> EmbeddingRateLimiter:
    """The process-wide limiter for ``key`` (created on first use, limits kept current)."""
    limiter = _SHARED.get(key)
    if limiter is None:
        limiter = _SHARED[key] = EmbeddingRateLimiter(
            requests_per_minute=requests_per_minute, tokens_per_minute=tokens_per_minute
        )
    else:
        limiter.requests_per_minute = max(0, requests_per_minute)
        limiter.tokens_per_minute = max(0, tokens_per_minute)
    return limiter
