import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend.embeddings import EmbeddingError, EmbeddingQuotaExhausted, create_embedder
from backend.embeddings.gemini import GeminiEmbedder
from backend.embeddings.rate_limit import EmbeddingRateLimiter
from backend.llm.exceptions import LlmAuthenticationError, LlmProviderError
from backend.llm.openrouter import OpenRouterClient
from backend.models.llm import ChatMessage
from backend.tests.conftest import keyed_router, make_settings

# -- provider selection -----------------------------------------------------------------------


def test_gemini_key_is_used_when_openrouter_key_is_missing() -> None:
    settings = make_settings(gemini_api_key="gemini-demo-key", gemini_model="gemini-3.8-flash")
    assert settings.llm_provider == "gemini"
    assert settings.llm_api_key is not None and settings.llm_api_key.get_secret_value() == "gemini-demo-key"
    assert settings.llm_base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert settings.llm_default_model == "gemini-3.8-flash"
    assert settings.available_models == ["gemini-3.8-flash", "test/model-b"]


def test_openrouter_key_takes_precedence_and_empty_gemini_key_is_unset() -> None:
    both = make_settings(openrouter_api_key="sk-or", gemini_api_key="g-key")
    assert both.llm_provider == "openrouter" and both.llm_default_model == "test/model-a"
    assert make_settings(gemini_api_key="  ").gemini_api_key is None
    assert make_settings().llm_api_key is None


# -- chat client against Gemini -----------------------------------------------------------------


def gemini_client(handler, **overrides) -> OpenRouterClient:  # noqa: ANN001, ANN003
    settings = make_settings(gemini_api_key="g-key", openrouter_site_url="https://example.test", **overrides)
    return keyed_router(settings, httpx.MockTransport(handler))


async def test_gemini_stream_payload_and_headers() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["headers"] = request.headers
        body = (
            'data: {"model": "gemini-3.8-flash", "choices": [{"delta": {"content": "Halo"}, "finish_reason": "stop"}],'
            ' "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    client = gemini_client(handler, gemini_model="gemini-3.8-flash", llm_max_output_tokens=1800)
    assert client.is_configured
    chunks = [chunk async for chunk in client.stream_chat([ChatMessage(role="user", content="hi")])]
    assert "".join(chunk.content for chunk in chunks) == "Halo"
    assert any(chunk.usage and chunk.usage.total_tokens == 6 for chunk in chunks)

    body = seen["body"]
    assert seen["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert seen["headers"]["authorization"] == "Bearer g-key"
    assert "http-referer" not in seen["headers"] and "x-title" not in seen["headers"]
    assert body["model"] == "gemini-3.8-flash"
    assert body["max_tokens"] == 1800 + 4096  # thinking headroom
    assert body["reasoning_effort"] == "low"
    assert body["stream_options"] == {"include_usage": True}
    assert "temperature" not in body and "usage" not in body


async def test_gemini_complete_chat_without_reasoning_effort() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"model": "m", "choices": [{"message": {"content": "ok"}}]})

    client = gemini_client(handler, gemini_reasoning_effort="", gemini_thinking_tokens=0)
    response = await client.complete_chat([ChatMessage(role="user", content="x")], max_tokens=120, temperature=0.0)
    assert response.content == "ok"
    assert seen["body"]["max_tokens"] == 120
    assert "reasoning_effort" not in seen["body"] and "stream_options" not in seen["body"]
    assert "temperature" not in seen["body"]


def model_router(statuses: dict[str, list[int]], seen: list[str]):  # noqa: ANN201
    """Answers each model with its queued error statuses, then with a normal reply."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body["model"])
        queue = statuses.get(body["model"], [])
        if queue:
            return httpx.Response(queue.pop(0), json=[{"error": {"code": 0, "status": "UNAVAILABLE"}}])
        if body["stream"]:
            return httpx.Response(200, content=b'data: {"choices": [{"delta": {"content": "ok"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    return handler


async def test_overloaded_or_rate_limited_model_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.llm.openrouter as module

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(module.asyncio, "sleep", fake_sleep)
    overrides = {"gemini_model": "m1", "llm_fallback_models": ["m2", "m1", "m3"]}

    seen: list[str] = []  # overloaded: one retry, then the next model
    client = gemini_client(model_router({"m1": [503, 503, 503]}, seen), **overrides)
    response = await client.complete_chat([ChatMessage(role="user", content="x")])
    assert response.content == "ok" and response.model == "m2"
    assert seen == ["m1", "m1", "m2"] and len(sleeps) == 1

    seen, sleeps[:] = [], []  # quota: the next model at once, no waiting
    client = gemini_client(model_router({"m1": [429]}, seen), **overrides)
    chunks = [chunk async for chunk in client.stream_chat([ChatMessage(role="user", content="x")])]
    assert "".join(chunk.content for chunk in chunks) == "ok" and chunks[0].model == "m2"
    assert seen == ["m1", "m2"] and sleeps == []

    seen = []  # every model fails: the last one is retried fully, then the error surfaces
    client = gemini_client(model_router({"m1": [429], "m2": [429], "m3": [503] * 9}, seen), **overrides)
    with pytest.raises(LlmProviderError, match="503"):
        await client.complete_chat([ChatMessage(role="user", content="x")])
    assert seen == ["m1", "m2"] + ["m3"] * module.RETRY_ATTEMPTS


def stalling_router(behaviour: dict[str, list[str]], seen: list[str]):  # noqa: ANN201
    """Each model follows its queued behaviour ('stall': accepts and never sends a byte,
    'timeout': the connection times out), then answers normally."""

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body["model"])
        queue = behaviour.get(body["model"], [])
        action = queue.pop(0) if queue else "ok"
        if action == "timeout":
            raise httpx.ReadTimeout("read timed out", request=request)
        if action == "stall":
            async def never():  # noqa: ANN202
                await asyncio.Event().wait()
                yield b""

            return httpx.Response(200, content=never())
        if body["stream"]:
            return httpx.Response(
                200, content=b'data: {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n'
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    return handler


async def test_stalled_or_unreachable_model_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_wait(self, attempt: int, status_code: int | None) -> None:  # noqa: ANN001
        return None

    monkeypatch.setattr(OpenRouterClient, "_wait_before_retry", no_wait)
    overrides = {"gemini_model": "m1", "llm_fallback_models": ["m2"], "llm_first_token_timeout_seconds": 0.05}
    message = [ChatMessage(role="user", content="x")]

    seen: list[str] = []  # accepted but silent: replaced once the first-token timeout passes
    client = gemini_client(stalling_router({"m1": ["stall"]}, seen), **overrides)
    chunks = [chunk async for chunk in client.stream_chat(message)]
    assert "".join(chunk.content for chunk in chunks) == "ok" and chunks[0].model == "m2" and seen == ["m1", "m2"]

    for call in ("stream", "complete"):  # a dropped connection before any output
        seen = []
        client = gemini_client(stalling_router({"m1": ["timeout"]}, seen), **overrides)
        if call == "stream":
            text = "".join([chunk.content async for chunk in client.stream_chat(message)])
        else:
            text = (await client.complete_chat(message)).content
        assert text == "ok" and seen == ["m1", "m2"]

    seen = []  # every model stalls: the last one gets one more try, then a clear error
    client = gemini_client(stalling_router({"m1": ["stall"], "m2": ["stall", "stall"]}, seen), **overrides)
    with pytest.raises(LlmProviderError, match="did not answer"):
        [chunk async for chunk in client.stream_chat(message)]
    assert seen == ["m1", "m2", "m2"]


async def test_stream_cut_off_mid_answer_is_an_error() -> None:
    def cut_off(request: httpx.Request) -> httpx.Response:  # no finish_reason, no [DONE]
        return httpx.Response(200, content=b'data: {"choices": [{"delta": {"content": "Berdasarkan simulasi"}}]}\n\n')

    chunks = []
    with pytest.raises(LlmProviderError, match="ended before the answer was complete"):
        async for chunk in gemini_client(cut_off).stream_chat([ChatMessage(role="user", content="x")]):
            chunks.append(chunk)
    assert "".join(chunk.content for chunk in chunks) == "Berdasarkan simulasi"


async def test_overloaded_model_is_retried_before_streaming(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.llm.openrouter as module

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(module.asyncio, "sleep", fake_sleep)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(503, json=[{"error": {"code": 503, "status": "UNAVAILABLE"}}])
        if json.loads(request.content)["stream"]:
            return httpx.Response(200, content=b'data: {"choices": [{"delta": {"content": "ok"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={"model": "m", "choices": [{"message": {"content": "ok"}}]})

    chunks = [c async for c in gemini_client(handler).stream_chat([ChatMessage(role="user", content="x")])]
    assert "".join(chunk.content for chunk in chunks) == "ok" and calls["n"] == 3 and len(sleeps) == 2

    calls["n"] = 0
    assert (await gemini_client(handler).complete_chat([ChatMessage(role="user", content="x")])).content == "ok"

    def always_busy(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503, text="high demand")

    calls["n"] = 0
    with pytest.raises(LlmProviderError, match="503"):
        await gemini_client(always_busy).complete_chat([ChatMessage(role="user", content="x")])
    assert calls["n"] == module.RETRY_ATTEMPTS


async def test_gemini_invalid_key_is_an_authentication_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}})

    with pytest.raises(LlmAuthenticationError, match="Gemini API key in Settings"):
        await gemini_client(handler).complete_chat([ChatMessage(role="user", content="x")])


# -- embeddings -------------------------------------------------------------------------------


def gemini_embedder(handler, **kwargs) -> GeminiEmbedder:  # noqa: ANN001, ANN003
    values = {"api_key": "g-key", "model": "gemini-embedding-2", "dimension": 3, "batch_size": 2}
    values.update(kwargs)
    return GeminiEmbedder(**values, transport=httpx.MockTransport(handler))


def embeddings_response(request: httpx.Request) -> httpx.Response:
    count = len(json.loads(request.content)["requests"])
    return httpx.Response(200, json={"embeddings": [{"values": [3.0, 4.0, float(i)]} for i in range(count)]})


async def test_gemini_embedder_batches_with_task_prompts() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return embeddings_response(request)

    embedder = gemini_embedder(handler)
    assert embedder.model_key == "gemini:gemini-embedding-2:3"
    vectors = await embedder.embed_documents(["a", "b", "c"])
    assert len(requests) == 2  # batch_size=2
    assert str(requests[0].url) == (
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-2:batchEmbedContents"
    )
    assert requests[0].headers["x-goog-api-key"] == "g-key"
    first = json.loads(requests[0].content)["requests"]
    assert first[0] == {
        "model": "models/gemini-embedding-2",
        "outputDimensionality": 3,
        "content": {"parts": [{"text": "title: none | text: a"}]},
    }
    assert vectors[0] == pytest.approx([0.6, 0.8, 0.0])  # normalised

    await embedder.embed_query("pajak")
    query = json.loads(requests[-1].content)["requests"][0]
    assert query["content"]["parts"][0]["text"] == "task: search result | query: pajak"


async def test_gemini_embedding_001_uses_task_types_instead_of_prompts() -> None:
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return embeddings_response(request)

    embedder = gemini_embedder(handler, model="models/gemini-embedding-001")
    await embedder.embed_documents(["a"])
    await embedder.embed_query("q")
    assert bodies[0]["requests"][0]["taskType"] == "RETRIEVAL_DOCUMENT"
    assert bodies[0]["requests"][0]["content"]["parts"][0]["text"] == "a"
    assert bodies[1]["requests"][0]["taskType"] == "RETRIEVAL_QUERY"
    assert bodies[1]["requests"][0]["content"]["parts"][0]["text"] == "q"


async def test_gemini_embedder_honours_retry_delay_and_rejects_bad_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.embeddings.gemini as module

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(module.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(module.random, "uniform", lambda low, high: 0.0)
    calls = {"n": 0}

    def rate_limited_once(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, text='{"error": {"details": [{"retryDelay": "37s"}]}}')
        return embeddings_response(request)

    await gemini_embedder(rate_limited_once).embed_documents(["x"])
    assert sleeps == [38.0] and calls["n"] == 2

    # A query never waits that long: it fails fast and retrieval falls back to keyword search.
    calls["n"] = 0
    with pytest.raises(EmbeddingQuotaExhausted, match="HTTP 429"):
        await gemini_embedder(rate_limited_once).embed_query("x")
    assert sleeps == [38.0] and calls["n"] == 1

    def invalid_key(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text='{"error": {"details": [{"reason": "API_KEY_INVALID"}]}}')

    with pytest.raises(EmbeddingError, match="rejected the API key"):
        await gemini_embedder(invalid_key).embed_query("x")

    with pytest.raises(EmbeddingError, match="No API key"):
        await gemini_embedder(invalid_key, api_key=None).embed_query("x")


def test_factory_builds_gemini_embedder_from_gemini_key() -> None:
    embedder = create_embedder(
        make_settings(
            embedding_provider="gemini", embedding_model="gemini-embedding-2", embedding_dimension=768,
            gemini_api_key="g-key", embedding_batch_size=500,
        )
    )
    assert isinstance(embedder, GeminiEmbedder)
    assert embedder.api_key == "g-key" and embedder.dimension == 768 and embedder.batch_size == 100


# -- quota handling ---------------------------------------------------------------------------


def quota_429(quota_id: str, retry_delay: str = "30s", message: str = "You exceeded your current quota.") -> httpx.Response:
    return httpx.Response(429, json={"error": {
        "code": 429, "message": message, "status": "RESOURCE_EXHAUSTED",
        "details": [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{
                "quotaMetric": "generativelanguage.googleapis.com/embed_content_free_tier_requests",
                "quotaId": quota_id, "quotaValue": "100",
            }]},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry_delay},
        ],
    }})


PER_MINUTE = "EmbedContentRequestsPerMinutePerProjectPerModel-FreeTier"
PER_DAY = "EmbedContentRequestsPerDayPerProjectPerModel-FreeTier"
NOW = datetime(2026, 9, 27, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def fake_time(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Frozen wall clock and a sleep that advances it, with jitter disabled."""
    import backend.embeddings.gemini as module

    state: dict = {"now": NOW, "sleeps": []}

    async def fake_sleep(seconds: float) -> None:
        state["sleeps"].append(seconds)
        state["now"] += timedelta(seconds=seconds)

    monkeypatch.setattr(module.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(module.random, "uniform", lambda low, high: 0.0)
    monkeypatch.setattr(module, "_now", lambda: state["now"])
    return state


async def test_gemini_per_minute_429_is_retried_patiently_beyond_six_attempts(fake_time: dict) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return quota_429(PER_MINUTE) if calls["n"] <= 10 else embeddings_response(request)

    vectors = await gemini_embedder(handler).embed_documents(["a"])
    assert len(vectors) == 1 and calls["n"] == 11
    assert fake_time["sleeps"] == [31.0] * 10


async def test_gemini_per_minute_429_cools_down_the_shared_limiter(fake_time: dict) -> None:
    limiter_sleeps: list[float] = []
    clock = {"now": 0.0}

    async def limiter_sleep(seconds: float) -> None:
        limiter_sleeps.append(seconds)
        clock["now"] += seconds

    limiter = EmbeddingRateLimiter(clock=lambda: clock["now"], sleep=limiter_sleep)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return quota_429(PER_MINUTE, "20s") if calls["n"] == 1 else embeddings_response(request)

    await gemini_embedder(handler, limiter=limiter).embed_documents(["a"])
    assert calls["n"] == 2
    assert limiter_sleeps == [21.0]  # every worker waits in the limiter, not in its own sleep
    assert fake_time["sleeps"] == []


async def test_gemini_429_gives_up_after_max_wait(fake_time: dict) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return quota_429(PER_MINUTE, "50s")

    embedder = gemini_embedder(handler, max_rate_limit_wait_seconds=100)
    with pytest.raises(EmbeddingQuotaExhausted) as caught:
        await embedder.embed_documents(["a"])
    assert calls["n"] == 2 and fake_time["sleeps"] == [51.0]
    assert "EmbedContentRequestsPerMinute" in caught.value.message
    assert caught.value.details["provider_error"]["error"]["details"][0]["violations"][0]["quotaId"] == PER_MINUTE
    assert caught.value.details["retry_at"] is None
    assert caught.value.stage == "embed" and caught.value.code == "embedding_quota_exhausted"


async def test_gemini_daily_quota_stops_and_blocks_other_calls(fake_time: dict) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return quota_429(PER_DAY, "40s")

    embedder = gemini_embedder(handler, limiter=EmbeddingRateLimiter())
    assert embedder.unavailable_until() is None
    with pytest.raises(EmbeddingQuotaExhausted) as caught:
        await embedder.embed_documents(["a"])
    reset = datetime(2026, 9, 28, 7, 0, tzinfo=timezone.utc)  # next midnight Pacific
    assert caught.value.details["retry_at"] == reset.isoformat()
    assert caught.value.details["quota_ids"] == [PER_DAY]
    assert "--wait-for-quota" in (caught.value.suggested_action or "")
    assert calls["n"] == 1 and fake_time["sleeps"] == []

    with pytest.raises(EmbeddingQuotaExhausted, match="no request was sent"):
        await embedder.embed_documents(["b"])
    with pytest.raises(EmbeddingQuotaExhausted):
        await embedder.embed_query("b")
    assert calls["n"] == 1  # blocked calls never reach the API
    assert embedder.unavailable_until() == reset


async def test_gemini_daily_quota_wait_mode_sleeps_until_reset_then_succeeds(fake_time: dict) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return quota_429(PER_DAY) if calls["n"] == 1 else embeddings_response(request)

    embedder = gemini_embedder(handler, limiter=EmbeddingRateLimiter(), daily_quota_action="wait")
    vectors = await embedder.embed_documents(["a"])
    assert len(vectors) == 1 and calls["n"] == 2
    reset = datetime(2026, 9, 28, 7, 0, tzinfo=timezone.utc)
    assert fake_time["now"] >= reset + timedelta(seconds=60)
    assert sum(fake_time["sleeps"]) == (reset + timedelta(seconds=60) - NOW).total_seconds()
    assert max(fake_time["sleeps"]) <= 300
    assert embedder.unavailable_until() is None  # wait mode never stops the job


async def test_full_error_is_not_truncated(fake_time: dict) -> None:
    message = "You exceeded your current quota. " + "details " * 200 + "* Quota exceeded for metric: the end"
    assert len(message) > 1000

    def handler(request: httpx.Request) -> httpx.Response:
        return quota_429(PER_MINUTE, "60s", message=message)

    with pytest.raises(EmbeddingQuotaExhausted) as caught:
        await gemini_embedder(handler, max_rate_limit_wait_seconds=0).embed_documents(["a"])
    assert message in caught.value.message and caught.value.message.endswith("the end")
    assert caught.value.details["provider_error"]["error"]["message"] == message


async def test_batches_respect_limiter_texts_and_tokens() -> None:
    sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sizes.append(len(json.loads(request.content)["requests"]))
        return embeddings_response(request)

    clock = {"now": 0.0}

    async def limiter_sleep(seconds: float) -> None:
        clock["now"] += seconds

    def paced(**limits: int) -> EmbeddingRateLimiter:
        return EmbeddingRateLimiter(clock=lambda: clock["now"], sleep=limiter_sleep, **limits)

    texts = [f"text {index}" for index in range(100)]
    by_texts = gemini_embedder(handler, batch_size=100, limiter=paced(requests_per_minute=40))
    assert len(await by_texts.embed_documents(texts)) == 100
    assert sizes == [40, 40, 20]
    assert [len(batch) for batch in by_texts.document_batches(texts)] == [40, 40, 20]

    sizes.clear()
    short = ["x" * 18] * 5  # 38 characters with the document prefix = 10 estimated tokens
    by_tokens = gemini_embedder(handler, batch_size=100, limiter=paced(tokens_per_minute=25))
    await by_tokens.embed_documents(short)
    assert sizes == [2, 2, 1]


async def test_query_fails_fast_during_cooldown(fake_time: dict) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return embeddings_response(request)

    limiter = EmbeddingRateLimiter()
    limiter.cool_down(60)
    with pytest.raises(EmbeddingError):
        await gemini_embedder(handler, limiter=limiter).embed_query("pajak")
    assert calls["n"] == 0 and all(seconds <= 10 for seconds in fake_time["sleeps"])


def test_factory_wires_rate_limits() -> None:
    def build(**overrides) -> GeminiEmbedder:  # noqa: ANN003
        embedder = create_embedder(make_settings(
            embedding_provider="gemini", embedding_model="gemini-embedding-2", embedding_dimension=768,
            gemini_api_key="factory-wiring-key", **overrides,
        ))
        assert isinstance(embedder, GeminiEmbedder)
        return embedder

    first = build(embedding_requests_per_minute=90, embedding_tokens_per_minute=25000,
                  embedding_rate_limit_max_wait_seconds=600, embedding_daily_quota_action="wait",
                  embedding_query_max_wait_seconds=5)
    assert first.limiter is not None
    assert (first.limiter.requests_per_minute, first.limiter.tokens_per_minute) == (90, 25000)
    assert first.max_rate_limit_wait_seconds == 600 and first.daily_quota_action == "wait"
    assert first.query_max_wait_seconds == 5
    second = build(embedding_requests_per_minute=90, embedding_tokens_per_minute=25000)
    assert second.limiter is first.limiter  # one limiter per process and quota
    assert second.daily_quota_action == "stop" and second.query_max_wait_seconds == 10

    # 0/0 = unlimited pacing; the 429 cool-down and daily stop are still shared.
    unlimited = build()
    assert unlimited.limiter is first.limiter
    assert (unlimited.limiter.requests_per_minute, unlimited.limiter.tokens_per_minute) == (0, 0)
