"""Per-document ETL: enrich → download → validate → hash → parse/OCR → metadata →
chunk → summarise → embed → index.

Guarantees:

* **Idempotent.** Re-processing an unchanged file (same combined SHA-256) only
  refreshes metadata; nothing is re-parsed or re-embedded.
* **No unnecessary embedding.** Chunk embeddings are reused by content hash across
  versions and sources; only genuinely new text is sent to the embedding model. The
  vectors of every successful embedding request are cached until the document is
  indexed, so a failure or a quota stop never wastes quota already spent.
* **Resumable on quota.** When the embedding quota runs out the document goes back to
  ``pending`` (not ``failed``), so the next Update continues it.
* **Atomic.** A new version, its chunks and vectors are written in one transaction;
  a failure leaves the previous version fully searchable.
* **Fault tolerant.** Every failure is tagged with the stage it happened in and a
  suggested action, recorded, and never aborts the surrounding job.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from urllib.parse import unquote, urlparse

from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.orm import selectinload

from backend.config.settings import Settings
from backend.core.errors import AppError, ProcessingError, suggested_action_for
from backend.db.models import ChunkEmbedding, Document, DocumentChunk, DocumentVersion, utcnow
from backend.db.session import Database
from backend.embeddings.base import Embedder, EmbeddingQuotaExhausted
from backend.ingestion import repository
from backend.ingestion.chunking import ChunkDraft, LegalChunker, PageText
from backend.ingestion.http import PoliteHttpClient
from backend.ingestion.legal_metadata import extract_metadata
from backend.ingestion.parsing import DocumentParser
from backend.ingestion.storage import FileStorage
from backend.ingestion.summarize import LlmSummarizer, SummaryResult, extractive_summary
from backend.ingestion.text import sha256_bytes, sha256_text
from backend.ingestion.validation import validate_document
from backend.retrieval.vector_index import VectorIndexSpec, format_vector
from backend.sources.base import DocumentSnapshot, EnrichedDocument, FileRef, SourceCrawler

logger = logging.getLogger(__name__)

StageCallback = Callable[[str], Awaitable[None]]


@dataclass
class ProcessOutcome:
    outcome: str  # new_version | unchanged | skipped | failed | deferred (embedding quota exhausted)
    chunks_created: int = 0
    embeddings_generated: int = 0
    embeddings_reused: int = 0
    stage: str | None = None
    error: AppError | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class _Payload:
    index: int
    url: str
    filename: str | None
    role: str
    kind: str
    data: bytes
    sha256: str
    path: str


class DocumentProcessor:
    def __init__(
        self,
        *,
        settings: Settings,
        database: Database,
        storage: FileStorage,
        parser: DocumentParser,
        chunker: LegalChunker,
        embedder: Embedder,
        summarizer: LlmSummarizer | None = None,
    ) -> None:
        self.settings = settings
        self.database = database
        self.storage = storage
        self.parser = parser
        self.chunker = chunker
        self.embedder = embedder
        self.summarizer = summarizer
        self.index_spec = VectorIndexSpec(embedder.model_key, embedder.dimension)

    # ------------------------------------------------------------------------------------

    async def process(
        self,
        document_id: uuid.UUID,
        *,
        crawler: SourceCrawler | None,
        http: PoliteHttpClient | None,
        force: bool = False,
        on_stage: StageCallback | None = None,
    ) -> ProcessOutcome:
        stage = "load"
        source_type: str | None = None
        payloads: list[_Payload] = []

        async def advance(name: str) -> None:
            nonlocal stage
            stage = name
            if on_stage is not None:
                await on_stage(name)

        try:
            async with self.database.session() as session:
                document = await session.get(Document, document_id, options=[selectinload(Document.source)])
                if document is None:
                    raise ProcessingError("Document no longer exists.", stage="load")
                latest = (
                    await session.get(DocumentVersion, document.latest_version_id)
                    if document.latest_version_id
                    else None
                )
                document.crawl_status = "processing"
                snapshot = DocumentSnapshot(
                    id=str(document.id),
                    external_id=document.external_id,
                    url=document.url,
                    document_url=document.document_url,
                    document_number=document.document_number,
                    document_type=document.document_type,
                    source_metadata=dict(document.source_metadata or {}),
                )
                source_type = document.source.source_type
                upload_info = (document.source_metadata or {}).get("upload")
                latest_file_hash = latest.file_hash if latest and latest.processing_status == "completed" else None
                # Stopped at embed/index last time (quota, database): the files kept in
                # storage are read back instead of being downloaded again.
                retained = (
                    (document.source_metadata or {}).get("downloads")
                    if (document.processing_error or "").startswith(("[embed]", "[index]"))
                    else None
                )
                await session.commit()

            await advance("discover")
            enriched = await crawler.enrich(snapshot) if crawler is not None else EnrichedDocument()
            files = self._resolve_files(enriched, snapshot, source_type, upload_info)

            await advance("download")
            payloads = await self._download(files, http, retained=retained)
            file_hash = sha256_text("|".join(payload.sha256 for payload in payloads))

            if latest_file_hash == file_hash and not force:
                generated, reused = await self._finish_unchanged(document_id, enriched)
                return ProcessOutcome("unchanged", embeddings_generated=generated, embeddings_reused=reused)

            await advance("parse")
            pages, method, ocr_pages, page_count, warnings = await self._parse(payloads)
            main_text = "\n".join(page.text for page in pages if page.file_index == 0)
            extracted = extract_metadata(main_text)

            await advance("chunk")
            doc_label = await self._document_label(document_id, enriched, extracted)
            drafts = await asyncio.to_thread(self.chunker.chunk, pages, doc_label=doc_label)
            self._apply_file_roles(drafts, payloads)
            if not drafts:
                raise ProcessingError("No text could be structured into chunks.", stage="chunk")
            summary = await self._summarize(drafts, doc_label)

            await advance("embed")
            vectors, generated, reused = await self._embeddings_for(drafts)

            await advance("index")
            await self._persist(
                document_id=document_id,
                enriched=enriched,
                extracted=extracted,
                payloads=payloads,
                file_hash=file_hash,
                content_hash=sha256_text("\n".join(page.text for page in pages)),
                drafts=drafts,
                vectors=vectors,
                summary=summary,
                method=method,
                ocr_pages=ocr_pages,
                page_count=page_count,
            )
            return ProcessOutcome(
                "new_version",
                chunks_created=len(drafts),
                embeddings_generated=generated,
                embeddings_reused=reused,
                warnings=warnings,
            )
        except AppError as exc:
            exc.stage = exc.stage or stage
            if exc.suggested_action is None:
                exc.suggested_action = suggested_action_for(exc.stage)
            if isinstance(exc, EmbeddingQuotaExhausted):
                if source_type != "upload":
                    await self._mark_deferred(document_id, exc, payloads)
                    return ProcessOutcome("deferred", stage=exc.stage, error=exc)
                # Update Vector DB only crawls official sources: an upload is resumed by Retry failed.
                exc.suggested_action = "The embedding quota is exhausted: run Retry failed after it resets."
            await self._mark_failed(document_id, exc, payloads)
            outcome = "skipped" if self._is_unavailable_at_source(exc) else "failed"
            return ProcessOutcome(outcome, stage=exc.stage, error=exc)
        except Exception as exc:  # unexpected: wrap with the stage for an actionable message
            logger.exception("document_processing_crashed", extra={"document_id": str(document_id), "stage": stage})
            error = ProcessingError(
                f"{type(exc).__name__}: {exc}", stage=stage, suggested_action=suggested_action_for(stage)
            )
            await self._mark_failed(document_id, error, payloads)
            return ProcessOutcome("failed", stage=stage, error=error)

    # -- stages -------------------------------------------------------------------------

    def _resolve_files(
        self,
        enriched: EnrichedDocument,
        snapshot: DocumentSnapshot,
        source_type: str,
        upload_info: dict | None,
    ) -> list[FileRef]:
        if source_type == "upload":
            if not upload_info:
                raise ProcessingError("Uploaded file metadata is missing.", stage="load")
            return [
                FileRef(
                    url=snapshot.url or "",
                    filename=upload_info.get("filename"),
                    role="main",
                    inline_content=self.storage.read(upload_info["path"]),
                    kind_hint=upload_info.get("kind"),
                )
            ]
        files = enriched.files or ([FileRef(snapshot.document_url)] if snapshot.document_url else [])
        if not files:
            raise ProcessingError(
                "The official page lists this regulation but publishes no document text or file.",
                stage="discover",
                code="no_official_file",
                suggested_action="Metadata is kept. Open the official page to check, or upload a copy.",
                details={"url": snapshot.url},
            )
        return files

    async def _download(
        self, files: list[FileRef], http: PoliteHttpClient | None, *, retained: dict | None = None
    ) -> list[_Payload]:
        payloads: list[_Payload] = []
        max_bytes = self.settings.max_download_mb * 1024 * 1024
        for index, ref in enumerate(files):
            if ref.inline_content is not None:
                data = ref.inline_content
                filename = ref.filename
            elif (kept := await self._read_retained((retained or {}).get(ref.url))) is not None:
                data, kept_filename = kept
                filename = ref.filename or kept_filename
            else:
                if http is None:
                    raise ProcessingError("No HTTP client available for download.", stage="download")
                response = await http.get(ref.url, stage="download", max_bytes=max_bytes)
                data = response.content
                filename = ref.filename or response.filename or unquote(urlparse(ref.url).path.rsplit("/", 1)[-1])
            detected = validate_document(data, max_bytes=max_bytes, stage="validate", kind_hint=ref.kind_hint)
            if ref.inline_content is not None or self.settings.storage_retain_downloads:
                digest, path = await asyncio.to_thread(self.storage.save, data, detected.kind)
            else:
                digest, path = sha256_bytes(data), ""
            payloads.append(
                _Payload(index, ref.url, filename, ref.role, detected.kind, data, digest, path)
            )
        return payloads

    async def _read_retained(self, entry: object) -> tuple[bytes, str | None] | None:
        """A file kept in storage by an earlier, interrupted run (verified by its SHA-256)."""
        if not isinstance(entry, dict) or not entry.get("path") or not self.storage.exists(entry["path"]):
            return None
        data = await asyncio.to_thread(self.storage.read, entry["path"])
        if sha256_bytes(data) != entry.get("sha256"):
            return None
        return data, entry.get("filename")

    @staticmethod
    def _retained_downloads(payloads: list[_Payload]) -> dict[str, dict[str, str | None]]:
        return {
            payload.url: {
                "sha256": payload.sha256, "path": payload.path, "kind": payload.kind, "filename": payload.filename,
            }
            for payload in payloads
            if payload.url and payload.path
        }

    async def _parse(self, payloads: list[_Payload]) -> tuple[list[PageText], str, int, int, list[str]]:
        pages: list[PageText] = []
        methods: set[str] = set()
        ocr_pages = 0
        page_count = 0
        warnings: list[str] = []
        for payload in payloads:
            try:
                parsed = await asyncio.to_thread(
                    self.parser.parse, payload.data, kind=payload.kind, file_index=payload.index
                )
            except ProcessingError:
                if payload.index == 0:
                    raise
                warnings.append(f"Attachment '{payload.filename}' could not be parsed and was skipped.")
                continue
            pages.extend(parsed.pages)
            methods.add(parsed.method)
            ocr_pages += parsed.ocr_pages
            page_count += parsed.page_count
            warnings.extend(parsed.warnings)
        method = methods.pop() if len(methods) == 1 else "mixed"
        return pages, method, ocr_pages, page_count, warnings

    @staticmethod
    def _apply_file_roles(drafts: list[ChunkDraft], payloads: list[_Payload]) -> None:
        roles = {payload.index: payload.role for payload in payloads}
        for draft in drafts:
            role = roles.get(draft.file_index, "main")
            if role in {"faq", "abstract"}:
                draft.chunk_type = role
            elif role == "attachment" and draft.chunk_type in {"text", "body", "preamble"}:
                draft.chunk_type = "attachment"

    async def _document_label(self, document_id: uuid.UUID, enriched: EnrichedDocument, extracted) -> str:  # type: ignore[no-untyped-def]
        async with self.database.session() as session:
            document = await session.get(Document, document_id)
            assert document is not None
            number = enriched.updates.get("document_number") or document.document_number
            title = enriched.updates.get("title") or document.title or extracted.subject
        number = number or (extracted.ref.label if extracted.ref else None)
        if number and title and title != number:
            return f"{number} — {title}"
        return str(number or title or "Dokumen")

    async def _summarize(self, drafts: list[ChunkDraft], title: str) -> SummaryResult | None:
        provider = self.settings.summarizer_provider
        if provider == "none":
            return None
        if provider == "llm" and self.summarizer is not None:
            return await self.summarizer.summarize(drafts, title=title)
        return extractive_summary(drafts)

    async def _embeddings_for(self, drafts: list[ChunkDraft]) -> tuple[dict[str, str], int, int]:
        """Return ``content_hash -> pgvector text``; reuse stored vectors where possible."""
        vectors = await self._reusable_vectors(sorted({draft.content_hash for draft in drafts}))
        reused = len(vectors)
        unique_missing: dict[str, str] = {}
        for draft in drafts:
            if draft.content_hash not in vectors:
                unique_missing.setdefault(draft.content_hash, draft.embedding_input)
        if unique_missing:
            vectors.update(await self._embed_new(unique_missing))
        return vectors, len(unique_missing), reused

    async def _reusable_vectors(self, hashes: list[str]) -> dict[str, str]:
        """Stored vectors by content hash: indexed chunks plus the embedding cache."""
        async with self.database.session() as session:
            rows = await session.execute(
                text(
                    "SELECT content_hash, embedding::text FROM embedding_cache "
                    "WHERE model_key = :model_key AND content_hash = ANY(:hashes) "
                    "UNION ALL (SELECT DISTINCT ON (dc.content_hash) dc.content_hash, ce.embedding::text "
                    "FROM chunk_embeddings ce JOIN document_chunks dc ON dc.id = ce.chunk_id "
                    "WHERE ce.model_key = :model_key AND dc.content_hash = ANY(:hashes))"
                ),
                {"model_key": self.embedder.model_key, "hashes": hashes},
            )
            return {content_hash: vector for content_hash, vector in rows.all()}

    async def _embed_new(self, items: dict[str, str]) -> dict[str, str]:
        """Embed ``content_hash -> text`` one provider request at a time.

        Each request's vectors are committed to ``embedding_cache`` right away, so a later
        failure (quota, network) keeps what was already paid for; ``_persist`` removes them.
        """
        hashes = list(items)
        vectors: dict[str, str] = {}
        start = 0
        for batch in self.embedder.document_batches(list(items.values())):
            batch_hashes = hashes[start : start + len(batch)]
            start += len(batch)
            embeddings = await self.embedder.embed_documents(batch)
            rows = [
                {"model_key": self.embedder.model_key, "content_hash": content_hash, "embedding": format_vector(vector)}
                for content_hash, vector in zip(batch_hashes, embeddings)
            ]
            async with self.database.session() as session:
                await session.execute(
                    text(
                        "INSERT INTO embedding_cache (model_key, content_hash, embedding, created_at) "
                        "VALUES (:model_key, :content_hash, CAST(:embedding AS vector), now()) "
                        "ON CONFLICT DO NOTHING"
                    ),
                    rows,
                )
                await session.commit()
            vectors.update({row["content_hash"]: row["embedding"] for row in rows})
        return vectors

    async def _persist(
        self,
        *,
        document_id: uuid.UUID,
        enriched: EnrichedDocument,
        extracted,  # type: ignore[no-untyped-def]
        payloads: list[_Payload],
        file_hash: str,
        content_hash: str,
        drafts: list[ChunkDraft],
        vectors: dict[str, str],
        summary: SummaryResult | None,
        method: str,
        ocr_pages: int,
        page_count: int,
    ) -> None:
        now = utcnow()
        async with self.database.session() as session:
            document = await session.get(Document, document_id)
            assert document is not None
            self._merge_metadata(document, enriched, extracted)
            self._forget_retained_downloads(document)
            version = DocumentVersion(
                id=uuid.uuid4(),
                document_id=document.id,
                version_number=document.version_count + 1,
                file_hash=file_hash,
                content_hash=content_hash,
                files=[
                    {
                        "index": payload.index,
                        "url": payload.url or None,
                        "filename": payload.filename,
                        "role": payload.role,
                        "kind": payload.kind,
                        "sha256": payload.sha256,
                        "path": payload.path or None,
                        "size": len(payload.data),
                    }
                    for payload in payloads
                ],
                page_count=page_count,
                extraction_method=method,
                ocr_page_count=ocr_pages,
                text_char_count=sum(len(draft.text) for draft in drafts),
                processing_status="completed",
                is_latest=True,
                embedding_model=self.embedder.model_key,
                chunk_count=len(drafts),
                processed_at=now,
            )
            session.add(version)
            await session.flush()
            await session.execute(
                update(DocumentVersion)
                .where(DocumentVersion.document_id == document.id, DocumentVersion.id != version.id)
                .values(is_latest=False)
            )
            await session.execute(
                delete(DocumentChunk).where(
                    DocumentChunk.document_id == document.id, DocumentChunk.version_id != version.id
                )
            )
            file_urls = {payload.index: (payload.url or None) for payload in payloads}
            chunk_rows = []
            embedding_rows = []
            for draft in drafts:
                chunk_id = uuid.uuid4()
                chunk_rows.append(
                    {
                        "id": chunk_id,
                        "document_id": document.id,
                        "version_id": version.id,
                        "chunk_index": draft.index,
                        "chunk_type": draft.chunk_type,
                        "heading": draft.heading,
                        "text": draft.text,
                        "token_count": draft.token_count,
                        "char_count": len(draft.text),
                        "page_start": draft.page_start,
                        "page_end": draft.page_end,
                        "file_index": draft.file_index,
                        "file_url": file_urls.get(draft.file_index),
                        "chapter": draft.chapter,
                        "chapter_title": draft.chapter_title,
                        "section": draft.section,
                        "section_title": draft.section_title,
                        "subsection": draft.subsection,
                        "article": draft.article,
                        "article_end": draft.article_end,
                        "paragraph": draft.paragraph,
                        "clause": draft.clause,
                        "hierarchy": draft.hierarchy,
                        "content_hash": draft.content_hash,
                        "created_at": now,
                    }
                )
                embedding_rows.append(
                    {
                        "chunk_id": chunk_id,
                        "model_key": self.embedder.model_key,
                        "embedding": vectors[draft.content_hash],
                    }
                )
            await session.execute(insert(DocumentChunk), chunk_rows)
            await session.execute(
                text(
                    "INSERT INTO chunk_embeddings (chunk_id, model_key, embedding, created_at) "
                    "VALUES (:chunk_id, :model_key, CAST(:embedding AS vector), now())"
                ),
                embedding_rows,
            )
            await session.execute(
                text("DELETE FROM embedding_cache WHERE model_key = :model_key AND content_hash = ANY(:hashes)"),
                {"model_key": self.embedder.model_key, "hashes": sorted(vectors)},
            )
            relations = list(enriched.relations)
            if relations:
                await repository.replace_relations(
                    session, document_id=document.id, origin="source_metadata", relations=relations
                )
            text_relations = [("amends", ref.raw or ref.label) for ref in extracted.amends]
            for revocation in extracted.revokes:
                relation_type = "partially_revokes" if revocation.partial else "revokes"
                label = revocation.ref.raw or revocation.ref.label
                if revocation.partial and revocation.scope:
                    label = f"{revocation.scope} {label}"
                text_relations.append((relation_type, label))
            await repository.replace_relations(
                session, document_id=document.id, origin="text_extraction", relations=text_relations
            )
            if summary is not None:
                if summary.summary and (not document.summary or summary.method == "llm"):
                    document.summary = summary.summary
                document.key_topics = summary.key_topics
                document.important_articles = summary.important_articles
            document.latest_version_id = version.id
            document.version_count = version.version_number
            document.chunk_count = len(drafts)
            document.crawl_status = "completed"
            document.processing_error = None
            document.last_processed_at = now
            document.last_crawled_at = now
            await session.commit()

    def _merge_metadata(self, document: Document, enriched: EnrichedDocument, extracted) -> None:  # type: ignore[no-untyped-def]
        repository.apply_updates(document, enriched.updates)
        if enriched.source_metadata:
            document.source_metadata = {**(document.source_metadata or {}), "detail": enriched.source_metadata}
        gaps: dict[str, object] = {
            "enactment_date": extracted.enactment_date,
            "promulgation_date": extracted.promulgation_date,
            "effective_date": extracted.effective_date,
            "subject": extracted.subject,
        }
        text_ref = extracted.ref if repository.identity_consistent(document.document_number, extracted.ref) else None
        if text_ref is not None:
            gaps.update(
                {
                    "document_type": text_ref.doc_type,
                    "document_number": text_ref.label,
                    "year": text_ref.year,
                }
            )
        repository.fill_gaps(document, gaps)
        if extracted.effective_rule:
            document.tags = {**(document.tags or {}), "ketentuan_berlaku": extracted.effective_rule}
        repository.ensure_identity(document)
        if not document.regulation_key and text_ref is not None:
            document.regulation_key = text_ref.key
        if not document.title or document.title == document.document_number:
            document.title = extracted.subject or document.title
        repository.ensure_identity(document)

    async def _finish_unchanged(self, document_id: uuid.UUID, enriched: EnrichedDocument) -> tuple[int, int]:
        async with self.database.session() as session:
            document = await session.get(Document, document_id)
            assert document is not None
            repository.apply_updates(document, enriched.updates)
            if enriched.source_metadata:
                document.source_metadata = {**(document.source_metadata or {}), "detail": enriched.source_metadata}
            if enriched.relations:
                await repository.replace_relations(
                    session, document_id=document.id, origin="source_metadata", relations=enriched.relations
                )
            repository.ensure_identity(document)
            self._forget_retained_downloads(document)
            document.crawl_status = "completed"
            document.processing_error = None
            document.last_crawled_at = utcnow()
            version_id = document.latest_version_id
            await session.commit()
        if version_id is None:
            return 0, 0
        return await self.embed_missing(version_ids=[version_id])

    async def embed_missing(
        self,
        *,
        version_ids: list[uuid.UUID] | None = None,
        batch_limit: int = 256,
        should_stop: Callable[[], Awaitable[bool]] | None = None,
    ) -> tuple[int, int]:
        """Embed latest-version chunks that lack a vector for the active model.

        Used after an embedding-model change (re-indexing) and to heal partial writes.
        Vectors are reused by content hash wherever the text was embedded before.
        """
        generated = reused = 0
        while True:
            if should_stop is not None and await should_stop():
                break
            async with self.database.session() as session:
                statement = (
                    select(DocumentChunk.id, DocumentChunk.content_hash, DocumentChunk.heading, DocumentChunk.text)
                    .join(DocumentVersion, DocumentVersion.id == DocumentChunk.version_id)
                    .outerjoin(
                        ChunkEmbedding,
                        (ChunkEmbedding.chunk_id == DocumentChunk.id)
                        & (ChunkEmbedding.model_key == self.embedder.model_key),
                    )
                    .where(DocumentVersion.is_latest.is_(True), ChunkEmbedding.chunk_id.is_(None))
                    .limit(batch_limit)
                )
                if version_ids is not None:
                    statement = statement.where(DocumentChunk.version_id.in_(version_ids))
                rows = (await session.execute(statement)).all()
            if not rows:
                break
            hashes = sorted({row.content_hash for row in rows})
            vectors = await self._reusable_vectors(hashes)
            to_embed: dict[str, str] = {}
            for row in rows:
                if row.content_hash not in vectors:
                    to_embed.setdefault(row.content_hash, f"{row.heading}\n\n{row.text}" if row.heading else row.text)
            if to_embed:
                vectors.update(await self._embed_new(to_embed))
            generated += len(to_embed)
            reused += len(rows) - sum(1 for row in rows if row.content_hash in to_embed)
            async with self.database.session() as session:
                await session.execute(
                    text(
                        "INSERT INTO chunk_embeddings (chunk_id, model_key, embedding, created_at) "
                        "VALUES (:chunk_id, :model_key, CAST(:embedding AS vector), now()) "
                        "ON CONFLICT DO NOTHING"
                    ),
                    [
                        {"chunk_id": row.id, "model_key": self.embedder.model_key, "embedding": vectors[row.content_hash]}
                        for row in rows
                    ],
                )
                await session.execute(
                    text("DELETE FROM embedding_cache WHERE model_key = :model_key AND content_hash = ANY(:hashes)"),
                    {"model_key": self.embedder.model_key, "hashes": hashes},
                )
                await session.commit()
        return generated, reused

    @staticmethod
    def _is_unavailable_at_source(error: AppError) -> bool:
        """The official server says the file does not exist or is not public (not transient)."""
        if error.code == "no_official_file":
            return True
        status_code = (error.details or {}).get("status_code")
        return error.code == "http_status" and status_code in {401, 403, 404, 410}

    @staticmethod
    def _remember_downloads(document: Document, payloads: list[_Payload]) -> None:
        downloads = DocumentProcessor._retained_downloads(payloads)
        if downloads:
            document.source_metadata = {**(document.source_metadata or {}), "downloads": downloads}

    @staticmethod
    def _forget_retained_downloads(document: Document) -> None:
        if "downloads" in (document.source_metadata or {}):
            document.source_metadata = {
                key: value for key, value in document.source_metadata.items() if key != "downloads"
            }

    async def _mark_failed(self, document_id: uuid.UUID, error: AppError, payloads: list[_Payload]) -> None:
        try:
            async with self.database.session() as session:
                document = await session.get(Document, document_id)
                if document is not None:
                    unavailable = self._is_unavailable_at_source(error)
                    if unavailable and error.code != "no_official_file":
                        error.suggested_action = (
                            "The official source does not publish this file publicly. Metadata is kept; "
                            "open the official page to check, or upload a copy."
                        )
                    document.crawl_status = "skipped" if unavailable else "failed"
                    document.processing_error = f"[{error.stage}] {error.message}"[:4000]
                    document.last_crawled_at = utcnow()
                    self._remember_downloads(document, payloads)
                    await session.commit()
        except Exception:
            logger.exception("mark_failed_error", extra={"document_id": str(document_id)})

    async def _mark_deferred(self, document_id: uuid.UUID, error: AppError, payloads: list[_Payload]) -> None:
        """The embedding quota ran out: keep the document pending so the next run resumes it."""
        try:
            async with self.database.session() as session:
                document = await session.get(Document, document_id)
                if document is not None:
                    document.crawl_status = "pending"
                    document.processing_error = f"[{error.stage}] {error.message}"[:4000]
                    self._remember_downloads(document, payloads)
                    await session.commit()
        except Exception:
            logger.exception("mark_deferred_error", extra={"document_id": str(document_id)})
