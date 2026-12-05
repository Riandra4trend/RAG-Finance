import json
import time

import httpx
import pytest

from backend.auth.passwords import hash_password, validate_password_strength, verify_password
from backend.auth.service import signing_secret
from backend.auth.tokens import _b64, _unb64, sign_token, verify_token
from backend.embeddings import EmbeddingError, create_embedder
from backend.embeddings.local import HashingEmbedder
from backend.embeddings.openai_compatible import OpenAICompatibleEmbedder
from backend.llm.exceptions import LlmAuthenticationError, LlmProviderError
from backend.llm.openrouter import OpenRouterClient
from backend.models.llm import ChatMessage
from backend.tests.conftest import keyed_router, make_settings
from backend.utils.sse import format_sse

# -- passwords & tokens -----------------------------------------------------------------------


def test_password_hash_roundtrip() -> None:
    encoded = hash_password("Rahasia123!")
    assert encoded.startswith("scrypt$16384$8$1$")
    assert verify_password("Rahasia123!", encoded)
    assert not verify_password("rahasia123!", encoded)
    assert hash_password("Rahasia123!") != encoded  # random salt


@pytest.mark.parametrize("encoded", ["", "plain", "bcrypt$1$2$3$4$5", "scrypt$only$three"])
def test_verify_password_rejects_malformed_hashes(encoded: str) -> None:
    assert verify_password("x", encoded) is False


def test_password_strength() -> None:
    assert validate_password_strength("short1A") is not None
    assert validate_password_strength("alllowercase123") is not None
    assert validate_password_strength("NoDigitsHereAtAll") is not None
    assert validate_password_strength("GoodPassword42") is None


SECRET = b"s" * 32


def test_token_sign_and_verify() -> None:
    token = sign_token(user_id="u-1", role="admin", secret=SECRET, ttl_seconds=60)
    payload = verify_token(token, secret=SECRET)
    assert payload is not None and payload.user_id == "u-1" and payload.role == "admin"
    assert payload.expires_at >= int(time.time()) + 59


def test_token_expired_wrong_secret_and_malformed() -> None:
    assert verify_token(sign_token(user_id="u", role="user", secret=SECRET, ttl_seconds=-5), secret=SECRET) is None
    token = sign_token(user_id="u", role="user", secret=SECRET, ttl_seconds=60)
    assert verify_token(token, secret=b"other-secret") is None
    assert verify_token("no-dot", secret=SECRET) is None
    assert verify_token("", secret=SECRET) is None


def test_tampered_token_is_rejected() -> None:
    token = sign_token(user_id="u-1", role="user", secret=SECRET, ttl_seconds=60)
    body, signature = token.split(".")
    payload = json.loads(_unb64(body))
    payload["role"] = "admin"
    forged = _b64(json.dumps(payload, separators=(",", ":")).encode()) + "." + signature
    assert verify_token(forged, secret=SECRET) is None
    flipped = token[:-1] + ("A" if token[-1] != "A" else "B")
    assert verify_token(flipped, secret=SECRET) is None


def test_signing_secret_uses_configured_key() -> None:
    settings = make_settings(secret_key="k" * 40)
    assert signing_secret(settings) == b"k" * 40
    ephemeral = make_settings(secret_key=None)
    assert signing_secret(ephemeral) == signing_secret(ephemeral)  # stable within the process


# -- SSE --------------------------------------------------------------------------------------


def test_format_sse() -> None:
    frame = format_sse(event="token", data={"text": "baris 1\nbaris 2 – ü"})
    assert frame == 'event: token\ndata: {"text": "baris 1\\nbaris 2 – ü"}\n\n'
    with_id = format_sse(event="done", data={}, event_id="42")
    assert with_id == "id: 42\nevent: done\ndata: {}\n\n"


def test_format_sse_serialises_non_json_types() -> None:
    import uuid
    from datetime import date

    frame = format_sse(event="x", data={"id": uuid.UUID(int=1), "d": date(2026, 1, 2)})
    assert '"d": "2026-01-02"' in frame and "00000000-0000-0000-0000-000000000001" in frame


# -- OpenRouter client ------------------------------------------------------------------------


def sse_lines(*payloads: object) -> bytes:
    lines = [": OPENROUTER PROCESSING", ""]
    for payload in payloads:
        lines.append("data: " + (payload if isinstance(payload, str) else json.dumps(payload)))
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


def llm_client(handler, **overrides) -> OpenRouterClient:  # noqa: ANN001, ANN003
    settings = make_settings(openrouter_api_key="sk-test", openrouter_site_url="https://example.test", **overrides)
    return keyed_router(settings, httpx.MockTransport(handler))


async def test_stream_chat_parses_content_and_usage_only_chunk() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        seen["referer"] = request.headers.get("http-referer")
        body = sse_lines(
            {"model": "m", "choices": [{"delta": {"role": "assistant", "content": ""}}]},
            {"model": "m", "choices": [{"delta": {"content": "Halo"}}]},
            {"model": "m", "choices": [{"delta": {"content": " dunia"}, "finish_reason": "stop"}]},
            # usage accounting chunk: empty choices after finish_reason
            {"model": "m", "choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 2,
                                                    "total_tokens": 12, "cost": 0.0004}},
            "[DONE]",
            {"model": "m", "choices": [{"delta": {"content": "after done"}}]},
        )
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = llm_client(handler)
    chunks = [chunk async for chunk in client.stream_chat([ChatMessage(role="user", content="hi")], model="x/y")]
    assert "".join(chunk.content for chunk in chunks) == "Halo dunia"
    usage = [chunk.usage for chunk in chunks if chunk.usage]
    assert len(usage) == 1 and usage[0].total_tokens == 12 and usage[0].cost == pytest.approx(0.0004)
    assert chunks[-1].is_done is True
    assert seen["body"]["stream"] is True and seen["body"]["model"] == "x/y"
    assert seen["body"]["usage"] == {"include": True}
    assert seen["auth"] == "Bearer sk-test" and seen["referer"] == "https://example.test"


async def test_stream_chat_error_payload_and_http_errors() -> None:
    def error_payload(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sse_lines({"error": {"message": "overloaded"}}))

    with pytest.raises(LlmProviderError, match="stream error") as raised:
        [c async for c in llm_client(error_payload).stream_chat([ChatMessage(role="user", content="x")])]
    # The provider's own words stay in ``detail`` (logs, admin trace), never in the message.
    assert raised.value.detail == "overloaded" and "overloaded" not in str(raised.value)

    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    with pytest.raises(LlmAuthenticationError):
        [c async for c in llm_client(unauthorized).stream_chat([ChatMessage(role="user", content="x")])]

    def invalid_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"data: {not json\n\n")

    with pytest.raises(LlmProviderError, match="Invalid streaming JSON"):
        [c async for c in llm_client(invalid_json).stream_chat([ChatMessage(role="user", content="x")])]


async def test_complete_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.llm.openrouter as module

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["stream"] is False
        return httpx.Response(200, json={
            "model": "m", "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
        })

    response = await llm_client(handler).complete_chat([ChatMessage(role="user", content="x")], max_tokens=5)
    assert response.content == "ok" and response.usage.total_tokens == 4 and response.usage.cost is None

    def no_choices(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    with pytest.raises(LlmProviderError):
        await llm_client(no_choices).complete_chat([ChatMessage(role="user", content="x")])

    def server_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="bad gateway")

    with pytest.raises(LlmProviderError, match="502"):
        await llm_client(server_error).complete_chat([ChatMessage(role="user", content="x")])


async def test_missing_api_key_raises_before_any_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("no request expected")

    client = keyed_router(make_settings(openrouter_api_key=None), httpx.MockTransport(handler))
    assert client.is_configured is False
    with pytest.raises(LlmAuthenticationError):
        await client.complete_chat([ChatMessage(role="user", content="x")])


# -- embeddings -------------------------------------------------------------------------------


async def test_hashing_embedder_is_deterministic_and_normalised() -> None:
    embedder = HashingEmbedder(dimension=64)
    first = await embedder.embed_documents(["Bank wajib melapor", "PPN jasa digital"])
    second = await embedder.embed_documents(["Bank wajib melapor", "PPN jasa digital"])
    assert first == second
    assert all(len(vector) == 64 for vector in first)
    assert sum(value * value for value in first[0]) == pytest.approx(1.0)
    assert first[0] != first[1]
    assert embedder.model_key == "hashing:feature-hashing-v1:64"
    query = await embedder.embed_query("bank wajib melapor")
    assert query == first[0]  # case-insensitive tokens, no query prefix


def test_factory_builds_hashing_embedder() -> None:
    embedder = create_embedder(make_settings(embedding_provider="hashing", embedding_dimension=128))
    assert isinstance(embedder, HashingEmbedder) and embedder.dimension == 128
    with pytest.raises(ValueError):
        create_embedder(make_settings(embedding_provider="openai_compatible", embedding_base_url=None))


def openai_embedder(handler, **kwargs) -> OpenAICompatibleEmbedder:  # noqa: ANN001, ANN003
    values = {"provider": "openai_compatible", "base_url": "https://emb.test/v1/", "api_key": "key",
              "model": "m", "dimension": 3, "batch_size": 2, "query_prefix": "Q: ", "document_prefix": "D: "}
    values.update(kwargs)
    return OpenAICompatibleEmbedder(**values, transport=httpx.MockTransport(handler))


async def test_openai_compatible_batches_orders_and_prefixes() -> None:
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://emb.test/v1/embeddings"
        assert request.headers["authorization"] == "Bearer key"
        body = json.loads(request.content)
        requests.append(body)
        # respond out of order - the client must sort by index
        data = [{"index": i, "embedding": [float(len(text)), float(i), 1.0]} for i, text in enumerate(body["input"])]
        return httpx.Response(200, json={"data": list(reversed(data))})

    embedder = openai_embedder(handler, send_dimensions=True)
    vectors = await embedder.embed_documents(["a", "bb", "ccc"])
    assert [body["input"] for body in requests] == [["D: a", "D: bb"], ["D: ccc"]]
    assert requests[0]["dimensions"] == 3
    assert vectors == [[4.0, 0.0, 1.0], [5.0, 1.0, 1.0], [6.0, 0.0, 1.0]]
    await embedder.embed_query("x")
    assert requests[-1]["input"] == ["Q: x"]


async def test_openai_compatible_dimension_mismatch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1, 0.2]}]})

    with pytest.raises(EmbeddingError) as info:
        await openai_embedder(handler).embed_query("x")
    assert "dimension mismatch" in info.value.message
    assert info.value.stage == "embed" and "EMBEDDING_DIMENSION" in info.value.suggested_action


async def test_openai_compatible_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.embeddings.openai_compatible as module

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)

    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="nope")

    with pytest.raises(EmbeddingError, match="rejected the API key"):
        await openai_embedder(unauthorized).embed_query("x")

    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 2.0, 3.0]}]})

    assert await openai_embedder(flaky).embed_query("x") == [1.0, 2.0, 3.0]
    assert calls["n"] == 3

    def bad_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="bad model")

    with pytest.raises(EmbeddingError, match="HTTP 400"):
        await openai_embedder(bad_request).embed_query("x")

    def wrong_count(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": []})

    with pytest.raises(EmbeddingError, match="expected 'data'"):
        await openai_embedder(wrong_count).embed_query("x")

    with pytest.raises(EmbeddingError, match="No API key"):
        await openai_embedder(unauthorized, api_key=None).embed_query("x")


@pytest.mark.xfail(
    strict=True,
    reason="BUG auth/passwords.py:26-30 - verify_password only guards the split; a stored hash with a "
    "non-numeric cost or empty digest raises ValueError (int()/scrypt dklen=0) instead of returning "
    "False, turning a corrupted users.password_hash row into a 500 on /api/auth/login.",
)
@pytest.mark.parametrize("encoded", ["scrypt$abc$8$1$AAAA$AAAA", "scrypt$16384$8$1$AAAA$"])
def test_verify_password_never_raises_on_corrupted_hash(encoded: str) -> None:
    assert verify_password("x", encoded) is False
