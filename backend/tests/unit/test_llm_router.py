import json
import time
from types import SimpleNamespace

import httpx
import pytest

from backend.llm import anthropic_chat
from backend.llm.connections import Catalog, Endpoint
from backend.llm.crypto import decrypt_key, encrypt_key, key_cipher, key_hint
from backend.llm.discovery import discover_models
from backend.llm.exceptions import LlmAuthenticationError, UnknownModelError
from backend.llm.openrouter import OpenRouterClient
from backend.llm.providers import PROVIDERS, recommended_first, split_model_id
from backend.models.llm import ChatMessage
from backend.tests.conftest import make_settings

MESSAGES = [ChatMessage(role="system", content="rules"), ChatMessage(role="user", content="x")]

# -- keys, ids and model lists --------------------------------------------------------------------


def test_api_keys_are_encrypted_with_secret_key() -> None:
    cipher = key_cipher(make_settings())
    token = encrypt_key(cipher, "sk-secret-123456")
    assert "sk-secret" not in token and decrypt_key(cipher, token) == "sk-secret-123456"
    assert decrypt_key(key_cipher(make_settings(secret_key="another-secret-" + "y" * 32)), token) is None
    assert key_cipher(make_settings(secret_key=None)) is None and decrypt_key(None, token) is None
    assert key_hint("sk-secret-123456") == "…3456" and key_hint("short") == "…"


def test_model_ids_split_on_the_first_colon_only() -> None:
    assert split_model_id("openrouter:deepseek/deepseek-v4-flash:free") == ("openrouter", "deepseek/deepseek-v4-flash:free")
    assert split_model_id("gemini-3.6-flash") == (None, "gemini-3.6-flash")
    assert split_model_id("unknown:model") == (None, "unknown:model")


def test_listed_models_keep_chat_models_recommended_first() -> None:
    listing = ["text-embedding-3-large", "gpt-5-mini", "tts-1", "gpt-4o-realtime-preview", "o4-mini", "gpt-5", "whisper-1"]
    assert recommended_first(listing, PROVIDERS["openai"]) == ["gpt-5", "gpt-5-mini", "o4-mini"]
    gemini = ["gemini-embedding-2", "gemini-3.6-flash", "gemini-3.8-flash", "gemini-3.8-flash-tts", "imagen-4"]
    assert recommended_first(gemini, PROVIDERS["gemini"]) == ["gemini-3.8-flash", "gemini-3.6-flash"]


def test_catalog_resolves_and_chains_keys_then_fallbacks() -> None:
    first = Endpoint("openai", "https://a.test/v1", "k1", "c1", "OpenAI 1")
    second = Endpoint("openai", "https://a.test/v1", "k2", "c2", "OpenAI 2")
    deepseek = Endpoint("deepseek", "https://d.test", "k3", "c3", "DeepSeek")
    catalog = Catalog()
    catalog.add(first, ["gpt-5"])
    catalog.add(second, ["gpt-5", "gpt-5-mini"])
    catalog.add(deepseek, ["deepseek-chat"])
    catalog.fallback_models = ["deepseek:deepseek-chat"]
    assert [option.id for option in catalog.options] == ["openai:gpt-5", "openai:gpt-5-mini", "deepseek:deepseek-chat"]
    assert catalog.resolve("gpt-5-mini") == "openai:gpt-5-mini" and catalog.resolve("nope") is None
    assert [(endpoint.connection_id, model) for endpoint, model in catalog.chain("openai:gpt-5")] == [
        ("c1", "gpt-5"), ("c2", "gpt-5"), ("c3", "deepseek-chat"),
    ]


# -- routing across keys and providers ------------------------------------------------------------


def router_with(catalog: Catalog, handler, **overrides) -> OpenRouterClient:  # noqa: ANN001, ANN003
    client = OpenRouterClient(make_settings(**overrides), transport=httpx.MockTransport(handler))
    client._catalog, client._loaded_at = catalog, time.monotonic()
    return client


def rotation_catalog() -> Catalog:
    catalog = Catalog()
    catalog.add(Endpoint("openai", "https://api.openai.test/v1", "k1", "c1", "OpenAI 1"), ["gpt-5"])
    catalog.add(Endpoint("openai", "https://api.openai.test/v1", "k2", "c2", "OpenAI 2"), ["gpt-5"])
    catalog.add(Endpoint("deepseek", "https://api.deepseek.test", "k3", "c3", "DeepSeek"), ["deepseek-chat"])
    catalog.default_model = "openai:gpt-5"
    catalog.fallback_models = ["deepseek:deepseek-chat"]
    return catalog


async def test_exhausted_or_rejected_key_moves_to_the_next_key_and_provider() -> None:
    seen: list[tuple[str, dict]] = []
    answers = {"Bearer k1": 429, "Bearer k2": 401}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.headers["authorization"], json.loads(request.content)))
        status = answers.get(request.headers["authorization"])
        if status:
            return httpx.Response(status, json={"error": {"message": "no"}})
        return httpx.Response(200, json={"model": "deepseek-chat", "choices": [{"message": {"content": "ok"}}]})

    response = await router_with(rotation_catalog(), handler).complete_chat(MESSAGES, max_tokens=100, temperature=0.0)
    assert response.content == "ok" and response.model == "deepseek-chat"
    assert [auth for auth, _ in seen] == ["Bearer k1", "Bearer k2", "Bearer k3"]
    openai_body, deepseek_body = seen[0][1], seen[2][1]
    # OpenAI reasoning models: max_completion_tokens with thinking headroom, default temperature
    assert openai_body["max_completion_tokens"] == 100 + 4096 and "temperature" not in openai_body
    assert deepseek_body["max_tokens"] == 100 and deepseek_body["temperature"] == 0.0


async def test_stream_uses_stream_options_where_supported_and_bare_model_names() -> None:
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, content=b'data: {"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')

    chunks = [chunk async for chunk in router_with(rotation_catalog(), handler).stream_chat(MESSAGES, model="gpt-5")]
    assert "".join(chunk.content for chunk in chunks) == "hi" and chunks[0].model == "gpt-5"
    assert bodies[0]["model"] == "gpt-5" and bodies[0]["stream_options"] == {"include_usage": True}


async def test_unknown_or_missing_models() -> None:
    client = router_with(rotation_catalog(), lambda request: httpx.Response(500))
    assert await client.resolve_model(None) == "openai:gpt-5"
    assert await client.resolve_model("deepseek-chat") == "deepseek:deepseek-chat"
    with pytest.raises(UnknownModelError):
        await client.resolve_model("claude-opus-5")
    empty = router_with(Catalog(), lambda request: httpx.Response(500))
    assert empty.is_configured is False
    with pytest.raises(LlmAuthenticationError, match="Settings"):
        await empty.complete_chat(MESSAGES)


# -- Anthropic ------------------------------------------------------------------------------------


def test_anthropic_request_separates_system_and_merges_turns() -> None:
    messages = [
        ChatMessage(role="system", content="rules"),
        ChatMessage(role="assistant", content="earlier answer"),
        ChatMessage(role="user", content="q1"),
        ChatMessage(role="user", content="q2"),
    ]
    kwargs = anthropic_chat.request_kwargs("claude-sonnet-5", messages, 500)
    assert kwargs["system"] == "rules" and kwargs["max_tokens"] == 500
    assert [turn["role"] for turn in kwargs["messages"]] == ["user", "assistant", "user"]
    assert kwargs["messages"][-1]["content"] == "q1\n\nq2" and "extra_body" not in kwargs
    opus = anthropic_chat.request_kwargs("claude-opus-5", messages, 500)
    assert opus["extra_body"] == {"fallbacks": "default"}
    assert opus["extra_headers"] == {"anthropic-beta": "server-side-fallback-2026-07-01"}


class FakeStream:
    def __init__(self, texts: list[str], stop_reason: str = "end_turn") -> None:
        self.texts, self.stop_reason = texts, stop_reason

    async def __aenter__(self) -> "FakeStream":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def __aiter__(self):  # noqa: ANN204
        yield SimpleNamespace(type="message_start")
        for text in self.texts:
            yield SimpleNamespace(type="text", text=text)

    async def get_final_message(self):  # noqa: ANN201
        usage = SimpleNamespace(input_tokens=10, output_tokens=3)
        return SimpleNamespace(stop_reason=self.stop_reason, usage=usage, model="claude-sonnet-5")


async def test_anthropic_stream_and_refusal_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []
    streams = {"k-refuses": FakeStream([], stop_reason="refusal"), "k-ok": FakeStream(["Halo", " dunia"])}

    def client_for(api_key, base_url, **kwargs):  # noqa: ANN001, ANN003, ANN202
        def stream(**request):  # noqa: ANN003, ANN202
            calls.append({"key": api_key, **request})
            return streams[api_key]

        return SimpleNamespace(messages=SimpleNamespace(stream=stream))

    monkeypatch.setattr(anthropic_chat, "client_for", client_for)
    catalog = Catalog()
    catalog.add(Endpoint("anthropic", "https://api.anthropic.test", "k-refuses", "a1", "Claude 1"), ["claude-sonnet-5"])
    catalog.add(Endpoint("anthropic", "https://api.anthropic.test", "k-ok", "a2", "Claude 2"), ["claude-sonnet-5"])
    catalog.default_model = "anthropic:claude-sonnet-5"
    chunks = [chunk async for chunk in router_with(catalog, None).stream_chat(MESSAGES, max_tokens=200)]
    assert "".join(chunk.content for chunk in chunks) == "Halo dunia"
    assert chunks[-2].finish_reason == "end_turn" and chunks[-2].usage.total_tokens == 13 and chunks[-1].is_done
    assert [call["key"] for call in calls] == ["k-refuses", "k-ok"]
    assert calls[0]["max_tokens"] == 200 + 4096 and "temperature" not in calls[0] and calls[0]["system"] == "rules"


# -- discovery ------------------------------------------------------------------------------------


async def test_discovery_lists_chat_models_and_reports_key_problems() -> None:
    def listing(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/models") and request.headers["authorization"] == "Bearer key"
        return httpx.Response(200, json={"data": [{"id": "models/gemini-3.6-flash"}, {"id": "models/gemini-embedding-2"}]})

    result = await discover_models("gemini", "key", None, transport=httpx.MockTransport(listing))
    assert result.ok and result.status == "ok" and result.models == ["gemini-3.6-flash"]
    assert "gemini-3.6-flash" in result.recommended

    for status, body, expected in (
        (401, "{}", "invalid_key"),
        (400, '{"error": {"details": [{"reason": "API_KEY_INVALID"}]}}', "invalid_key"),
        (429, "{}", "quota"),
        (404, "{}", "unverified"),
        (500, "boom", "error"),
    ):
        transport = httpx.MockTransport(lambda request, s=status, b=body: httpx.Response(s, text=b))
        failed = await discover_models("deepseek", "key", None, transport=transport)
        assert not failed.ok and failed.status == expected and failed.models == []

    missing = await discover_models("custom", "key", None)
    assert missing.status == "error" and "base URL" in (missing.error or "")
