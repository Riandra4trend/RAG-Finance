"""Embedding provider interface.

The model identity (``provider:model:dimension``) is stored with every vector, so the
system can tell when the configured model changed and which chunks need re-embedding.
"""

from abc import ABC, abstractmethod

from backend.core.errors import ProcessingError


class EmbeddingError(ProcessingError):
    code = "embedding_failed"

    def __init__(self, message: str, **kwargs: object) -> None:
        kwargs.setdefault("stage", "embed")
        super().__init__(message, **kwargs)  # type: ignore[arg-type]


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
