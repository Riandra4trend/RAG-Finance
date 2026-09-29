import asyncio
import json
import logging
import random
from collections.abc import AsyncIterator
from typing import Any

import httpx

from backend.config.settings import Settings, get_settings
from backend.llm.exceptions import LlmAuthenticationError, LlmProviderError
from backend.models.llm import ChatMessage, LlmResponse, LlmStreamChunk, LlmUsage

logger = logging.getLogger(__name__)

# Rate limits and overload ("model is experiencing high demand") are usually brief.
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
RETRY_ATTEMPTS = 4
# With LLM_FALLBACK_MODELS, an overloaded model gets this many attempts before the next model
# is tried; a quota error (429) moves on at once, since every model has its own quota.
FALLBACK_AFTER_ATTEMPTS = 2


class OpenRouterClient:
    """Chat-completions client (streaming and non-streaming) for OpenRouter, or for
    Gemini's OpenAI-compatible endpoint when only ``GEMINI_API_KEY`` is set."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.provider = self.settings.llm_provider
        self.provider_name = "Gemini" if self.provider == "gemini" else "OpenRouter"
        self.base_url = str(self.settings.llm_base_url).rstrip("/")
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return self.settings.llm_api_key is not None

    async def complete_chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> LlmResponse:
        payload = self._build_payload(
            messages,
            stream=False,
            temperature=temperature,
            max_tokens=max_tokens,
            model=model,
        )
        if response_format:
            payload["response_format"] = response_format
        logger.info(
            "openrouter_request_started",
            extra={"model": payload["model"], "stream": False, "message_count": len(messages)},
        )
        async with httpx.AsyncClient(
            headers=self._headers(),
            timeout=httpx.Timeout(self.settings.request_timeout_seconds),
            transport=self._transport,
        ) as client:
            models = self._model_chain(payload["model"])
            for index, current in enumerate(models):
                payload["model"] = current
                step = "stop"
                for attempt in range(1, RETRY_ATTEMPTS + 1):
                    try:
                        response = await client.post(f"{self.base_url}/chat/completions", json=payload)
                    except httpx.HTTPError as exc:
                        raise LlmProviderError(f"Could not reach {self.provider_name}: {exc}") from exc
                    step = self._next_step(response.status_code, attempt, has_next_model=index < len(models) - 1)
                    if step != "retry":
                        break
                    await self._wait_before_retry(attempt, response.status_code)
                if step != "fallback":
                    break
                self._log_fallback(current, models[index + 1], response.status_code)

        if response.status_code >= 400:
            self._raise_provider_error(response)

        data = response.json()
        choice = self._first_choice(data)
        if choice is None:
            raise LlmProviderError(f"{self.provider_name} response did not include choices.")
        message = choice.get("message") or {}
        usage = self._parse_usage(data.get("usage"))
        logger.info(
            "openrouter_request_completed",
            extra={
                "model": data.get("model", payload["model"]),
                "finish_reason": choice.get("finish_reason"),
                "usage": usage.model_dump() if usage else None,
            },
        )
        return LlmResponse(
            content=message.get("content") or "",
            model=data.get("model", payload["model"]),
            finish_reason=choice.get("finish_reason"),
            usage=usage,
        )

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        model: str | None = None,
    ) -> AsyncIterator[LlmStreamChunk]:
        payload = self._build_payload(
            messages,
            stream=True,
            temperature=temperature,
            max_tokens=max_tokens,
            model=model,
        )
        logger.info(
            "openrouter_stream_started",
            extra={"model": payload["model"], "stream": True, "message_count": len(messages)},
        )
        timeout = httpx.Timeout(
            connect=20.0,
            read=self.settings.llm_stream_idle_timeout_seconds,
            write=30.0,
            pool=20.0,
        )
        # Logged at the end: tells an early stop by the model ("length", "content_filter", no
        # finish_reason at all) apart from a usage-parsing problem.
        finish_reason: str | None = None
        saw_done = False
        raw_usage: Any = None
        async with httpx.AsyncClient(
            headers=self._headers(), timeout=timeout, transport=self._transport
        ) as client:
            try:
                # Retried (or moved to a fallback model) only before the first chunk; a stream
                # that already produced text is not.
                models = self._model_chain(payload["model"])
                streamed = False
                for index, current in enumerate(models):
                    payload["model"] = current
                    for attempt in range(1, RETRY_ATTEMPTS + 1):
                        async with client.stream(
                            "POST", f"{self.base_url}/chat/completions", json=payload
                        ) as response:
                            if response.status_code >= 400:
                                await response.aread()
                                step = self._next_step(
                                    response.status_code, attempt, has_next_model=index < len(models) - 1
                                )
                                if step == "retry":
                                    await self._wait_before_retry(attempt, response.status_code)
                                    continue
                                if step == "fallback":
                                    self._log_fallback(current, models[index + 1], response.status_code)
                                    break
                                self._raise_provider_error(response)
                            async for line in response.aiter_lines():
                                chunk = self._parse_stream_line(line)
                                if chunk is None:
                                    continue
                                chunk.model = chunk.model or current
                                finish_reason = chunk.finish_reason or finish_reason
                                if chunk.raw and chunk.raw.get("usage") is not None:
                                    raw_usage = chunk.raw["usage"]
                                yield chunk
                                if chunk.is_done:
                                    saw_done = True
                                    break
                            streamed = True
                            break
                    if streamed:
                        break
            except httpx.HTTPError as exc:
                raise LlmProviderError(f"{self.provider_name} stream interrupted: {exc}") from exc
        if finish_reason is None and not saw_done:
            # An overloaded model sometimes closes the stream mid-answer: never pass that
            # off as a complete answer.
            raise LlmProviderError(f"{self.provider_name} stream ended before the answer was complete.")

        logger.info(
            "openrouter_stream_completed",
            extra={"model": payload["model"], "finish_reason": finish_reason, "usage": raw_usage},
        )

    def _model_chain(self, model: str) -> list[str]:
        """The requested model, then LLM_FALLBACK_MODELS in order (without repeats)."""
        return list(dict.fromkeys([model, *self.settings.llm_fallback_models]))

    @staticmethod
    def _next_step(status_code: int, attempt: int, *, has_next_model: bool) -> str:
        """After a response: 'retry' the same model, 'fallback' to the next one, or 'stop'."""
        if status_code not in RETRYABLE_STATUS:
            return "stop"
        if has_next_model and (status_code == 429 or attempt >= FALLBACK_AFTER_ATTEMPTS):
            return "fallback"
        return "retry" if attempt < RETRY_ATTEMPTS else "stop"

    def _log_fallback(self, model: str, fallback: str, status_code: int) -> None:
        logger.warning(
            "llm_model_fallback",
            extra={"provider": self.provider, "model": model, "fallback": fallback, "status_code": status_code},
        )

    async def _wait_before_retry(self, attempt: int, status_code: int) -> None:
        delay = 2 ** (attempt - 1) + random.uniform(0, 0.5)
        logger.warning(
            "llm_request_retry",
            extra={"provider": self.provider, "status_code": status_code, "attempt": attempt, "delay_seconds": delay},
        )
        await asyncio.sleep(delay)

    def _build_payload(
        self,
        messages: list[ChatMessage],
        *,
        stream: bool,
        temperature: float | None,
        max_tokens: int | None,
        model: str | None,
    ) -> dict[str, Any]:
        if not messages:
            raise ValueError("At least one chat message is required.")
        payload: dict[str, Any] = {
            "model": model or self.settings.llm_default_model,
            "messages": [message.model_dump() for message in messages],
            "max_tokens": max_tokens or self.settings.llm_max_output_tokens,
            "stream": stream,
        }
        if self.provider == "gemini":
            # Google recommends the default temperature for Gemini 3+ (lower values can loop),
            # and thinking tokens are part of the output budget.
            payload["max_tokens"] += self.settings.gemini_thinking_tokens
            if self.settings.gemini_reasoning_effort:
                payload["reasoning_effort"] = self.settings.gemini_reasoning_effort
            if stream:
                payload["stream_options"] = {"include_usage": True}
        else:
            payload["temperature"] = self.settings.llm_temperature if temperature is None else temperature
            # OpenRouter usage accounting: token counts and cost in the final chunk.
            payload["usage"] = {"include": True}
        return payload

    def _headers(self) -> dict[str, str]:
        api_key = self.settings.llm_api_key
        if not api_key:
            raise LlmAuthenticationError(
                "Missing LLM API key. Set GEMINI_API_KEY or OPENROUTER_API_KEY in .env."
            )
        headers = {
            "Authorization": f"Bearer {api_key.get_secret_value()}",
            "Content-Type": "application/json",
        }
        if self.provider == "openrouter":
            if self.settings.openrouter_site_url:
                headers["HTTP-Referer"] = self.settings.openrouter_site_url
            if self.settings.openrouter_app_name:
                headers["X-Title"] = self.settings.openrouter_app_name
        return headers

    def _parse_stream_line(self, line: str) -> LlmStreamChunk | None:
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
            raise LlmProviderError(f"Invalid streaming JSON from {self.provider_name}: {data[:200]}") from exc
        if isinstance(payload, dict) and payload.get("error"):
            error = payload["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise LlmProviderError(f"{self.provider_name} stream error: {message}")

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

    def _raise_provider_error(self, response: httpx.Response) -> None:
        text = response.text[:1000]
        # Gemini answers an invalid key with HTTP 400 API_KEY_INVALID.
        if response.status_code in {401, 403} or "API_KEY_INVALID" in text:
            key_name = "GEMINI_API_KEY" if self.provider == "gemini" else "OPENROUTER_API_KEY"
            raise LlmAuthenticationError(
                f"{self.provider_name} returned HTTP {response.status_code}. "
                f"Check {key_name} and model access."
            )
        raise LlmProviderError(f"{self.provider_name} returned HTTP {response.status_code}: {text}")
