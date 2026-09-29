import importlib.util
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from backend.db.models import (
    ChunkEmbedding,
    Document,
    DocumentChunk,
    DocumentRelation,
    DocumentVersion,
    IngestionError,
    IngestionJob,
)
from backend.embeddings import EmbeddingQuotaExhausted
from backend.embeddings.local import HashingEmbedder
from backend.ingestion import repository
from backend.ingestion.service import IngestionService, JobTracker
from backend.ingestion.storage import FileStorage
from backend.tests import samples
from backend.tests.conftest import make_settings
from backend.tests.helpers import FakeCrawler, build_processor, create_document, ingest

pytestmark = pytest.mark.integration

RESET = "2026-09-28T07:00:00+00:00"


class QuotaAfter(HashingEmbedder):
    """Answers ``allowed`` embedding requests (two texts each), then the quota is gone."""

    batch_size = 2

    def __init__(self, allowed: int) -> None:
        super().__init__(dimension=256)
        self.allowed = allowed
        self.calls = 0
        self.exhausted_until: datetime | None = None

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self.calls >= self.allowed:
            self.exhausted_until = datetime.fromisoformat(RESET)
            raise EmbeddingQuotaExhausted("Gemini daily embedding quota exhausted", details={"retry_at": RESET})
        self.calls += 1
        return await super().embed_documents(texts)

    def unavailable_until(self) -> datetime | None:
        return self.exhausted_until


async def cache_size(database) -> int:  # noqa: ANN001
    async with database.session() as session:
        return await session.scalar(text("SELECT count(*) FROM embedding_cache"))


async def counts(database, document_id) -> dict:  # noqa: ANN001
    async with database.session() as session:
        chunks = await session.scalar(select(func.count()).select_from(DocumentChunk)
                                      .where(DocumentChunk.document_id == document_id))
        embeddings = await session.scalar(
            select(func.count()).select_from(ChunkEmbedding)
            .join(DocumentChunk, DocumentChunk.id == ChunkEmbedding.chunk_id)
            .where(DocumentChunk.document_id == document_id)
        )
        versions = await session.scalar(select(func.count()).select_from(DocumentVersion)
                                        .where(DocumentVersion.document_id == document_id))
    return {"chunks": chunks, "embeddings": embeddings, "versions": versions}


async def test_html_regulation_end_to_end(settings, database, sources) -> None:  # noqa: ANN001
    document_id, outcome, crawler = await ingest(
        settings, database, sources, source_key="ojk_regulasi", external_id="POJK-30-2026",
        title="POJK 30 Tahun 2026", content=samples.pojk_html(), filename="regulation.html", kind_hint="html",
        relations=[("amended_by", "POJK 5 Tahun 2027")],
    )
    assert outcome.outcome == "new_version", outcome.error
    assert outcome.chunks_created > 3
    assert outcome.embeddings_generated == outcome.chunks_created  # all text is new
    assert outcome.embeddings_reused == 0
    assert crawler.enrich_calls == 1

    stored = await counts(database, document_id)
    assert stored == {"chunks": outcome.chunks_created, "embeddings": outcome.chunks_created, "versions": 1}

    async with database.session() as session:
        document = await session.get(Document, document_id)
        assert document.crawl_status == "completed" and document.processing_error is None
        # identity, dates and subject extracted from the regulation text fill gaps
        assert document.regulation_key == "POJK:30:2026"
        assert document.document_type == "POJK" and document.year == 2026
        assert document.enactment_date == date(2026, 3, 10)
        assert document.effective_date == date(2026, 3, 12)
        assert document.subject == "Penerapan Manajemen Risiko Teknologi Informasi bagi Bank Umum"
        assert document.issuer == "Otoritas Jasa Keuangan"
        assert document.tags.get("ketentuan_berlaku") == "mulai berlaku pada tanggal diundangkan"
        assert document.summary and document.summary.startswith("Pertimbangan:")
        assert document.chunk_count == outcome.chunks_created and document.version_count == 1

        version = await session.get(DocumentVersion, document.latest_version_id)
        assert version.is_latest and version.processing_status == "completed"
        assert version.extraction_method == "html" and version.files[0]["kind"] == "html"
        assert version.embedding_model == "hashing:feature-hashing-v1:256"

        chunks = (await session.execute(select(DocumentChunk).where(DocumentChunk.document_id == document_id)
                                        .order_by(DocumentChunk.chunk_index))).scalars().all()
        assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
        assert any(c.article == "Pasal 2" and c.chunk_type == "body" for c in chunks)
        assert all(c.page_start is None for c in chunks)  # HTML has no pages
        assert all(c.heading.startswith("POJK 30 Tahun 2026") for c in chunks)

        relations = {(r.relation_type, r.target_regulation_key, r.origin)
                     for r in (await session.execute(select(DocumentRelation))).scalars()}
        assert ("revokes", "POJK:38:2016", "text_extraction") in relations
        assert ("amended_by", "POJK:5:2027", "source_metadata") in relations

        # the FTS column is generated and populated
        hits = await session.scalar(text(
            "SELECT count(*) FROM document_chunks WHERE search_vector @@ to_tsquery('indonesian', 'teknologi')"
        ))
        assert hits > 0


async def test_reprocessing_same_file_is_unchanged_and_forced_rerun_reuses_embeddings(
    settings, database, sources  # noqa: ANN001
) -> None:
    processor = build_processor(settings, database)
    document_id, first, crawler = await ingest(
        settings, database, sources, source_key="ojk_regulasi", external_id="POJK-30-2026",
        title="Penerapan Manajemen Risiko Teknologi Informasi bagi Bank Umum", document_number="POJK 30 Tahun 2026",
        content=samples.pojk_html(), filename="regulation.html", kind_hint="html", processor=processor,
    )
    assert first.outcome == "new_version"
    before = await counts(database, document_id)

    again = await processor.process(document_id, crawler=crawler, http=None)
    assert again.outcome == "unchanged"
    assert again.embeddings_generated == 0 and again.chunks_created == 0
    assert await counts(database, document_id) == before  # nothing re-parsed or re-written

    forced = await processor.process(document_id, crawler=crawler, http=None, force=True)
    assert forced.outcome == "new_version"
    assert forced.embeddings_generated == 0  # every chunk text was embedded before
    assert forced.embeddings_reused == forced.chunks_created == first.chunks_created
    after = await counts(database, document_id)
    assert after["versions"] == 2
    assert after["chunks"] == before["chunks"] and after["embeddings"] == before["embeddings"]  # old version's chunks gone
    async with database.session() as session:
        latest = (await session.execute(select(DocumentVersion).where(DocumentVersion.is_latest.is_(True))
                                        .where(DocumentVersion.document_id == document_id))).scalars().all()
        assert len(latest) == 1 and latest[0].version_number == 2


async def test_embeddings_reused_across_documents_with_identical_chunks(settings, database, sources) -> None:  # noqa: ANN001
    processor = build_processor(settings, database)
    _, first, _ = await ingest(settings, database, sources, source_key="ojk_regulasi", external_id="a",
                               title="Sama", content=samples.PMK_TEXT.encode(), filename="a.txt", processor=processor,
                               document_number="PMK 77 Tahun 2026")
    _, second, _ = await ingest(settings, database, sources, source_key="sikepo", external_id="b",
                                title="Sama", content=samples.PMK_TEXT.encode(), filename="b.txt", processor=processor,
                                document_number="PMK 77 Tahun 2026")
    assert first.outcome == second.outcome == "new_version"
    assert second.embeddings_generated == 0
    assert second.embeddings_reused == second.chunks_created


async def test_failures_are_recorded_with_stage(settings, database, sources) -> None:  # noqa: ANN001
    document_id, outcome, _ = await ingest(
        settings, database, sources, source_key="ojk_regulasi", external_id="bad", title="Bad",
        content=b"MZ\x90\x00 not a document", filename="x.pdf",
    )
    assert outcome.outcome == "failed" and outcome.stage == "validate"
    assert outcome.error.code == "unsafe_file" and outcome.error.suggested_action
    async with database.session() as session:
        document = await session.get(Document, document_id)
        assert document.crawl_status == "failed"
        assert document.processing_error.startswith("[validate]")

    # a listed regulation without any published file is skipped at discovery (metadata kept), never crashes
    missing_id = await create_document(database, sources, source_key="bi_jdih", external_id="nofile", title="x")
    result = await build_processor(settings, database).process(missing_id, crawler=None, http=None)
    assert result.stage == "discover" and result.error.code == "no_official_file"
    assert result.outcome == "skipped"
    async with database.session() as session:
        assert (await session.get(Document, missing_id)).crawl_status == "skipped"


async def test_reconcile_links_relations_and_marks_revoked(settings, database, sources) -> None:  # noqa: ANN001
    # the revoked regulation exists with unknown status
    await create_document(database, sources, source_key="ojk_regulasi", external_id="old", title="Lama",
                          document_number="38/POJK.03/2016", document_type="POJK", regulation_key="POJK:38:2016",
                          status="unknown")
    _, outcome, _ = await ingest(
        settings, database, sources, source_key="ojk_regulasi", external_id="POJK-30-2026",
        title="POJK 30 Tahun 2026", content=samples.pojk_html(), filename="regulation.html", kind_hint="html",
    )
    assert outcome.outcome == "new_version"
    async with database.session() as session:
        result = await repository.reconcile(session)
    assert result["relations_linked"] >= 1 and result["status_revoked"] == 1
    async with database.session() as session:
        old = await session.scalar(select(Document).where(Document.external_id == "old"))
        assert old.status == "revoked"
        assert old.status_basis.startswith("Dicabut oleh")


# -- embedding quota -----------------------------------------------------------------------------


async def test_quota_exhausted_defers_document_as_pending(settings, database, sources) -> None:  # noqa: ANN001
    processor = build_processor(settings, database)
    processor.embedder = QuotaAfter(allowed=0)
    document_id, outcome, _ = await ingest(
        settings, database, sources, source_key="ojk_regulasi", external_id="POJK-30-2026",
        title="POJK 30 Tahun 2026", content=samples.pojk_html(), filename="regulation.html", kind_hint="html",
        processor=processor,
    )
    assert outcome.outcome == "deferred" and outcome.stage == "embed"
    assert outcome.error.code == "embedding_quota_exhausted"
    async with database.session() as session:
        document = await session.get(Document, document_id)
        assert document.crawl_status == "pending"  # resumed by the next Update, not "failed"
        assert document.processing_error.startswith("[embed] Gemini daily embedding quota exhausted")
        assert document.source_metadata["downloads"]  # files are read back from storage next time
    assert await counts(database, document_id) == {"chunks": 0, "embeddings": 0, "versions": 0}


async def test_partial_embeddings_survive_a_failed_document(settings, database, sources) -> None:  # noqa: ANN001
    processor = build_processor(settings, database)
    processor.embedder = QuotaAfter(allowed=1)
    document_id, first, crawler = await ingest(
        settings, database, sources, source_key="ojk_regulasi", external_id="POJK-30-2026",
        title="POJK 30 Tahun 2026", content=samples.pojk_html(), filename="regulation.html", kind_hint="html",
        processor=processor,
    )
    assert first.outcome == "deferred"
    assert await cache_size(database) == 2  # the request that succeeded is kept

    resumed = await build_processor(settings, database).process(document_id, crawler=crawler, http=None)
    assert resumed.outcome == "new_version", resumed.error
    assert resumed.embeddings_reused == 2
    assert resumed.embeddings_generated == resumed.chunks_created - 2  # only the texts not embedded before
    assert await cache_size(database) == 0  # moved into chunk_embeddings with the document
    stored = await counts(database, document_id)
    assert stored == {"chunks": resumed.chunks_created, "embeddings": resumed.chunks_created, "versions": 1}
    async with database.session() as session:
        document = await session.get(Document, document_id)
        assert document.crawl_status == "completed" and "downloads" not in document.source_metadata


async def test_documents_to_process_orders_by_hierarchy(settings, database, sources, fake_llm) -> None:  # noqa: ANN001
    now = datetime.now(timezone.utc)
    ids = {}
    for name, document_type, year, age_days in [
        ("uu-2008", "UU", 2008, 30), ("kep", "KEP-DJP", 2024, 20), ("pmk", "PMK", 2023, 10), ("uu-2021", "UU", 2021, 5),
    ]:
        ids[name] = await create_document(
            database, sources, source_key="djp_peraturan", external_id=name, title=name,
            document_type=document_type, year=year, first_seen_at=now - timedelta(days=age_days),
        )
    service = IngestionService(
        settings=settings, database=database, storage=FileStorage(settings.storage_dir),
        embedder=HashingEmbedder(dimension=256), llm_client=fake_llm,
    )
    job = IngestionJob(job_type="initialize", params={})
    ordered = await service._documents_to_process(sources["djp_peraturan"].id, None, job)
    assert ordered == [ids["uu-2021"], ids["uu-2008"], ids["pmk"], ids["kep"]]


async def test_worker_stops_when_embedder_unavailable(tmp_path, database, sources, fake_llm) -> None:  # noqa: ANN001
    settings = make_settings(tmp_path, ingestion_concurrency=1)
    embedder = QuotaAfter(allowed=0)
    service = IngestionService(
        settings=settings, database=database, storage=FileStorage(settings.storage_dir),
        embedder=embedder, llm_client=fake_llm,
    )
    document_ids = [
        await create_document(database, sources, source_key="ojk_regulasi", external_id=f"doc-{index}",
                              title=f"POJK {index}")
        for index in range(3)
    ]
    job = await service.create_job("update")
    tracker = JobTracker(database, job.id)
    await tracker.start()
    crawler = FakeCrawler(settings, samples.pojk_html(), filename="regulation.html", kind_hint="html")
    await service._process_documents(None, document_ids, job, tracker, service.build_processor(), crawler=crawler)

    assert tracker.progress["deferred"] == 1 and tracker.progress["failed"] == 0
    assert tracker.progress["quota_exhausted_until"] == RESET
    assert "(resets 2026-09-28 07:00 UTC, midnight Pacific). 3 document(s) are pending" in (
        await service._quota_stop_message(tracker, "update")
    )
    async with database.session() as session:
        documents = {doc.id: doc for doc in (await session.execute(select(Document))).scalars()}
        errors = (await session.execute(select(IngestionError))).scalars().all()
    assert all(document.crawl_status == "pending" for document in documents.values())
    assert documents[document_ids[0]].processing_error.startswith("[embed]")
    assert documents[document_ids[1]].processing_error is None  # never started: the queue stopped
    assert documents[document_ids[2]].processing_error is None
    assert [(error.error_type, error.details) for error in errors] == [("embedding_quota_exhausted", {"retry_at": RESET})]


async def test_job_started_while_quota_is_exhausted_ends_with_the_reset_time(settings, database, fake_llm) -> None:  # noqa: ANN001
    embedder = QuotaAfter(allowed=0)
    embedder.exhausted_until = datetime.fromisoformat(RESET)
    service = IngestionService(
        settings=settings, database=database, storage=FileStorage(settings.storage_dir),
        embedder=embedder, llm_client=fake_llm,
    )
    job = await service.create_job("retry_failed")
    await service.run_job(job.id)
    async with database.session() as session:
        finished = await session.get(IngestionJob, job.id)
    assert finished.status == "completed_with_errors"
    assert finished.error_message.startswith("Embedding quota exhausted (resets 2026-09-28 07:00 UTC, midnight Pacific)")
    assert "run Retry failed after that time" in finished.error_message
    assert finished.progress["quota_exhausted_until"] == RESET


async def test_upload_while_quota_is_exhausted_fails_for_retry_instead_of_staying_pending(
    settings, database, sources, fake_llm
) -> None:
    # Update Vector DB never processes uploads, and a pending upload is rejected as a duplicate:
    # a queued upload must reach the pipeline, which marks it failed for Retry failed.
    embedder = QuotaAfter(allowed=0)
    embedder.exhausted_until = datetime.fromisoformat(RESET)
    storage = FileStorage(settings.storage_dir)
    service = IngestionService(
        settings=settings, database=database, storage=storage, embedder=embedder, llm_client=fake_llm,
    )
    digest, path = storage.save(samples.PMK_TEXT.encode(), "txt")
    document_id = await create_document(
        database, sources, source_key="upload_tax", external_id=digest, title="pmk.txt",
        source_metadata={"upload": {"path": path, "filename": "pmk.txt", "kind": "txt"}},
    )
    job = await service.create_job("upload", params={"document_id": str(document_id)})
    await service.run_job(job.id)
    async with database.session() as session:
        finished = await session.get(IngestionJob, job.id)
        document = await session.get(Document, document_id)
        errors = (await session.execute(select(IngestionError))).scalars().all()
    assert document.crawl_status == "failed" and document.processing_error.startswith("[embed]")
    assert [error.suggested_action for error in errors] == [
        "The embedding quota is exhausted: run Retry failed after it resets."
    ]
    assert finished.status == "completed_with_errors" and finished.progress["failed"] == 1
    assert finished.error_message == (
        "Embedding quota exhausted (resets 2026-09-28 07:00 UTC, midnight Pacific). "
        "1 document(s) are failed; run Retry failed after that time."
    )


async def test_progress_flush_after_finish_keeps_the_final_progress(database) -> None:
    # The heartbeat task may still be flushing an older snapshot when the job finishes.
    async with database.session() as session:
        job = IngestionJob(job_type="update", status="pending", stage="queued", params={}, progress={})
        session.add(job)
        await session.commit()
    tracker = JobTracker(database, job.id)
    await tracker.start()
    await tracker.set(processed=5)
    await tracker.finish("completed")
    tracker.progress["processed"] = 1
    await tracker.flush(force=True)
    async with database.session() as session:
        finished = await session.get(IngestionJob, job.id)
    assert finished.status == "completed" and finished.progress["processed"] == 5


async def test_migration_0003_removes_the_uploader_email_from_status_basis(database, sources) -> None:
    versions = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    path = versions / "0003_status_basis_without_uploader_email.py"
    spec = importlib.util.spec_from_file_location("migration_0003", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    bases = {
        "upload": "Ditetapkan oleh pengunggah (admin@example.com)",
        "copy": "Ditetapkan oleh pengunggah (admin@example.com) (salinan dari sumber lain)",
        "official": "Direktorat Jenderal Pajak: Berlaku",
    }
    ids = {
        key: await create_document(database, sources, source_key="upload_tax", external_id=key, title=key,
                                   status_basis=basis)
        for key, basis in bases.items()
    }
    async with database.session() as session:
        await session.execute(text(migration.REDACT_UPLOADER_EMAIL))
        await session.commit()
        stored = {key: (await session.get(Document, document_id)).status_basis for key, document_id in ids.items()}
    assert stored == {
        "upload": "Ditetapkan oleh pengunggah (administrator)",
        "copy": "Ditetapkan oleh pengunggah (administrator) (salinan dari sumber lain)",
        "official": "Direktorat Jenderal Pajak: Berlaku",
    }


async def test_job_left_running_by_a_restart_does_not_block_new_jobs(tmp_path, database, sources, fake_llm) -> None:  # noqa: ANN001
    from backend.core.errors import ConflictError

    settings = make_settings(tmp_path)
    service = IngestionService(
        settings=settings, database=database, storage=FileStorage(settings.storage_dir),
        embedder=HashingEmbedder(dimension=settings.embedding_dimension), llm_client=fake_llm,
    )
    document_id = await create_document(database, sources, source_key="ojk_regulasi", external_id="doc-1", title="POJK 1")
    live = await service.create_job("update")
    await JobTracker(database, live.id).start()  # heartbeat now: a live job still blocks
    with pytest.raises(ConflictError):
        await service.create_job("update")

    async with database.session() as session:  # the server restarted: the heartbeat goes stale
        job = await session.get(IngestionJob, live.id)
        job.heartbeat_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        await session.execute(text("UPDATE documents SET crawl_status = 'processing'"))
        await session.commit()
    queued = await service.create_job("retry_failed")
    async with database.session() as session:
        stale = await session.get(IngestionJob, live.id)
        document = await session.get(Document, document_id)
    assert stale.status == "interrupted" and document.crawl_status == "pending"

    # A queued job without a heartbeat yet is not mistaken for a dead one.
    with pytest.raises(ConflictError):
        await service.create_job("update")
    async with database.session() as session:
        assert (await session.get(IngestionJob, queued.id)).status == "pending"
