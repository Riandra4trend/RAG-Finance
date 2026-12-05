import asyncio
import json
import logging
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.config.settings import get_settings
from backend.core import error_codes as codes
from backend.core import messages
from backend.core.app import create_app
from backend.core.error_mapping import map_exception
from backend.core.errors import AppError, NotFoundError
from backend.llm.exceptions import LlmAuthenticationError, LlmNotConfiguredError, LlmProviderError
from backend.logging.context import bind_request_id, reset_request_id
from backend.models.llm import ChatMessage
from backend.rag import service as rag_service
from backend.rag.service import ChatEvent
from backend.tests.conftest import keyed_router, make_settings
from backend.tests.unit.test_answer_policy import ScriptedLLM, build, run
from backend.utils.sse import SSE_KEEP_ALIVE, with_keep_alive

PROVIDER_BODY = "upstream exploded, key sk-or-v1-" + "b" * 32


class BrokenLLM(ScriptedLLM):
    async def stream_chat(self, messages, *, model=None, temperature=None, max_tokens=None):  # noqa: ANN001, ANN201
        self.stream_calls.append(list(messages))
        raise LlmAuthenticationError("OpenRouter returned HTTP 401.", detail=PROVIDER_BODY)
        yield


def test_mapping_never_exposes_text_and_hints_settings_only_to_admins() -> None:
    error = LlmProviderError("Gemini returned HTTP 503.", detail=PROVIDER_BODY)
    user, admin = map_exception(error), map_exception(error, is_admin=True)
    assert user.status_code == 502 and user.code == codes.LLM_UNAVAILABLE and user.message == messages.LLM_UNAVAILABLE
    assert user.payload["suggested_action"] == messages.LLM_UNAVAILABLE_USER_ACTION
    assert admin.payload["suggested_action"] == messages.LLM_UNAVAILABLE_ADMIN_ACTION
    assert "Settings" not in json.dumps(user.payload) and "503" not in json.dumps(user.payload)
    missing = map_exception(LlmNotConfiguredError(messages.LLM_NO_KEY))
    assert missing.code == codes.LLM_NOT_CONFIGURED and "Settings" not in json.dumps(missing.payload)
    crash = map_exception(KeyError("secret column"))
    assert crash.status_code == 500 and crash.code == codes.INTERNAL_ERROR and "secret" not in json.dumps(crash.payload)
    conflict = map_exception(AppError("Taken.", code=codes.CONFLICT, status_code=409))
    assert conflict.status_code == 409 and conflict.payload == {"code": codes.CONFLICT, "message": "Taken."}


async def test_provider_body_stays_in_detail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text=PROVIDER_BODY)

    client = keyed_router(make_settings(gemini_api_key="g-test"), httpx.MockTransport(handler))
    with pytest.raises(LlmProviderError) as raised:
        await client.complete_chat([ChatMessage(role="user", content="x")])
    assert str(raised.value) == "Google Gemini returned HTTP 400." and raised.value.detail == PROVIDER_BODY


async def test_llm_failure_event_is_fixed_and_the_admin_trace_keeps_the_cause(monkeypatch: pytest.MonkeyPatch) -> None:
    rag, _, _ = build(monkeypatch, fallback=False, sufficient=True, llm=BrokenLLM(answers=[]))
    saved: list[dict[str, Any]] = []

    async def persist_failure(*args: Any, **kwargs: Any) -> None:
        saved.append({"message": args[7], **kwargs})

    rag._persist_failure = persist_failure  # type: ignore[method-assign]
    token = bind_request_id("req-chat-1")
    try:
        events = await run(rag)
    finally:
        reset_request_id(token)
    error = events[-1]
    assert error.event == rag_service.CHAT_EVENT_ERROR and error.status_code == 502
    assert error.data["code"] == codes.LLM_UNAVAILABLE and error.data["request_id"] == "req-chat-1"
    assert error.data["suggested_action"] == messages.LLM_UNAVAILABLE_USER_ACTION
    assert "exploded" not in json.dumps(error.data) and "API key" not in json.dumps(error.data)
    assert saved[0]["message"] == messages.LLM_UNAVAILABLE
    assert "exploded" in saved[0]["detail"] and "sk-or-v1-" not in saved[0]["detail"]


async def test_setup_failure_ends_the_stream_with_an_event(monkeypatch: pytest.MonkeyPatch) -> None:
    rag, _, _ = build(monkeypatch, fallback=False, sufficient=True, llm=ScriptedLLM(answers=[["x"]]))

    async def database_down(session: Any, **kwargs: Any) -> None:
        raise ConnectionRefusedError("postgresql://rag:hunter2@db")

    monkeypatch.setattr(rag_service.conversation_store, "create_conversation", database_down)
    [event] = await run(rag)
    assert event.event == rag_service.CHAT_EVENT_ERROR and event.data["code"] == codes.INTERNAL_ERROR
    assert "hunter2" not in json.dumps(event.data)
    with pytest.raises(AppError):
        await run(rag, domain="crypto")


class StreamingRag:
    def __init__(self, failure: Exception) -> None:
        self.failure = failure

    async def resolve_model(self, requested: str | None) -> str | None:
        return requested

    async def stream(self, chat_input: Any, *, user_id: Any, is_admin: bool = False) -> AsyncIterator[ChatEvent]:
        yield ChatEvent("conversation", {"conversation_id": "c-1"})
        raise self.failure


@pytest.mark.usefixtures("logging_state")
@pytest.mark.parametrize(
    ("failure", "code"), [(RuntimeError("db"), codes.INTERNAL_ERROR), (NotFoundError("x"), codes.NOT_FOUND)]
)
async def test_sse_route_turns_any_exception_into_an_error_event(
    caplog: pytest.LogCaptureFixture, failure: Exception, code: str
) -> None:
    settings = make_settings()
    app = create_app(settings, container=SimpleNamespace())
    app.state.container = SimpleNamespace(settings=settings, rag=StreamingRag(failure))
    app.dependency_overrides[get_settings] = lambda: settings
    logging.getLogger().addHandler(caplog.handler)
    caplog.set_level(logging.INFO)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.post("/api/chat/stream", json={"message": "Apa itu PPN?", "domain": "tax"})
    assert response.status_code == 200 and "event: conversation" in response.text
    data = json.loads(response.text.split("event: error\ndata: ", 1)[1].split("\n", 1)[0])
    assert data["code"] == code and data["request_id"] == response.headers["x-request-id"]
    completed = next(record for record in caplog.records if record.getMessage() == "chat_stream_completed")
    assert completed.status == "failed" and completed.error_code == code  # type: ignore[attr-defined]


async def test_keep_alive_fills_silence_and_keeps_order() -> None:
    async def slow() -> AsyncIterator[str]:
        yield "a"
        await asyncio.sleep(0.05)
        yield "b"

    items = [item async for item in with_keep_alive(slow(), 0.01)]
    assert items[0] == "a" and items[-1] == "b" and SSE_KEEP_ALIVE in items
