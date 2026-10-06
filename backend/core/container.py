"""Application service container (built once at startup, injected into routes)."""

from dataclasses import dataclass

from backend.config.settings import Settings
from backend.db.session import Database, get_database, set_database
from backend.embeddings import Embedder, create_embedder
from backend.ingestion.parsing import TesseractOcr
from backend.ingestion.service import IngestionService
from backend.ingestion.storage import FileStorage
from backend.llm.openrouter import OpenRouterClient
from backend.rag.memory import ConversationMemory
from backend.rag.service import RagService
from backend.retrieval.rerank import Reranker, create_reranker
from backend.retrieval.service import RetrievalService


@dataclass
class Container:
    settings: Settings
    database: Database
    storage: FileStorage
    embedder: Embedder
    llm: OpenRouterClient
    reranker: Reranker
    retrieval: RetrievalService
    memory: ConversationMemory
    rag: RagService
    ingestion: IngestionService

    @property
    def ocr_available(self) -> bool:
        if self.settings.ocr_provider != "tesseract":
            return False
        return TesseractOcr(self.settings.ocr_languages, self.settings.ocr_dpi).availability()[0]


def build_container(
    settings: Settings,
    *,
    database: Database | None = None,
    embedder: Embedder | None = None,
    llm: OpenRouterClient | None = None,
    reranker: Reranker | None = None,
) -> Container:
    if database is not None:
        set_database(database)
    database = database or get_database()
    embedder = embedder or create_embedder(settings)
    llm = llm or OpenRouterClient(settings, database=database)
    reranker = reranker or create_reranker(settings, llm)
    storage = FileStorage(settings.storage_dir)
    retrieval = RetrievalService(settings=settings, database=database, embedder=embedder, reranker=reranker)
    memory = ConversationMemory(settings, llm)
    rag = RagService(settings=settings, database=database, retrieval=retrieval, llm=llm, memory=memory)
    ingestion = IngestionService(
        settings=settings, database=database, storage=storage, embedder=embedder, llm_client=llm
    )
    return Container(
        settings=settings,
        database=database,
        storage=storage,
        embedder=embedder,
        llm=llm,
        reranker=reranker,
        retrieval=retrieval,
        memory=memory,
        rag=rag,
        ingestion=ingestion,
    )
