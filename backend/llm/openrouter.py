import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from backend.config.settings import Settings, get_settings
from backend.llm.exceptions import LlmAuthenticationError, LlmProviderError
from backend.models.llm import ChatMessage, LlmResponse, LlmStreamChunk, LlmUsage

logger = logging.getLogger(__name__)


class OpenRouterClient:
    """OpenRouter chat-completions client (streaming and non-streaming)."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.base_url = str(self.settings.openrouter_base_url).rstrip("/")
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return self.settings.openrouter_api_key is not None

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
            try:
                response = await client.post(f"{self.base_url}/chat/completions", json=payload)
            except httpx.HTTPError as exc:
                raise LlmProviderError(f"Could not reach OpenRouter: {exc}") from exc

        if response.status_code >= 400:
            self._raise_provider_error(response)

        data = response.json()
        choice = self._first_choice(data)
        if choice is None:
            raise LlmProviderError("OpenRouter response did not include choices.")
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
        async with httpx.AsyncClient(
            headers=self._headers(), timeout=timeout, transport=self._transport
        ) as client:
            try:
                async with client.stream(
                    "POST", f"{self.base_url}/chat/completions", json=payload
                ) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        self._raise_provider_error(response)
                    async for line in response.aiter_lines():
                        chunk = self._parse_stream_line(line)
                        if chunk is None:
                            continue
                        yield chunk
                        if chunk.is_done:
                            break
            except httpx.HTTPError as exc:
                raise LlmProviderError(f"OpenRouter stream interrupted: {exc}") from exc

        logger.info("openrouter_stream_completed", extra={"model": payload["model"]})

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
        return {
            "model": model or self.settings.openrouter_model,
            "messages": [message.model_dump() for message in messages],
            "temperature": self.settings.llm_temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.settings.llm_max_output_tokens,
            "stream": stream,
            # OpenRouter usage accounting: token counts and cost in the final chunk.
            "usage": {"include": True},
        }

    def _headers(self) -> dict[str, str]:
        if not self.settings.openrouter_api_key:
            raise LlmAuthenticationError(
                "Missing OPENROUTER_API_KEY. Set it in .env before calling OpenRouter."
            )
        headers = {
            "Authorization": f"Bearer {self.settings.openrouter_api_key.get_secret_value()}",
            "Content-Type": "application/json",
        }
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
            raise LlmProviderError(f"Invalid streaming JSON from OpenRouter: {data[:200]}") from exc
        if isinstance(payload, dict) and payload.get("error"):
            error = payload["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise LlmProviderError(f"OpenRouter stream error: {message}")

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
        if response.status_code in {401, 403}:
            raise LlmAuthenticationError(
                f"OpenRouter returned HTTP {response.status_code}. "
                "Check OPENROUTER_API_KEY and model access."
            )
        raise LlmProviderError(f"OpenRouter returned HTTP {response.status_code}: {text}")
