"""Local embedding providers.

* ``FastEmbedEmbedder`` runs ONNX models locally (``pip install fastembed``), e.g.
  ``intfloat/multilingual-e5-large`` - no API cost, data never leaves the server.
* ``HashingEmbedder`` is a deterministic, dependency-free lexical embedder intended for
  tests and offline development only. It is not a semantic model.
"""

import asyncio
import hashlib
import math
import re

from backend.embeddings.base import Embedder, EmbeddingError


class FastEmbedEmbedder(Embedder):
    provider = "fastembed"

    def __init__(self, *, model: str, dimension: int, batch_size: int, query_prefix: str = "",
                 document_prefix: str = "") -> None:
        self.model = model
        self.dimension = dimension
        self.batch_size = batch_size
        self.query_prefix = query_prefix
        self.document_prefix = document_prefix
        self._model = None

    def _load(self):  # type: ignore[no-untyped-def]
        if self._model is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as exc:
                raise EmbeddingError(
                    "fastembed is not installed.",
                    suggested_action="pip install -r backend/requirements-local-ml.txt",
                ) from exc
            self._model = TextEmbedding(model_name=self.model)
        return self._model

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        def run() -> list[list[float]]:
            model = self._load()
            return [list(map(float, vector)) for vector in model.embed(texts, batch_size=self.batch_size)]

        return await asyncio.to_thread(run)


_TOKEN = re.compile(r"[a-z0-9]+")


class HashingEmbedder(Embedder):
    provider = "hashing"

    def __init__(self, *, dimension: int = 384) -> None:
        self.model = "feature-hashing-v1"
        self.dimension = dimension

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        tokens = _TOKEN.findall(text.lower())
        features = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:])]
        for feature in features:
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "little") % self.dimension
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / norm for value in vector]
