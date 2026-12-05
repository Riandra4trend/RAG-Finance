"""The LLM router: chat completions (streaming and non-streaming) over every configured provider.

Models come only from the API keys added in Settings (backend/llm/connections.py); keys in
.env are not used for chat. A request walks a chain of
attempts - every key of the requested model in priority order, then every key of each fallback
model - moving on when a key is rejected, out of quota, overloaded or silent. A stream that has
already produced text is never retried.
"""

import asyncio
import json
import logging
import random
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Any

import httpx

from backend.config.settings import Settings, get_settings
from backend.core import messages as messages_text
from backend.db.session import Database
from backend.llm import anthropic_chat
from backend.llm.connections import (
    Catalog,
    Endpoint,
    ModelOption,
    build_catalog,
    record_status,
)
from backend.llm.exceptions import (
    AttemptFailed,
    LlmAuthenticationError,
    LlmError,
    LlmNotConfiguredError,
    LlmProviderError,
    UnknownModelError,
)
from backend.llm.providers import PROVIDERS, split_model_id
from backend.models.llm import ChatMessage, LlmResponse, LlmStreamChunk, LlmUsage

logger = logging.getLogger(__name__)

# Rate limits and overload ("model is experiencing high demand") are usually brief.
RETRYABLE_STATUS = {429, 500, 502, 503, 504, 529}
AUTH_STATUS = {401, 403}
RETRY_ATTEMPTS = 4
# With more than one attempt in the chain, an overloaded endpoint gets this many attempts
# before the next one is tried; a quota or key error moves on at once.
FALLBACK_AFTER_ATTEMPTS = 2
# Keys added in Settings are re-read at most this often (and at once after a change there).
CATALOG_TTL_SECONDS = 30.0
# What a provider said (response body, transport error) is logged up to this length.
DETAIL_LOG_CHARS = 500
STEP_RETRY, STEP_FALLBACK, STEP_STOP = "retry", "fallback", "stop"


class OpenRouterClient:
    """Routes chat requests to the configured LLM providers (see the module docstring)."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        database: Database | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._database = database
        self._transport = transport
        self._catalog: Catalog | None = None
        self._loaded_at = 0.0

    # -- catalog ----------------------------------------------------------------------------

    @property
    def is_configured(self) -> bool:
        return self._catalog is not None and bool(self._catalog.endpoints)

    async def catalog(self) -> Catalog:
        if self._catalog is None or time.monotonic() - self._loaded_at > CATALOG_TTL_SECONDS:
            try:
                catalog = await build_catalog(self.settings, self._database)
            except Exception:  # the database is down: no keys until it is back
                logger.warning("llm_catalog_unavailable", exc_info=True)
                catalog = await build_catalog(self.settings, None)
            self._catalog, self._loaded_at = catalog, time.monotonic()
        return self._catalog

    def invalidate(self) -> None:
        """Reload the catalog on next use (after keys or preferences changed in Settings).

        The stale catalog still answers ``is_configured`` until then."""
        self._loaded_at = float("-inf")

    async def model_options(self) -> list[ModelOption]:
        return list((await self.catalog()).options)

    async def default_model(self) -> str | None:
        return (await self.catalog()).default_model

    async def resolve_model(self, requested: str | None) -> str | None:
        """The qualified id of a selectable model (or the default); UnknownModelError otherwise."""
        catalog = await self.catalog()
        if not requested:
            return catalog.default_model
        resolved = catalog.resolve(requested)
        if resolved is None:
            raise UnknownModelError(messages_text.MODEL_NOT_ENABLED.format(model=requested))
        return resolved

    async def _chain(self, model: str | None) -> list[tuple[Endpoint, str]]:
        catalog = await self.catalog()
        requested = model or catalog.default_model
        if not catalog.endpoints or not requested:
            raise LlmNotConfiguredError(messages_text.LLM_NO_KEY)
        resolved = catalog.resolve(requested)
        if resolved is not None:
            return catalog.chain(resolved)
        # A model that is not offered in the picker (e.g. SUMMARIZER_MODEL): its provider's keys
        # (the default model's provider for a bare name), then the fallback models.
        provider, name = split_model_id(requested)
        if provider is None and catalog.default_model:
            provider = split_model_id(catalog.default_model)[0]
        endpoints = next(
            (catalog.endpoints[option.id] for option in catalog.options if option.provider == provider), []
        )
        attempts = [(endpoint, name) for endpoint in endpoints]
        for fallback in catalog.fallback_models:
            attempts.extend(
                (endpoint, split_model_id(fallback)[1]) for endpoint in catalog.endpoints.get(fallback, [])
            )
        if not attempts:
            raise UnknownModelError(messages_text.MODEL_NOT_ENABLED.format(model=requested))
        return attempts

    # -- chat ---------------------------------------------------------------------------------

    async def complete_chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> LlmResponse:
        if not messages:
            raise ValueError(messages_text.LLM_MESSAGES_REQUIRED)
        chain = await self._chain(model)
        for index, (endpoint, name) in enumerate(chain):
            has_next = index < len(chain) - 1
            for attempt in range(1, RETRY_ATTEMPTS + 1):
                logger.debug(
                    "llm_request_started",
                    extra={"model": name, "provider": endpoint.provider, "stream": False, "message_count": len(messages)},
                )
                try:
                    if PROVIDERS[endpoint.provider].protocol == "anthropic":
                        response = await anthropic_chat.complete(
                            self._anthropic_client(endpoint, streaming=False), name, messages,
                            max_tokens=self._output_limit(endpoint, max_tokens),
                        )
                    else:
                        response = await self._openai_complete(
                            endpoint, name, messages, temperature, max_tokens, response_format
                        )
                except AttemptFailed as failure:
                    await self._note_failure(endpoint, failure)
                    step = self._next_step(failure.status, attempt, has_next_model=has_next)
                    self._log_attempt_failure(endpoint, name, failure, step, attempt)
                    if step == STEP_RETRY:
                        await self._wait_before_retry(attempt, failure.status)
                        continue
                    if step == STEP_FALLBACK:
                        self._log_fallback(endpoint, name, chain[index + 1], failure.status)
                        break
                    raise failure.error from None
                logger.info(
                    "llm_request_completed",
                    extra={
                        "model": response.model,
                        "provider": endpoint.provider,
                        "finish_reason": response.finish_reason,
                        "usage": response.usage.model_dump() if response.usage else None,
                    },
                )
                return response
        raise LlmProviderError(messages_text.LLM_NO_ENDPOINT)  # pragma: no cover - the last step raises

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        model: str | None = None,
    ) -> AsyncIterator[LlmStreamChunk]:
        if not messages:
            raise ValueError(messages_text.LLM_MESSAGES_REQUIRED)
        chain = await self._chain(model)
        # Retried (or moved on) only before the first chunk: an error status, a dropped
        # connection, a model that sends nothing within LLM_FIRST_TOKEN_TIMEOUT_SECONDS, or a
        # stream that ends without a word. A stream that already produced text is not.
        for index, (endpoint, name) in enumerate(chain):
            has_next = index < len(chain) - 1
            for attempt in range(1, RETRY_ATTEMPTS + 1):
                logger.debug(
                    "llm_stream_started",
                    extra={"model": name, "provider": endpoint.provider, "stream": True, "message_count": len(messages)},
                )
                try:
                    if PROVIDERS[endpoint.provider].protocol == "anthropic":
                        chunks = anthropic_chat.stream(
                            self._anthropic_client(endpoint, streaming=True), name, messages,
                            max_tokens=self._output_limit(endpoint, max_tokens),
                            first_token_timeout=self.settings.llm_first_token_timeout_seconds or None,
                        )
                    else:
                        chunks = self._openai_stream(endpoint, name, messages, temperature, max_tokens)
                    async with aclosing(chunks):
                        async for chunk in chunks:
                            yield chunk
                except AttemptFailed as failure:
                    await self._note_failure(endpoint, failure)
                    step = self._next_step(failure.status, attempt, has_next_model=has_next)
                    self._log_attempt_failure(endpoint, name, failure, step, attempt)
                    if step == STEP_RETRY:
                        await self._wait_before_retry(attempt, failure.status)
                        continue
                    if step == STEP_FALLBACK:
                        self._log_fallback(endpoint, name, chain[index + 1], failure.status)
                        break
                    raise failure.error from None
                return

    # -- OpenAI-compatible providers --------------------------------------------------------

    async def _openai_complete(
        self,
        endpoint: Endpoint,
        model: str,
        messages: list[ChatMessage],
        temperature: float | None,
        max_tokens: int | None,
        response_format: dict[str, Any] | None,
    ) -> LlmResponse:
        payload = self._build_payload(endpoint, model, messages, stream=False, temperature=temperature, max_tokens=max_tokens)
        if response_format:
            payload["response_format"] = response_format
        async with httpx.AsyncClient(
            headers=self._headers(endpoint),
            timeout=httpx.Timeout(self.settings.request_timeout_seconds),
            transport=self._transport,
        ) as client:
            try:
                response = await client.post(f"{endpoint.base_url}/chat/completions", json=payload)
            except httpx.HTTPError as exc:  # no answer (timeout, dropped connection)
                error = LlmProviderError(
                    messages_text.LLM_UNREACHABLE.format(provider=self._name(endpoint), error_type=type(exc).__name__),
                    detail=str(exc),
                )
                raise AttemptFailed(None, error) from exc
        if response.status_code >= 400:
            raise AttemptFailed(self._status(response), self._provider_error(endpoint, response))
        data = response.json()
        choice = self._first_choice(data)
        if choice is None:
            raise LlmProviderError(messages_text.LLM_NO_CHOICES.format(provider=self._name(endpoint)))
        message = choice.get("message") or {}
        return LlmResponse(
            content=message.get("content") or "",
            model=data.get("model", model),
            finish_reason=choice.get("finish_reason"),
            usage=self._parse_usage(data.get("usage")),
        )

    async def _openai_stream(
        self,
        endpoint: Endpoint,
        model: str,
        messages: list[ChatMessage],
        temperature: float | None,
        max_tokens: int | None,
    ) -> AsyncIterator[LlmStreamChunk]:
        payload = self._build_payload(endpoint, model, messages, stream=True, temperature=temperature, max_tokens=max_tokens)
        timeout = httpx.Timeout(
            connect=20.0,
            read=self.settings.llm_stream_idle_timeout_seconds,
            write=30.0,
            pool=20.0,
        )
        first_token_timeout = self.settings.llm_first_token_timeout_seconds or None
        # Logged at the end: tells an early stop by the model ("length", "content_filter", no
        # finish_reason at all) apart from a usage-parsing problem.
        finish_reason: str | None = None
        saw_done = False
        raw_usage: Any = None
        yielded = False
        async with httpx.AsyncClient(headers=self._headers(endpoint), timeout=timeout, transport=self._transport) as client:
            try:
                async with client.stream("POST", f"{endpoint.base_url}/chat/completions", json=payload) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        status = self._status(response)
                        error = self._provider_error(endpoint, response)
                        if status not in RETRYABLE_STATUS and status not in AUTH_STATUS:
                            raise error
                        raise AttemptFailed(status, error)
                    lines = response.aiter_lines()
                    waiting = True
                    while True:
                        try:
                            if waiting and first_token_timeout:
                                line = await asyncio.wait_for(anext(lines), first_token_timeout)
                            else:
                                line = await anext(lines)
                        except StopAsyncIteration:
                            break
                        waiting = False
                        chunk = self._parse_stream_line(endpoint, line)
                        if chunk is None:
                            continue
                        chunk.model = chunk.model or model
                        finish_reason = chunk.finish_reason or finish_reason
                        if chunk.raw and chunk.raw.get("usage") is not None:
                            raw_usage = chunk.raw["usage"]
                        yielded = True
                        yield chunk
                        if chunk.is_done:
                            saw_done = True
                            break
            except (httpx.HTTPError, asyncio.TimeoutError) as exc:
                provider, detail = self._name(endpoint), str(exc) or None
                if yielded:
                    raise LlmProviderError(
                        messages_text.LLM_STREAM_INTERRUPTED.format(provider=provider, error_type=type(exc).__name__),
                        detail=detail,
                    ) from exc
                reason = type(exc).__name__ if detail else messages_text.LLM_NO_OUTPUT_IN_TIME
                error = LlmProviderError(
                    messages_text.LLM_NO_ANSWER.format(provider=provider, reason=reason), detail=detail
                )
                raise AttemptFailed(None, error) from exc
        if finish_reason is None and not saw_done:
            # An overloaded model sometimes closes the stream mid-answer: never pass that
            # off as a complete answer.
            error = LlmProviderError(messages_text.LLM_STREAM_INCOMPLETE.format(provider=self._name(endpoint)))
            if not yielded:
                raise AttemptFailed(None, error)
            raise error
        logger.info(
            "llm_stream_completed",
            extra={"model": model, "provider": endpoint.provider, "finish_reason": finish_reason, "usage": raw_usage},
        )

    def _build_payload(
        self,
        endpoint: Endpoint,
        model: str,
        messages: list[ChatMessage],
        *,
        stream: bool,
        temperature: float | None,
        max_tokens: int | None,
    ) -> dict[str, Any]:
        spec = PROVIDERS[endpoint.provider]
        payload: dict[str, Any] = {
            "model": model,
            "messages": [message.model_dump() for message in messages],
            spec.max_tokens_field: self._output_limit(endpoint, max_tokens),
            "stream": stream,
        }
        if spec.send_temperature:
            payload["temperature"] = self.settings.llm_temperature if temperature is None else temperature
        if endpoint.provider == "gemini" and self.settings.gemini_reasoning_effort:
            # Google recommends the default temperature for Gemini 3+ (lower values can loop).
            payload["reasoning_effort"] = self.settings.gemini_reasoning_effort
        if stream and spec.stream_usage:
            payload["stream_options"] = {"include_usage": True}
        if endpoint.provider == "openrouter":
            # OpenRouter usage accounting: token counts and cost in the final chunk.
            payload["usage"] = {"include": True}
        return payload

    def _output_limit(self, endpoint: Endpoint, max_tokens: int | None) -> int:
        limit = max_tokens or self.settings.llm_max_output_tokens
        if PROVIDERS[endpoint.provider].thinking_headroom:
            limit += self.settings.gemini_thinking_tokens  # thinking tokens count toward the limit
        return limit

    def _headers(self, endpoint: Endpoint) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {endpoint.api_key}", "Content-Type": "application/json"}
        if endpoint.provider == "openrouter":
            if self.settings.openrouter_site_url:
                headers["HTTP-Referer"] = self.settings.openrouter_site_url
            if self.settings.openrouter_app_name:
                headers["X-Title"] = self.settings.openrouter_app_name
        return headers

    def _anthropic_client(self, endpoint: Endpoint, *, streaming: bool) -> Any:
        read = self.settings.llm_stream_idle_timeout_seconds if streaming else self.settings.request_timeout_seconds
        return anthropic_chat.client_for(
            endpoint.api_key, endpoint.base_url, read_timeout=read, request_timeout=self.settings.request_timeout_seconds
        )

    def _parse_stream_line(self, endpoint: Endpoint, line: str) -> LlmStreamChunk | None:
        # SSE comments (": OPENROUTER PROCESSING") and blank keep-alives are ignored.
        if not line or not line.startswith("data:"):
            return None
        data = line.removeprefix("data:").strip()
        if not data:
            return None
        if data == "[DONE]":
            return LlmStreamChunk(is_done=True)
        try:
            payload = json.loads(data)
        except json.JSONDecodeError as exc:
            raise LlmProviderError(
                messages_text.LLM_INVALID_STREAM_JSON.format(provider=self._name(endpoint)), detail=data[:200]
            ) from exc
        if isinstance(payload, dict) and payload.get("error"):
            error = payload["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise LlmProviderError(messages_text.LLM_STREAM_ERROR.format(provider=self._name(endpoint)), detail=message)

        usage = self._parse_usage(payload.get("usage"))
        choice = self._first_choice(payload)
        # The usage chunk arrives after finish_reason and may carry no choices at all,
        # so the stream is only finished at [DONE].
        if choice is None:
            return LlmStreamChunk(model=payload.get("model"), usage=usage, raw=payload)
        delta = choice.get("delta") or {}
        return LlmStreamChunk(
            content=delta.get("content") or "",
            model=payload.get("model"),
            finish_reason=choice.get("finish_reason"),
            usage=usage,
            raw=payload,
        )

    @staticmethod
    def _first_choice(payload: dict[str, Any]) -> dict[str, Any] | None:
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            return None
        choice = choices[0]
        return choice if isinstance(choice, dict) else None

    @staticmethod
    def _parse_usage(usage: Any) -> LlmUsage | None:
        if not isinstance(usage, dict):
            return None
        cost = usage.get("cost")
        return LlmUsage(
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            total_tokens=usage.get("total_tokens"),
            cost=float(cost) if isinstance(cost, (int, float)) else None,
        )

    # -- errors, retries and fallbacks ------------------------------------------------------

    @staticmethod
    def _status(response: httpx.Response) -> int:
        # Gemini answers an invalid key with HTTP 400 API_KEY_INVALID.
        if response.status_code == 400 and "API_KEY_INVALID" in response.text:
            return 401
        return response.status_code

    def _name(self, endpoint: Endpoint) -> str:
        return PROVIDERS[endpoint.provider].label

    def _provider_error(self, endpoint: Endpoint, response: httpx.Response) -> LlmError:
        # The provider's body stays in ``detail`` (logs, admin trace): it never reaches a chat user.
        text = response.text[:1000]
        provider, status = self._name(endpoint), response.status_code
        if self._status(response) in AUTH_STATUS:
            return LlmAuthenticationError(
                messages_text.LLM_KEY_REJECTED.format(provider=provider, status=status, connection=endpoint.label),
                detail=text,
            )
        return LlmProviderError(messages_text.LLM_HTTP_ERROR.format(provider=provider, status=status), detail=text)

    @staticmethod
    def _next_step(status_code: int | None, attempt: int, *, has_next_model: bool) -> str:
        """After a failed attempt: 'retry' it, 'fallback' to the next attempt, or 'stop'.

        ``None`` means no answer at all (timeout, dropped connection): like a quota or key
        error it moves on at once, and the last attempt gets one more try.
        """
        if status_code in AUTH_STATUS:
            return STEP_FALLBACK if has_next_model else STEP_STOP
        if status_code is None:
            if has_next_model:
                return STEP_FALLBACK
            return STEP_RETRY if attempt < FALLBACK_AFTER_ATTEMPTS else STEP_STOP
        if status_code not in RETRYABLE_STATUS:
            return STEP_STOP
        if has_next_model and (status_code == 429 or attempt >= FALLBACK_AFTER_ATTEMPTS):
            return STEP_FALLBACK
        return STEP_RETRY if attempt < RETRY_ATTEMPTS else STEP_STOP

    async def _note_failure(self, endpoint: Endpoint, failure: AttemptFailed) -> None:
        """Show a rejected or exhausted key on the Settings page."""
        if self._database is None or failure.status not in {*AUTH_STATUS, 429}:
            return
        status = "invalid_key" if failure.status in AUTH_STATUS else "quota"
        try:
            await record_status(self._database, endpoint.connection_id, status, str(failure.error)[:500])
        except Exception:
            logger.warning("llm_status_not_recorded", exc_info=True)

    @staticmethod
    def _log_attempt_failure(endpoint: Endpoint, model: str, failure: AttemptFailed, step: str, attempt: int) -> None:
        detail = getattr(failure.error, "detail", None)
        logger.warning(
            "llm_attempt_failed",
            extra={
                "provider": endpoint.provider,
                "model": model,
                "connection": endpoint.label,
                "status_code": failure.status,
                "attempt": attempt,
                "next_step": step,
                "error": str(failure.error),
                "detail": detail[:DETAIL_LOG_CHARS] if detail else None,
            },
        )

    def _log_fallback(
        self, endpoint: Endpoint, model: str, fallback: tuple[Endpoint, str], status_code: int | None
    ) -> None:
        logger.warning(
            "llm_model_fallback",
            extra={
                "provider": endpoint.provider,
                "model": model,
                "connection": endpoint.label,
                "fallback_provider": fallback[0].provider,
                "fallback": fallback[1],
                "fallback_connection": fallback[0].label,
                "status_code": status_code,
            },
        )

    async def _wait_before_retry(self, attempt: int, status_code: int | None) -> None:
        delay = 2 ** (attempt - 1) + random.uniform(0, 0.5)
        logger.debug(
            "llm_request_retry",
            extra={"status_code": status_code, "attempt": attempt, "delay_seconds": delay},
        )
        await asyncio.sleep(delay)


LlmRouter = OpenRouterClient
