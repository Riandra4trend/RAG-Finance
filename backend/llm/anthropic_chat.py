"""Anthropic (Claude) chat through the official SDK's Messages API.

The router (backend/llm/openrouter.py) owns retries and fallbacks, so the SDK's own retries
are off. Claude models reject ``temperature`` on current generations, take the system prompt
as a separate field and count thinking tokens toward ``max_tokens``.
"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import anthropic

from backend.core import messages as messages_text
from backend.llm.exceptions import AttemptFailed, LlmAuthenticationError, LlmProviderError
from backend.models.llm import ChatMessage, LlmResponse, LlmStreamChunk, LlmUsage

# Opus 5 / Fable 5 classifiers can decline a request: the API then re-runs it on the model
# Anthropic recommends for that refusal category instead of returning the refusal.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_FALLBACK_MODELS = ("claude-opus-5", "claude-fable-5")
PROVIDER_LABEL = "Anthropic"
_AUTH_STATUS = frozenset({401, 403})


def client_for(api_key: str, base_url: str | None, *, read_timeout: float, request_timeout: float) -> Any:
    return anthropic.AsyncAnthropic(
        api_key=api_key,
        base_url=base_url or None,
        max_retries=0,
        timeout=anthropic.Timeout(connect=20.0, read=read_timeout, write=30.0, pool=request_timeout),
    )


def request_kwargs(model: str, messages: list[ChatMessage], max_tokens: int) -> dict[str, Any]:
    """Messages API arguments: system text apart, alternating turns that start with the user."""
    system = "\n\n".join(message.content for message in messages if message.role == "system")
    turns: list[dict[str, str]] = []
    for message in messages:
        if message.role == "system":
            continue
        role = "assistant" if message.role == "assistant" else "user"
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += "\n\n" + message.content
        else:
            turns.append({"role": role, "content": message.content})
    if not turns or turns[0]["role"] != "user":
        turns.insert(0, {"role": "user", "content": "(Percakapan sebelumnya.)"})
    kwargs: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "messages": turns}
    if system:
        kwargs["system"] = system
    if model.startswith(_FALLBACK_MODELS):
        kwargs["extra_headers"] = {"anthropic-beta": _FALLBACK_BETA}
        kwargs["extra_body"] = {"fallbacks": "default"}
    return kwargs


def status_of(exc: Exception) -> int | None:
    """The HTTP status of an SDK error; None when the API gave no answer."""
    if isinstance(exc, anthropic.APIStatusError):
        return exc.status_code
    return None


def _attempt_failed(exc: Exception) -> AttemptFailed:
    """The router's view of an SDK error: an LlmError whose message names the status only; the
    SDK's text (it may quote the provider's body) stays in ``detail``."""
    status = status_of(exc)
    detail = str(exc)[:1000] or None
    if status is None and isinstance(exc, asyncio.TimeoutError):
        reason = messages_text.LLM_NO_OUTPUT_IN_TIME
        message = messages_text.LLM_NO_ANSWER.format(provider=PROVIDER_LABEL, reason=reason)
        return AttemptFailed(None, LlmProviderError(message, detail=detail))
    if status is None:
        message = messages_text.LLM_UNREACHABLE.format(provider=PROVIDER_LABEL, error_type=type(exc).__name__)
        return AttemptFailed(None, LlmProviderError(message, detail=detail))
    message = messages_text.LLM_HTTP_ERROR.format(provider=PROVIDER_LABEL, status=status)
    error_class = LlmAuthenticationError if status in _AUTH_STATUS else LlmProviderError
    return AttemptFailed(status, error_class(message, detail=detail))


def _usage(message: Any) -> LlmUsage | None:
    usage = getattr(message, "usage", None)
    if usage is None:
        return None
    prompt, completion = usage.input_tokens, usage.output_tokens
    return LlmUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=(prompt or 0) + (completion or 0))


async def stream(
    client: Any, model: str, messages: list[ChatMessage], *, max_tokens: int, first_token_timeout: float | None
) -> AsyncIterator[LlmStreamChunk]:
    """Text deltas, then a final chunk with usage and the stop reason.

    Raises AttemptFailed while nothing has been produced (bad status, no answer, a refusal
    before any text) and LlmProviderError once text has been streamed.
    """
    produced = False
    try:
        async with client.messages.stream(**request_kwargs(model, messages, max_tokens)) as events:
            iterator = events.__aiter__()
            waiting = True
            while True:
                try:
                    if waiting and first_token_timeout:
                        event = await asyncio.wait_for(anext(iterator), first_token_timeout)
                    else:
                        event = await anext(iterator)
                except StopAsyncIteration:
                    break
                waiting = False
                if event.type == "text" and event.text:
                    produced = True
                    yield LlmStreamChunk(content=event.text, model=model)
            final = await events.get_final_message()
    except (anthropic.APIError, asyncio.TimeoutError) as exc:
        if produced:
            raise LlmProviderError(
                messages_text.LLM_STREAM_INTERRUPTED.format(provider=PROVIDER_LABEL, error_type=type(exc).__name__),
                detail=str(exc) or None,
            ) from exc
        raise _attempt_failed(exc) from exc
    if final.stop_reason == "refusal":
        error = LlmProviderError(messages_text.LLM_DECLINED.format(model=model))
        if not produced:
            raise AttemptFailed(None, error)
        raise error
    yield LlmStreamChunk(model=final.model or model, finish_reason=final.stop_reason, usage=_usage(final))
    yield LlmStreamChunk(is_done=True)


async def complete(client: Any, model: str, messages: list[ChatMessage], *, max_tokens: int) -> LlmResponse:
    try:
        message = await client.messages.create(**request_kwargs(model, messages, max_tokens))
    except anthropic.APIError as exc:
        raise _attempt_failed(exc) from exc
    if message.stop_reason == "refusal":
        raise AttemptFailed(None, LlmProviderError(messages_text.LLM_DECLINED.format(model=model)))
    text = "".join(block.text for block in message.content if getattr(block, "type", None) == "text")
    return LlmResponse(content=text, model=message.model or model, finish_reason=message.stop_reason, usage=_usage(message))


async def list_models(client: Any) -> list[str]:
    return [model.id async for model in client.models.list()]
