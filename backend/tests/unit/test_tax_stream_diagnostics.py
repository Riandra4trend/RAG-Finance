"""The streaming LLM client logs why a stream ended (early stop vs. usage parsing)."""

import json
import logging

import httpx
import pytest

from backend.llm.openrouter import OpenRouterClient
from backend.models.llm import ChatMessage
from backend.tests.conftest import make_settings


def sse(*payloads: object) -> bytes:
    lines: list[str] = []
    for payload in payloads:
        lines += ["data: " + (payload if isinstance(payload, str) else json.dumps(payload)), ""]
    return ("\n".join(lines) + "\n").encode()


async def test_stream_completion_logs_finish_reason_and_raw_usage(caplog: pytest.LogCaptureFixture) -> None:
    usage = {"prompt_tokens": 0, "completion_tokens": 13, "total_tokens": 13}

    def handler(request: httpx.Request) -> httpx.Response:
        body = sse(
            {"model": "m", "choices": [{"delta": {"content": "Saya belum menemukan dasar hukum"}}]},
            {"model": "m", "choices": [{"delta": {"content": ""}, "finish_reason": "length"}]},
            {"model": "m", "choices": [], "usage": usage},
            "[DONE]",
        )
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = OpenRouterClient(make_settings(gemini_api_key="g-test"), transport=httpx.MockTransport(handler))
    with caplog.at_level(logging.INFO, logger="backend.llm.openrouter"):
        chunks = [chunk async for chunk in client.stream_chat([ChatMessage(role="user", content="hi")])]
    assert chunks[-1].is_done
    record = next(record for record in caplog.records if record.getMessage() == "openrouter_stream_completed")
    assert record.finish_reason == "length"  # type: ignore[attr-defined]
    assert record.usage == usage  # type: ignore[attr-defined]
