"""Local embedding providers.

* ``FastEmbedEmbedder`` runs ONNX models locally on the CPU (``pip install -r
  backend/requirements-local-ml.txt``), e.g. ``Xenova/multilingual-e5-small`` (int8) - no API
  cost or quota, data never leaves the server.
* ``HashingEmbedder`` is a deterministic, dependency-free lexical embedder intended for
  tests and offline development only. It is not a semantic model.

A local model is loaded once per process and shared by every embedder of that model. Its
inference is serialised process-wide: concurrent ingestion workers queue instead of
oversubscribing the CPU, and a waiting chat query is served before waiting document
batches, so it waits at most for the one batch that is running (``EMBEDDING_BATCH_SIZE``).
"""

import asyncio
import hashlib
import logging
import math
import os
import re
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from backend.embeddings.base import Embedder, EmbeddingError

logger = logging.getLogger(__name__)

# Prefixes a model was trained with, used when EMBEDDING_QUERY_PREFIX /
# EMBEDDING_DOCUMENT_PREFIX are not set. fastembed does not add them itself.
FASTEMBED_PREFIXES: dict[str, tuple[str, str]] = {
    "intfloat/multilingual-e5-large": ("query: ", "passage: "),
    "xenova/multilingual-e5-small": ("query: ", "passage: "),
}

# ONNX exports fastembed does not ship, registered on first use:
# name -> (Hugging Face repo, ONNX file, dimension, pooling). The int8 multilingual-e5-small
# embeds about 9 passages/s on an 8-core laptop CPU, 11x faster than multilingual-e5-large,
# with the same hit@5 on this corpus's labelled questions.
CUSTOM_FASTEMBED_MODELS: dict[str, tuple[str, str, int, str]] = {
    "xenova/multilingual-e5-small": ("Xenova/multilingual-e5-small", "onnx/model_quantized.onnx", 384, "MEAN"),
}

# (model name, cache dir, threads, dimension) -> an object with ``embed(texts, batch_size=...)``
ModelFactory = Callable[[str, str | None, int, int], Any]


def load_fastembed_model(model: str, cache_dir: str | None, threads: int, dimension: int) -> Any:
    """Load (downloading on first use into ``cache_dir``) a fastembed ``TextEmbedding``."""
    # huggingface_hub 1.x keeps downloads in a cache-wide blob store sharded by hash, so a
    # model.onnx and its model.onnx_data (e5-large) resolve to different directories, which
    # onnxruntime rejects ("External data path escapes model directory"). Per-model blobs
    # keep them together. Read when huggingface_hub is first imported (the image sets it too).
    os.environ.setdefault("HF_HUB_DISABLE_SHARED_BLOBS", "1")
    try:
        from fastembed import TextEmbedding
    except ImportError as exc:
        raise EmbeddingError(
            "fastembed is not installed.",
            suggested_action="pip install -r backend/requirements-local-ml.txt (the Docker image includes it).",
        ) from exc
    described = {str(item["model"]).lower(): item for item in TextEmbedding.list_supported_models()}
    custom = CUSTOM_FASTEMBED_MODELS.get(model.lower())
    if custom is not None and model.lower() not in described:  # registering twice raises
        from fastembed.common.model_description import ModelSource, PoolingType

        repo, model_file, dim, pooling = custom
        TextEmbedding.add_custom_model(
            model=model, pooling=PoolingType[pooling], normalization=True, sources=ModelSource(hf=repo),
            dim=dim, model_file=model_file,
        )
        described[model.lower()] = {"model": model, "dim": dim}
    info = described.get(model.lower())
    if info is None:
        raise EmbeddingError(
            f"fastembed does not support the embedding model '{model}'.",
            suggested_action="Set EMBEDDING_MODEL to a model of fastembed's TextEmbedding.list_supported_models(), "
            "e.g. Xenova/multilingual-e5-small.",
        )
    if info.get("dim") and int(info["dim"]) != dimension:  # checked before a download of several GB
        raise EmbeddingError(
            f"Embedding dimension mismatch: model '{model}' returns {info['dim']} dimensions but "
            f"EMBEDDING_DIMENSION={dimension}.",
            suggested_action=f"Set EMBEDDING_DIMENSION={info['dim']}.",
        )
    try:
        return TextEmbedding(model_name=model, cache_dir=cache_dir, threads=threads or None)
    except Exception as exc:
        size = f" (about {info['size_in_GB']} GB)" if info.get("size_in_GB") else ""
        raise EmbeddingError(
            f"The local embedding model '{model}' could not be loaded: {type(exc).__name__}: {exc}",
            suggested_action=f"The first start downloads the model{size} from Hugging Face into "
            f"EMBEDDING_CACHE_DIR ({cache_dir or 'fastembed default'}): check internet access, free disk "
            "space and that the directory is writable.",
        ) from exc


class InferenceGate:
    """One inference at a time; waiting queries are served before waiting document batches.

    Each class is served in arrival order, so document batches never starve each other and
    a query waits at most for the batch that is running. The gate is bound to one event
    loop (tests and ``asyncio.run`` callers start new ones).
    """

    def __init__(self) -> None:
        self._busy = False
        self._waiting: tuple[deque[asyncio.Future[None]], deque[asyncio.Future[None]]] = (deque(), deque())
        self._loop: asyncio.AbstractEventLoop | None = None

    @asynccontextmanager
    async def turn(self, *, query: bool) -> AsyncIterator[None]:
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._loop, self._busy, self._waiting = loop, False, (deque(), deque())
        if self._busy:
            waiter: asyncio.Future[None] = loop.create_future()
            self._waiting[0 if query else 1].append(waiter)
            try:
                await waiter
            except asyncio.CancelledError:
                if not waiter.cancelled():  # the turn had already been handed to this task
                    self._release()
                raise
        else:
            self._busy = True
        try:
            yield
        finally:
            self._release()

    def _release(self) -> None:
        for queue in self._waiting:
            while queue:
                waiter = queue.popleft()
                if not waiter.done():  # skip waiters that were cancelled
                    waiter.set_result(None)  # hand the turn over; the gate stays busy
                    return
        self._busy = False


class LocalModelRuntime:
    """A local model shared by every embedder of it in the process.

    ``lock`` guards loading and inference, so even an inference orphaned by a cancelled
    task (the thread keeps running) never overlaps the next one.
    """

    def __init__(self, *, model: str, cache_dir: str | None, threads: int, dimension: int,
                 factory: ModelFactory) -> None:
        self.model_name = model
        self.cache_dir = cache_dir
        self.threads = threads
        self.dimension = dimension
        self.factory = factory
        self.lock = threading.Lock()
        self.gate = InferenceGate()
        self.model: Any = None
        self.error: EmbeddingError | None = None  # the last failed load
        self._loader: threading.Thread | None = None
        self._loader_lock = threading.Lock()

    def load(self) -> Any:
        with self.lock:
            return self._load_locked()

    def embed(self, texts: list[str], batch_size: int) -> list[list[float]]:
        with self.lock:
            model = self._load_locked()
            try:
                return [list(map(float, vector)) for vector in model.embed(texts, batch_size=batch_size)]
            except Exception as exc:
                raise EmbeddingError(
                    f"Local embedding with '{self.model_name}' failed: {type(exc).__name__}: {exc}"
                ) from exc

    def start_loading(self) -> threading.Thread:
        """Load in a daemon thread (never delays shutdown); no-op while a load is running."""
        with self._loader_lock:
            if self._loader is None or not self._loader.is_alive():
                self._loader = threading.Thread(target=self._load_quietly, name="embedding-model-load", daemon=True)
                self._loader.start()
            return self._loader

    def _load_quietly(self) -> None:
        started = time.perf_counter()
        try:
            self.load()
        except EmbeddingError as exc:
            logger.warning(
                "embedding_model_unavailable",
                extra={"model": self.model_name, "error": exc.message, "suggested_action": exc.suggested_action},
            )
        else:
            logger.info(
                "embedding_model_ready",
                extra={"model": self.model_name, "seconds": round(time.perf_counter() - started, 1)},
            )

    def _load_locked(self) -> Any:
        if self.model is None:
            try:
                model = self.factory(self.model_name, self.cache_dir, self.threads, self.dimension)
            except EmbeddingError as exc:
                self.error = exc
                raise
            except Exception as exc:
                self.error = EmbeddingError(
                    f"The local embedding model '{self.model_name}' could not be loaded: {type(exc).__name__}: {exc}"
                )
                raise self.error from exc
            self.model, self.error = model, None
        return self.model


_RUNTIMES: dict[tuple[str, ModelFactory], LocalModelRuntime] = {}
_RUNTIMES_LOCK = threading.Lock()


def shared_runtime(*, model: str, cache_dir: str | None, threads: int, dimension: int,
                   factory: ModelFactory) -> LocalModelRuntime:
    """The process-wide runtime of ``model`` (settings of the first embedder win)."""
    with _RUNTIMES_LOCK:
        runtime = _RUNTIMES.get((model, factory))
        if runtime is None:
            runtime = _RUNTIMES[(model, factory)] = LocalModelRuntime(
                model=model, cache_dir=cache_dir, threads=threads, dimension=dimension, factory=factory
            )
        return runtime


class FastEmbedEmbedder(Embedder):
    provider = "fastembed"

    def __init__(
        self,
        *,
        model: str,
        dimension: int,
        batch_size: int,
        query_prefix: str = "",
        document_prefix: str = "",
        threads: int = 0,
        cache_dir: str | None = None,
        query_max_wait_seconds: float = 10.0,
        model_factory: ModelFactory = load_fastembed_model,
    ) -> None:
        self.model = model
        self.dimension = dimension
        self.batch_size = max(1, batch_size)
        # Applied here exactly once: fastembed's ``embed`` adds no prefix of its own.
        self.query_prefix = query_prefix
        self.document_prefix = document_prefix
        self.query_max_wait_seconds = query_max_wait_seconds
        self._runtime = shared_runtime(
            model=model, cache_dir=cache_dir, threads=threads, dimension=dimension, factory=model_factory
        )

    @property
    def model_key(self) -> str:
        """Stored vectors depend on the document prefix, so a prefixed index has a key of its
        own ("...:384:p<hash>"); an unprefixed index keeps the plain key it was built under.
        Changing the prefix then shows as a model change that needs a re-index."""
        key = super().model_key
        if self.document_prefix:
            key += ":p" + hashlib.sha1(self.document_prefix.encode()).hexdigest()[:8]
        return key

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors = await self._run([f"{self.document_prefix}{text}" for text in texts], query=False)
        self._validate(vectors, len(texts))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        runtime = self._runtime
        if runtime.model is None:
            # Loading (or downloading) the model can take minutes: chat does not wait longer
            # than query_max_wait_seconds and answers from keyword search instead.
            loader = runtime.start_loading()
            await asyncio.to_thread(loader.join, self.query_max_wait_seconds)
            if runtime.model is None:
                if not loader.is_alive() and runtime.error is not None:
                    raise runtime.error
                raise EmbeddingError(
                    f"The local embedding model '{self.model}' is still loading.",
                    suggested_action="Wait until the model is loaded (the first start downloads it); "
                    "keyword search is used meanwhile.",
                )
        vectors = await self._run([f"{self.query_prefix}{text}"], query=True)
        self._validate(vectors, 1)
        return vectors[0]

    def warm_up(self) -> threading.Thread:
        """Load the model in the background now, so the first question does not wait for it."""
        return self._runtime.start_loading()

    def ensure_loaded(self) -> None:
        """Load the model now, blocking, and raise its load error (for batch tools such as the
        evaluation, whose queries must not fall back to keyword search while it loads)."""
        self._runtime.load()

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        return await self._run(texts, query=False)

    async def _run(self, texts: list[str], *, query: bool) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            async with self._runtime.gate.turn(query=query):
                vectors.extend(await asyncio.to_thread(self._runtime.embed, batch, self.batch_size))
        return vectors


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
        features = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:], strict=False)]
        for feature in features:
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "little") % self.dimension
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / norm for value in vector]
