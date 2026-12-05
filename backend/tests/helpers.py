"""Test helpers: candidate/evidence builders, a fake crawler and an ingestion shortcut."""

import dataclasses
import uuid
from datetime import date
from typing import Any

from backend.config.settings import Settings
from backend.retrieval.types import Candidate, Evidence
from backend.sources.base import DocumentSnapshot, EnrichedDocument, FileRef, SourceCrawler


def make_candidate(**overrides: Any) -> Candidate:
    values: dict[str, Any] = {
        "chunk_id": uuid.uuid4(),
        "document_id": uuid.uuid4(),
        "chunk_index": 0,
        "chunk_type": "body",
        "heading": "POJK 30 Tahun 2026 › Pasal 2",
        "text": "Bank wajib menerapkan manajemen risiko teknologi informasi.",
        "token_count": 20,
        "article": "Pasal 2",
        "article_end": None,
        "paragraph": None,
        "clause": None,
        "hierarchy": "BAB II › Pasal 2",
        "chapter": "BAB II",
        "page_start": 3,
        "page_end": 3,
        "file_url": "https://ojk.go.id/regulasi/POJK-30-2026.pdf",
        "content_hash": uuid.uuid4().hex,
        "title": "Penerapan Manajemen Risiko Teknologi Informasi",
        "document_number": "POJK 30 Tahun 2026",
        "document_type": "POJK",
        "regulation_key": "POJK:30:2026",
        "issuer": "Otoritas Jasa Keuangan",
        "status": "active",
        "status_basis": None,
        "effective_date": date(2026, 3, 12),
        "enactment_date": date(2026, 3, 10),
        "promulgation_date": date(2026, 3, 12),
        "year": 2026,
        "url": "https://ojk.go.id/regulasi/Pages/POJK-30-2026.aspx",
        "document_url": None,
        "domain": "finance",
        "source_key": "ojk_regulasi",
        "source_name": "OJK (Regulasi)",
        "source_type": "official_regulator",
        "authority": 1.0,
    }
    values["subject"] = values["title"]
    values.update(overrides)
    # Tolerate new optional columns on Candidate (the dataclass grows with the schema).
    for spec in dataclasses.fields(Candidate):
        if spec.name not in values and spec.default is dataclasses.MISSING and spec.default_factory is dataclasses.MISSING:
            values[spec.name] = None
    return Candidate(**values)


def make_evidence(*candidates: Candidate) -> list[Evidence]:
    return [Evidence(number=index + 1, candidate=candidate) for index, candidate in enumerate(candidates)]


class _NoHttp:
    async def get(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - must never be called
        raise AssertionError("tests must not perform HTTP requests")

    post = get


class FakeCrawler(SourceCrawler):
    """Serves an inline document instead of fetching the official site."""

    def __init__(self, settings: Settings, content: bytes, *, filename: str, kind_hint: str | None = None,
                 updates: dict[str, Any] | None = None, relations: list[tuple[str, str]] | None = None,
                 url: str = "https://ojk.go.id/id/regulasi/Pages/sample.aspx") -> None:
        super().__init__(settings, _NoHttp())  # type: ignore[arg-type]
        self.content = content
        self.filename = filename
        self.kind_hint = kind_hint
        self.updates = updates or {}
        self.relations = relations or []
        self.url = url
        self.enrich_calls = 0

    async def discover(self, *, known, full, limit):  # noqa: ANN001
        if False:  # pragma: no cover
            yield None

    async def enrich(self, document: DocumentSnapshot) -> EnrichedDocument:
        self.enrich_calls += 1
        return EnrichedDocument(
            updates=dict(self.updates),
            relations=list(self.relations),
            files=[FileRef(self.url, filename=self.filename, role="main", inline_content=self.content,
                           kind_hint=self.kind_hint)],
        )


def build_processor(settings: Settings, database: Any) -> Any:
    from backend.embeddings import create_embedder
    from backend.ingestion.chunking import LegalChunker
    from backend.ingestion.parsing import DocumentParser
    from backend.ingestion.pipeline import DocumentProcessor
    from backend.ingestion.storage import FileStorage

    return DocumentProcessor(
        settings=settings,
        database=database,
        storage=FileStorage(settings.storage_dir),
        parser=DocumentParser(settings),
        chunker=LegalChunker(
            target_tokens=settings.chunk_target_tokens,
            max_tokens=settings.chunk_max_tokens,
            min_tokens=settings.chunk_min_tokens,
            overlap_tokens=settings.chunk_overlap_tokens,
        ),
        embedder=create_embedder(settings),
    )


async def create_document(database: Any, sources: dict[str, Any], *, source_key: str, external_id: str,
                          title: str, domain: str | None = None, **fields: Any) -> uuid.UUID:
    from backend.db.models import Document

    source = sources[source_key]
    async with database.session() as session:
        document = Document(
            source_id=source.id,
            external_id=external_id,
            domain=domain or source.domain,
            title=title,
            crawl_status="pending",
            **fields,
        )
        session.add(document)
        await session.commit()
        return document.id


async def ingest(settings: Settings, database: Any, sources: dict[str, Any], *, source_key: str,
                 external_id: str, title: str, content: bytes, filename: str, kind_hint: str | None = None,
                 updates: dict[str, Any] | None = None, relations: list[tuple[str, str]] | None = None,
                 processor: Any = None, **fields: Any) -> tuple[uuid.UUID, Any, FakeCrawler]:
    document_id = await create_document(
        database, sources, source_key=source_key, external_id=external_id, title=title, **fields
    )
    crawler = FakeCrawler(settings, content, filename=filename, kind_hint=kind_hint, updates=updates,
                          relations=relations)
    processor = processor or build_processor(settings, database)
    outcome = await processor.process(document_id, crawler=crawler, http=None)
    return document_id, outcome, crawler
