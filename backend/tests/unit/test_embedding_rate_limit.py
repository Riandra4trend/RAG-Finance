import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from backend.embeddings.gemini import parse_gemini_error
from backend.embeddings.rate_limit import (
    EmbeddingRateLimiter,
    RateLimitWaitTooLong,
    limiter_key,
    next_daily_reset,
    shared_limiter,
)


class FakeClock:
    """Monotonic clock whose sleep advances time instantly (and yields to other tasks)."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)


def limiter(clock: FakeClock, **limits: int) -> EmbeddingRateLimiter:
    return EmbeddingRateLimiter(clock=clock, sleep=clock.sleep, **limits)


# -- pacing ------------------------------------------------------------------------------------


async def test_limiter_paces_texts_per_minute() -> None:
    clock = FakeClock()
    paced = limiter(clock, requests_per_minute=100)
    assert await paced.acquire(texts=100, tokens=0) == 0.0
    assert clock.sleeps == []
    assert await paced.acquire(texts=100, tokens=0) == 60.0
    assert clock.sleeps == [60.0]


async def test_limiter_paces_tokens_per_minute() -> None:
    clock = FakeClock()
    paced = limiter(clock, tokens_per_minute=30000)
    await paced.acquire(texts=1, tokens=20000)
    await paced.acquire(texts=1, tokens=20000)
    assert clock.sleeps == [60.0]


async def test_limiter_zero_means_unlimited() -> None:
    clock = FakeClock()
    unlimited = limiter(clock)
    for _ in range(500):
        await unlimited.acquire(texts=100, tokens=30000)
    assert clock.sleeps == []


async def test_limiter_never_exceeds_limit_in_any_60s_window_and_is_fifo() -> None:
    clock = FakeClock()
    paced = limiter(clock, requests_per_minute=100)
    arrivals: list[tuple[int, int]] = []
    sends: list[tuple[float, int, int]] = []

    async def worker(number: int) -> None:
        for request in range(3):
            arrivals.append((number, request))
            await paced.acquire(texts=40, tokens=0)
            sends.append((clock.now, number, request))

    await asyncio.gather(*(worker(number) for number in range(6)))
    assert len(sends) == 18
    assert [(number, request) for _, number, request in sends] == arrivals  # served in arrival order
    for start, _, _ in sends:
        in_window = sum(40 for sent_at, _, _ in sends if start <= sent_at < start + 60)
        assert in_window <= 100


async def test_cool_down_pauses_every_worker() -> None:
    clock = FakeClock()
    paced = limiter(clock)
    paced.cool_down(37)
    assert paced.cooldown_remaining() == 37
    assert await paced.acquire(texts=1, tokens=1) >= 37
    assert paced.cooldown_remaining() == 0.0


async def test_acquire_max_wait_raises() -> None:
    clock = FakeClock()
    paced = limiter(clock, requests_per_minute=100)
    await paced.acquire(texts=100, tokens=0)
    with pytest.raises(RateLimitWaitTooLong) as caught:
        await paced.acquire(texts=100, tokens=0, max_wait=5)
    assert caught.value.wait_seconds == 60.0
    assert clock.sleeps == []


def test_record_counts_without_waiting() -> None:
    clock = FakeClock()
    paced = limiter(clock, requests_per_minute=100)
    paced.record(texts=100, tokens=0)
    assert paced._window_wait(clock.now, 1, 0) == 60.0


def test_blocked_until_auto_clears() -> None:
    paced = EmbeddingRateLimiter()
    now = datetime(2026, 9, 27, 15, 0, tzinfo=timezone.utc)
    paced.block_until(now + timedelta(hours=1))
    paced.block_until(now + timedelta(minutes=5))  # never shortens a block
    assert paced.is_blocked(now)
    assert paced.blocked_until == now + timedelta(hours=1)
    assert not paced.is_blocked(now + timedelta(hours=2))
    assert paced.blocked_until is None


def test_next_daily_reset_is_midnight_pacific() -> None:
    summer = next_daily_reset(datetime(2026, 9, 27, 15, 0, tzinfo=timezone.utc))
    assert summer == datetime(2026, 9, 28, 7, 0, tzinfo=timezone.utc)  # PDT
    winter = next_daily_reset(datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc))
    assert winter == datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)  # PST


def test_shared_limiter_is_reused_per_key() -> None:
    key = limiter_key("gemini", "gemini-embedding-2", "secret-key-for-test")
    assert "secret-key-for-test" not in key and key.startswith("gemini:gemini-embedding-2:")
    first = shared_limiter(key, requests_per_minute=10, tokens_per_minute=0)
    again = shared_limiter(key, requests_per_minute=20, tokens_per_minute=500)
    assert again is first
    assert (first.requests_per_minute, first.tokens_per_minute) == (20, 500)
    other = shared_limiter(limiter_key("gemini", "gemini-embedding-2", "other-key"), requests_per_minute=10,
                           tokens_per_minute=0)
    assert other is not first


# -- Gemini error parsing ----------------------------------------------------------------------

QUOTA_BODY = {
    "error": {
        "code": 429,
        "message": "You exceeded your current quota. Please retry in 37.5s. \n* Quota exceeded for metric: "
                   "generativelanguage.googleapis.com/embed_content_free_tier_requests, limit: 1000",
        "status": "RESOURCE_EXHAUSTED",
        "details": [
            {
                "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                "violations": [
                    {
                        "quotaMetric": "generativelanguage.googleapis.com/embed_content_free_tier_requests",
                        "quotaId": "EmbedContentRequestsPerDayPerProjectPerModel-FreeTier",
                        "quotaValue": "1000",
                    }
                ],
            },
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "37.5s"},
        ],
    }
}


def test_parse_gemini_error_reads_quota_failure_and_retry_info() -> None:
    error = parse_gemini_error(429, json.dumps(QUOTA_BODY))
    assert error.is_daily_quota
    assert error.retry_after == 37.5
    assert error.quota_ids == ("EmbedContentRequestsPerDayPerProjectPerModel-FreeTier",)
    description = error.describe()
    assert description.startswith("HTTP 429 RESOURCE_EXHAUSTED | quota EmbedContentRequestsPerDayPerProjectPerModel")
    assert "generativelanguage.googleapis.com/embed_content_free_tier_requests, limit 1000" in description
    assert "retry in 37.5s" in description
    assert QUOTA_BODY["error"]["message"] in description  # never truncated
    details = error.details()
    assert details["provider_error"] == QUOTA_BODY and details["quota_values"] == ["1000"]

    wrapped = parse_gemini_error(429, json.dumps([QUOTA_BODY]))  # Gemini sometimes wraps errors in a list
    assert wrapped.is_daily_quota and wrapped.retry_after == 37.5

    per_minute = parse_gemini_error(429, '{"error": {"details": [{"retryDelay": "37s"}]}}')
    assert not per_minute.is_daily_quota and per_minute.retry_after == 37.0

    plain = parse_gemini_error(503, "upstream overloaded, please retry in 12s")
    assert plain.retry_after == 12.0 and plain.raw == plain.message == "upstream overloaded, please retry in 12s"
    assert plain.describe() == "HTTP 503 | retry in 12s | upstream overloaded, please retry in 12s"


# -- chat without a query vector ---------------------------------------------------------------


async def test_retrieval_falls_back_to_keyword_search_when_the_query_cannot_be_embedded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import asynccontextmanager

    from backend.embeddings import EmbeddingQuotaExhausted
    from backend.embeddings.local import HashingEmbedder
    from backend.retrieval import search
    from backend.retrieval.query_understanding import analyze_query
    from backend.retrieval.service import RetrievalService
    from backend.retrieval.types import RetrievalFilters
    from backend.tests.conftest import make_settings
    from backend.tests.helpers import make_candidate

    class QuotaGone(HashingEmbedder):
        async def embed_query(self, text: str) -> list[float]:
            raise EmbeddingQuotaExhausted("The Gemini embedding quota is exhausted", details={"retry_at": None})

    class NoDatabase:
        @asynccontextmanager
        async def session(self):  # noqa: ANN202
            yield None

    async def vector_search(*args: object, **kwargs: object) -> list:
        raise AssertionError("vector search needs a query vector")

    candidate = make_candidate()

    async def keyword_search(*args: object, **kwargs: object) -> list:
        return [(candidate, 0.8)]

    async def relations_for_documents(*args: object, **kwargs: object) -> dict:
        return {}

    async def amendment_lineage_chunks(*args: object, **kwargs: object) -> list:
        return []

    monkeypatch.setattr(search, "vector_search", vector_search)
    monkeypatch.setattr(search, "keyword_search", keyword_search)
    monkeypatch.setattr(search, "relations_for_documents", relations_for_documents)
    monkeypatch.setattr(search, "amendment_lineage_chunks", amendment_lineage_chunks)
    service = RetrievalService(settings=make_settings(), database=NoDatabase(), embedder=QuotaGone(dimension=8))
    analysis = analyze_query("Apa kewajiban bank terkait manajemen risiko teknologi informasi?", domain="finance")
    result = await service.retrieve(analysis, filters=RetrievalFilters(domain="finance"))
    assert result.trace["timings"]["vector_unavailable"] == 1.0
    assert result.trace["vector_candidates"] == []
    assert [item.chunk_id for item in result.candidates] == [candidate.chunk_id]
