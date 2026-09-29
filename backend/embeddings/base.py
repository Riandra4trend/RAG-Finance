"""Embedding provider interface.

The model identity (``provider:model:dimension``) is stored with every vector, so the
system can tell when the configured model changed and which chunks need re-embedding.
"""

from abc import ABC, abstractmethod
from datetime import datetime

from backend.core.errors import ProcessingError


class EmbeddingError(ProcessingError):
    code = "embedding_failed"

    def __init__(self, message: str, **kwargs: object) -> None:
        kwargs.setdefault("stage", "embed")
        super().__init__(message, **kwargs)  # type: ignore[arg-type]


class EmbeddingQuotaExhausted(EmbeddingError):
    """The provider's quota is used up: stop embedding and keep documents pending.

    ``details`` carries ``retry_at`` (ISO time the quota resets, ``None`` when unknown),
    ``quota_ids``, ``quota_metrics`` and the full ``provider_error``.
    """

    code = "embedding_quota_exhausted"


class Embedder(ABC):
    provider: str
    model: str
    dimension: int
    query_prefix: str = ""
    document_prefix: str = ""

    @property
    def model_key(self) -> str:
        return f"{self.provider}:{self.model}:{self.dimension}"

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors = await self._embed([f"{self.document_prefix}{text}" for text in texts])
        self._validate(vectors, len(texts))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        vectors = await self._embed([f"{self.query_prefix}{text}"])
        self._validate(vectors, 1)
        return vectors[0]

    def document_batches(self, texts: list[str]) -> list[list[str]]:
        """Split document texts into the groups sent per provider request, in order, so
        callers can save the vectors of every request as soon as it succeeds."""
        size = max(1, int(getattr(self, "batch_size", 64)))
        return [texts[start : start + size] for start in range(0, len(texts), size)]

    def unavailable_until(self) -> datetime | None:
        """When the provider's quota is known to be exhausted: the time it resets."""
        return None

    @abstractmethod
    async def _embed(self, texts: list[str]) -> list[list[float]]:
        """Embed already-prefixed texts, preserving order."""

    def _validate(self, vectors: list[list[float]], expected: int) -> None:
        if len(vectors) != expected:
            raise EmbeddingError(f"Embedding provider returned {len(vectors)} vectors for {expected} inputs.")
        for vector in vectors:
            if len(vector) != self.dimension:
                raise EmbeddingError(
                    f"Embedding dimension mismatch: model '{self.model}' returned {len(vector)} "
                    f"dimensions but EMBEDDING_DIMENSION={self.dimension}.",
                    suggested_action="Set EMBEDDING_DIMENSION to the model's output size.",
                )
