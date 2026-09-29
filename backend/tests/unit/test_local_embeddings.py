import asyncio
import sys
import threading
import time
import types
from types import SimpleNamespace

import pytest

from backend.core.app import _warm_up_embeddings
from backend.embeddings import EmbeddingError, create_embedder
from backend.embeddings import local
from backend.embeddings.local import FastEmbedEmbedder, InferenceGate, load_fastembed_model
from backend.tests.conftest import make_settings


@pytest.fixture(autouse=True)
def fresh_runtimes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local, "_RUNTIMES", {})


class FakeModel:
    """Stands in for fastembed's ``TextEmbedding``: records batches and overlapping calls."""

    def __init__(self, *, dimension: int = 3, delay: float = 0.0, block_first: bool = False) -> None:
        self.dimension = dimension
        self.delay = delay
        self.calls: list[list[str]] = []
        self.batch_sizes: list[int] = []
        self.active = self.max_active = 0
        self.started = threading.Event()
        self.release = threading.Event()
        self._block = block_first
        self._lock = threading.Lock()

    def embed(self, texts: list[str], batch_size: int = 256):  # noqa: ANN201
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.calls.append(list(texts))
            self.batch_sizes.append(batch_size)
            block, self._block = self._block, False
        self.started.set()
        try:
            if block:
                self.release.wait(5)
            time.sleep(self.delay)
            for text in texts:
                yield [float(len(text)), 1.0, 0.5][: self.dimension]
        finally:
            with self._lock:
                self.active -= 1


def embedder_for(model: FakeModel, **kwargs) -> FastEmbedEmbedder:  # noqa: ANN003
    values = {"model": "test/e5", "dimension": 3, "batch_size": 2, "query_prefix": "query: ",
              "document_prefix": "passage: ", "model_factory": lambda *args: model}
    values.update(kwargs)
    return FastEmbedEmbedder(**values)


async def test_prefixes_are_applied_once_and_documents_are_batched() -> None:
    model = FakeModel()
    embedder = embedder_for(model)
    vectors = await embedder.embed_documents(["a", "bb", "ccc"])
    assert model.calls == [["passage: a", "passage: bb"], ["passage: ccc"]]
    assert model.batch_sizes == [2, 2]
    assert [vector[0] for vector in vectors] == [10.0, 11.0, 12.0]  # order kept
    assert await embedder.embed_query("x") == [8.0, 1.0, 0.5]
    assert model.calls[-1] == ["query: x"]
    assert embedder.model_key == "fastembed:test/e5:3:p53736443"  # the document prefix is part of the identity


def test_document_prefix_is_part_of_the_model_key() -> None:
    # An index built without a prefix (fastembed before e5 prefixes were the default) keeps
    # its key; embedding with another document prefix is a different model to re-index.
    assert embedder_for(FakeModel(), document_prefix="").model_key == "fastembed:test/e5:3"
    keys = {embedder_for(FakeModel(), document_prefix=prefix).model_key for prefix in ("passage: ", "passage:", "")}
    assert len(keys) == 3
    # the query prefix does not change stored vectors
    assert embedder_for(FakeModel(), query_prefix="").model_key == embedder_for(FakeModel()).model_key


async def test_dimension_mismatch_is_an_actionable_error() -> None:
    embedder = embedder_for(FakeModel(dimension=2))
    with pytest.raises(EmbeddingError) as info:
        await embedder.embed_documents(["a"])
    assert "dimension mismatch" in info.value.message
    assert info.value.stage == "embed" and "EMBEDDING_DIMENSION" in info.value.suggested_action


async def test_inference_is_serialised_across_embedders_of_a_model() -> None:
    model = FakeModel(delay=0.01)
    factory = lambda *args: model  # noqa: E731
    first = embedder_for(model, model_factory=factory)
    second = embedder_for(model, model_factory=factory, batch_size=1)
    assert first._runtime is second._runtime
    await asyncio.gather(*(embedder.embed_documents(["a", "b", "c"]) for embedder in (first, second) * 3))
    assert model.max_active == 1
    assert len(model.calls) == 3 * 2 + 3 * 3


async def test_a_waiting_query_goes_before_waiting_document_batches() -> None:
    model = FakeModel(block_first=True)
    embedder = embedder_for(model, batch_size=1)
    running = asyncio.create_task(embedder.embed_documents(["d1"]))
    while not model.started.is_set():
        await asyncio.sleep(0.01)
    queued = [asyncio.create_task(embedder.embed_documents([name])) for name in ("d2", "d3")]
    await asyncio.sleep(0.05)
    query = asyncio.create_task(embedder.embed_query("q"))
    await asyncio.sleep(0.05)
    model.release.set()
    await asyncio.gather(running, *queued, query)
    assert model.calls == [["passage: d1"], ["query: q"], ["passage: d2"], ["passage: d3"]]
    assert model.max_active == 1


async def test_cancelled_waiter_does_not_block_the_gate() -> None:
    gate = InferenceGate()
    order: list[str] = []
    entered = asyncio.Event()
    leave = asyncio.Event()

    async def hold() -> None:
        async with gate.turn(query=False):
            entered.set()
            await leave.wait()

    async def use(name: str) -> None:
        async with gate.turn(query=False):
            order.append(name)

    holder = asyncio.create_task(hold())
    await entered.wait()
    cancelled = asyncio.create_task(use("cancelled"))
    waiting = asyncio.create_task(use("next"))
    await asyncio.sleep(0)
    cancelled.cancel()
    leave.set()
    await asyncio.gather(holder, waiting)
    assert order == ["next"] and cancelled.cancelled()


async def test_query_does_not_wait_for_a_slow_model_load() -> None:
    loaded = threading.Event()
    model = FakeModel()

    def slow_factory(*args: object) -> FakeModel:
        loaded.wait(5)  # e.g. the first download
        return model

    embedder = embedder_for(model, model_factory=slow_factory, query_max_wait_seconds=0.05)
    with pytest.raises(EmbeddingError) as info:
        await embedder.embed_query("x")
    assert "still loading" in info.value.message
    loaded.set()
    embedder.warm_up().join(5)
    assert await embedder.embed_query("x") == [8.0, 1.0, 0.5]


async def test_ensure_loaded_waits_for_the_model_and_raises_its_error() -> None:
    loaded = threading.Event()
    model = FakeModel()

    def slow_factory(*args: object) -> FakeModel:
        loaded.wait(5)
        return model

    embedder = embedder_for(model, model_factory=slow_factory, query_max_wait_seconds=0.01)
    threading.Timer(0.1, loaded.set).start()
    await asyncio.to_thread(embedder.ensure_loaded)  # waits longer than a query would
    assert embedder._runtime.model is model

    def failing_factory(*args: object) -> FakeModel:
        raise EmbeddingError("download failed")

    broken = embedder_for(model, model_factory=failing_factory)  # a runtime of its own (other factory)
    with pytest.raises(EmbeddingError, match="download failed"):
        broken.ensure_loaded()


async def test_failed_load_is_reported_to_queries_and_retried() -> None:
    attempts: list[int] = []
    model = FakeModel()

    def flaky_factory(*args: object) -> FakeModel:
        attempts.append(1)
        if len(attempts) == 1:
            raise EmbeddingError("download failed", suggested_action="check the network")
        return model

    embedder = embedder_for(model, model_factory=flaky_factory, query_max_wait_seconds=5)
    started = time.perf_counter()
    with pytest.raises(EmbeddingError) as info:
        await embedder.embed_query("x")
    assert info.value.message == "download failed" and time.perf_counter() - started < 2
    assert await embedder.embed_query("x") == [8.0, 1.0, 0.5]
    assert len(attempts) == 2


# -- loading fastembed ----------------------------------------------------------------------


def fake_fastembed(monkeypatch: pytest.MonkeyPatch, *, fail: Exception | None = None) -> list[dict]:
    created: list[dict] = []
    custom: list[dict] = []

    class TextEmbedding:
        @staticmethod
        def list_supported_models() -> list[dict]:
            return [{"model": "intfloat/multilingual-e5-large", "dim": 1024, "size_in_GB": 2.24}, *custom]

        @staticmethod
        def add_custom_model(**kwargs: object) -> None:
            if any(item["model"] == kwargs["model"] for item in custom):
                raise ValueError(f"Model {kwargs['model']} is already registered")
            custom.append(kwargs)

        def __init__(self, **kwargs: object) -> None:
            if fail is not None:
                raise fail
            created.append(kwargs)

    TextEmbedding.custom = custom  # type: ignore[attr-defined]
    module = types.ModuleType("fastembed")
    module.TextEmbedding = TextEmbedding  # type: ignore[attr-defined]
    description = types.ModuleType("fastembed.common.model_description")
    description.ModelSource = lambda **kwargs: kwargs  # type: ignore[attr-defined]
    description.PoolingType = {"MEAN": "mean", "CLS": "cls"}  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastembed", module)
    monkeypatch.setitem(sys.modules, "fastembed.common.model_description", description)
    return created


def test_missing_fastembed_is_an_actionable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "fastembed", None)
    with pytest.raises(EmbeddingError) as info:
        load_fastembed_model("intfloat/multilingual-e5-large", None, 0, 1024)
    assert "not installed" in info.value.message
    assert "requirements-local-ml.txt" in info.value.suggested_action


async def test_missing_fastembed_reaches_queries_without_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "fastembed", None)
    embedder = FastEmbedEmbedder(model="intfloat/multilingual-e5-large", dimension=1024, batch_size=8,
                                 query_max_wait_seconds=5)
    with pytest.raises(EmbeddingError, match="not installed"):
        await embedder.embed_query("x")
    with pytest.raises(EmbeddingError, match="not installed"):
        await embedder.embed_documents(["x"])


def test_loader_checks_model_and_dimension_before_downloading(monkeypatch: pytest.MonkeyPatch) -> None:
    created = fake_fastembed(monkeypatch)
    with pytest.raises(EmbeddingError) as info:
        load_fastembed_model("intfloat/multilingual-e5-large", "/models", 0, 768)
    assert info.value.suggested_action == "Set EMBEDDING_DIMENSION=1024."
    with pytest.raises(EmbeddingError, match="does not support"):
        load_fastembed_model("jinaai/unknown", "/models", 0, 1024)
    assert created == []
    load_fastembed_model("intfloat/multilingual-e5-large", "/models", 0, 1024)
    load_fastembed_model("INTFLOAT/multilingual-e5-large", None, 6, 1024)
    assert created == [
        {"model_name": "intfloat/multilingual-e5-large", "cache_dir": "/models", "threads": None},
        {"model_name": "INTFLOAT/multilingual-e5-large", "cache_dir": None, "threads": 6},
    ]


def test_custom_onnx_model_is_registered_once(monkeypatch: pytest.MonkeyPatch) -> None:
    created = fake_fastembed(monkeypatch)
    text_embedding = sys.modules["fastembed"].TextEmbedding
    with pytest.raises(EmbeddingError, match="returns 384 dimensions"):
        load_fastembed_model("Xenova/multilingual-e5-small", "/models", 0, 1024)
    load_fastembed_model("Xenova/multilingual-e5-small", "/models", 0, 384)
    load_fastembed_model("Xenova/multilingual-e5-small", "/models", 0, 384)  # already registered: no error
    assert len(text_embedding.custom) == 1
    registered = text_embedding.custom[0]
    assert registered["model_file"] == "onnx/model_quantized.onnx" and registered["dim"] == 384
    assert registered["sources"] == {"hf": "Xenova/multilingual-e5-small"} and registered["pooling"] == "mean"
    assert [call["model_name"] for call in created] == ["Xenova/multilingual-e5-small"] * 2


def test_factory_uses_e5_prefixes_for_the_small_model() -> None:
    embedder = create_embedder(make_settings(
        embedding_provider="fastembed", embedding_model="Xenova/multilingual-e5-small", embedding_dimension=384,
    ))
    assert (embedder.query_prefix, embedder.document_prefix) == ("query: ", "passage: ")
    assert embedder.model_key == "fastembed:Xenova/multilingual-e5-small:384:p53736443"


def test_failed_download_is_an_actionable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_fastembed(monkeypatch, fail=ValueError("Could not load model from any source."))
    with pytest.raises(EmbeddingError) as info:
        load_fastembed_model("intfloat/multilingual-e5-large", "/app/data/models", 0, 1024)
    assert "could not be loaded" in info.value.message and "any source" in info.value.message
    assert "2.24 GB" in info.value.suggested_action and "/app/data/models" in info.value.suggested_action


# -- wiring -----------------------------------------------------------------------------------


def test_factory_builds_fastembed_embedder_with_model_prefixes() -> None:
    settings = make_settings(
        embedding_provider="fastembed", embedding_model="intfloat/multilingual-e5-large",
        embedding_dimension=1024, embedding_batch_size=8, embedding_threads=6, embedding_cache_dir="/models",
    )
    embedder = create_embedder(settings)
    assert isinstance(embedder, FastEmbedEmbedder)
    assert (embedder.query_prefix, embedder.document_prefix) == ("query: ", "passage: ")
    assert embedder.batch_size == 8
    assert embedder.model_key == "fastembed:intfloat/multilingual-e5-large:1024:p53736443"
    runtime = embedder._runtime
    assert (runtime.threads, runtime.cache_dir, runtime.model) == (6, "/models", None)  # loaded lazily

    explicit = create_embedder(make_settings(
        embedding_provider="fastembed", embedding_model="intfloat/multilingual-e5-large",
        embedding_dimension=1024, embedding_query_prefix="",
    ))
    assert (explicit.query_prefix, explicit.document_prefix) == ("", "passage: ")
    assert explicit._runtime is runtime  # one model per process
    other = create_embedder(make_settings(
        embedding_provider="fastembed", embedding_model="sentence-transformers/paraphrase-multilingual-mpnet-base-v2",
        embedding_dimension=768, embedding_cache_dir="",
    ))
    assert (other.query_prefix, other.document_prefix) == ("", "")
    assert other._runtime.cache_dir is None
    unprefixed = create_embedder(make_settings(
        embedding_provider="fastembed", embedding_model="intfloat/multilingual-e5-large",
        embedding_dimension=1024, embedding_document_prefix="",
    ))
    assert unprefixed.model_key == "fastembed:intfloat/multilingual-e5-large:1024"  # an index built before


def test_startup_warm_up_loads_in_background_and_never_raises() -> None:
    model = FakeModel()
    embedder = embedder_for(model)
    container = SimpleNamespace(settings=make_settings(embedding_provider="fastembed"), embedder=embedder)
    thread = _warm_up_embeddings(container)  # type: ignore[arg-type]
    assert thread is not None and thread.daemon
    thread.join(5)
    assert embedder._runtime.model is model

    def broken() -> None:
        raise RuntimeError("boom")

    failing = SimpleNamespace(settings=container.settings, embedder=SimpleNamespace(warm_up=broken))
    assert _warm_up_embeddings(failing) is None  # type: ignore[arg-type]
    hashing = SimpleNamespace(settings=make_settings(), embedder=embedder)
    assert _warm_up_embeddings(hashing) is None  # type: ignore[arg-type]
