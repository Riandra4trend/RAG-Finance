"""OpenAI-compatible ``/embeddings`` client (OpenRouter, OpenAI, Together, vLLM, TEI, Ollama...)."""

import asyncio
import logging
import random

import httpx

from backend.embeddings.base import Embedder, EmbeddingError

logger = logging.getLogger(__name__)


class OpenAICompatibleEmbedder(Embedder):
    def __init__(
        self,
        *,
        provider: str,
        base_url: str,
        api_key: str | None,
        model: str,
        dimension: int,
        batch_size: int = 32,
        timeout_seconds: float = 60.0,
        send_dimensions: bool = False,
        query_prefix: str = "",
        document_prefix: str = "",
        extra_headers: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.dimension = dimension
        self.batch_size = max(1, batch_size)
        self.timeout_seconds = timeout_seconds
        self.send_dimensions = send_dimensions
        self.query_prefix = query_prefix
        self.document_prefix = document_prefix
        self.extra_headers = extra_headers or {}
        self._transport = transport

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        if not self.api_key:
            raise EmbeddingError(
                f"No API key configured for the '{self.provider}' embedding provider.",
                suggested_action="Set EMBEDDING_API_KEY (or OPENROUTER_API_KEY for provider=openrouter).",
            )
        vectors: list[list[float]] = []
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout_seconds), transport=self._transport
        ) as client:
            for start in range(0, len(texts), self.batch_size):
                vectors.extend(await self._embed_batch(client, texts[start : start + self.batch_size]))
        return vectors

    async def _embed_batch(self, client: httpx.AsyncClient, batch: list[str]) -> list[list[float]]:
        payload: dict[str, object] = {"model": self.model, "input": batch}
        if self.send_dimensions:
            payload["dimensions"] = self.dimension
        headers = {"Authorization": f"Bearer {self.api_key}", **self.extra_headers}
        last_error = ""
        for attempt in range(1, 5):
            try:
                response = await client.post(f"{self.base_url}/embeddings", json=payload, headers=headers)
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code == 200:
                    return self._parse(response.json(), len(batch))
                if response.status_code in {401, 403}:
                    raise EmbeddingError(
                        f"The embedding provider rejected the API key (HTTP {response.status_code}).",
                        suggested_action="Check EMBEDDING_API_KEY / OPENROUTER_API_KEY and model access.",
                    )
                last_error = f"HTTP {response.status_code}: {response.text[:300]}"
                if response.status_code not in {408, 409, 429, 500, 502, 503, 504}:
                    break
            await asyncio.sleep(min(20.0, 2**attempt + random.uniform(0, 1)))
        raise EmbeddingError(f"Embedding request failed: {last_error}")

    @staticmethod
    def _parse(payload: dict, expected: int) -> list[list[float]]:
        data = payload.get("data")
        if not isinstance(data, list) or len(data) != expected:
            raise EmbeddingError("Embedding response did not contain the expected 'data' array.")
        ordered = sorted(data, key=lambda item: item.get("index", 0))
        return [list(map(float, item["embedding"])) for item in ordered]
