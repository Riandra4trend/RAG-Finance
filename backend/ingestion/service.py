"""Ingestion jobs: Initialize / Update Vector DB, retry failed documents, uploads.

A job runs in the background (``asyncio`` task in the API process, or synchronously
from the CLI) and persists its progress in ``ingestion_jobs`` so the UI can poll it.

Flow for ``initialize`` / ``update``::

    for each enabled source:
        discover listing  → upsert documents (new / changed / unchanged)
        mark removed      (only after a complete, error-free full crawl)
        process documents that are new, changed or due for re-verification
    embed chunks that lack vectors for the active embedding model (model change)
    reconcile relations and statuses

Jobs are resumable: every document carries its own ``crawl_status``, so a job that
was interrupted simply leaves unfinished documents ``pending`` for the next run.
Only one job can be active at a time (enforced by a partial unique index).

Documents are processed by legal hierarchy (UU/PERPU first, then PP, PERPRES, the
ministerial and regulator rules, ...; newest first within a type), so the core laws are
indexed before the embedding quota runs out. When it does, the job stops cleanly: the
remaining documents stay ``pending`` and the next Update continues after the reset.
"""

import asyncio
import contextlib
import logging
import shutil
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from backend.config.settings import Settings
from backend.core import error_codes as codes
from backend.core import messages
from backend.core.errors import AppError, ConflictError, NotFoundError
from backend.db.models import Document, IngestionJob, Source, utcnow
from backend.db.session import Database
from backend.embeddings.base import Embedder, EmbeddingQuotaExhausted
from backend.embeddings.rate_limit import QUOTA_TIMEZONE
from backend.ingestion import repository
from backend.ingestion.chunking import LegalChunker
from backend.ingestion.http import PoliteHttpClient
from backend.ingestion.parsing import DocumentParser
from backend.ingestion.pipeline import DocumentProcessor, ProcessOutcome
from backend.ingestion.storage import FileStorage
from backend.ingestion.summarize import LlmSummarizer
from backend.llm.openrouter import OpenRouterClient
from backend.retrieval.vector_index import VectorIndexSpec, ensure_vector_index
from backend.sources.base import KnownDocuments, SourceDefinition
from backend.sources.registry import SOURCES, crawlable_sources

logger = logging.getLogger(__name__)

JOB_TYPES = ("initialize", "update", "retry_failed", "upload", "reindex")
ACTIVE_STATUSES = ("pending", "running")
STALE_AFTER = timedelta(minutes=3)

PROGRESS_KEYS = (
    "sources_total", "sources_done", "source_errors", "discovered", "new", "changed", "unchanged_listing", "removed",
    "to_process", "processed", "new_versions", "unchanged", "skipped", "failed", "deferred",
    "downloaded", "parsed", "chunked", "embedded", "indexed",
    "chunks_created", "embeddings_generated", "embeddings_reused",
)
_STAGE_COUNTERS = {"parse": "downloaded", "chunk": "parsed", "embed": "chunked", "index": "embedded"}

# Processing order by legal hierarchy: the laws everything else implements come first.
DOCUMENT_TYPE_PRIORITY: dict[str, int] = {
    "UUD": 0, "UU": 0, "PERPU": 0,
    "PP": 1,
    "PERPRES": 2, "KEPPRES": 2,
    "PMK": 3, "POJK": 3, "PBI": 3,
    "PER-DJP": 4, "PADK": 4, "PADG": 4, "PDK": 4, "PDG": 4,
    "SE-DJP": 5, "SEOJK": 5, "SEBI": 5,
    "KMK": 6, "KEP-DJP": 6, "INS-DJP": 6, "INPRES": 6, "BAPEPAM": 6,
}
_UNRANKED = 7


def document_priority(document_type: str | None) -> int:
    return DOCUMENT_TYPE_PRIORITY.get((document_type or "").upper(), _UNRANKED)


def processing_order() -> tuple[Any, ...]:
    """ORDER BY: hierarchy, in-force before revoked, newest year first, discovery order."""
    return (
        case(DOCUMENT_TYPE_PRIORITY, value=Document.document_type, else_=_UNRANKED),
        case((Document.status.in_(("revoked", "inactive")), 1), else_=0),
        Document.year.desc().nulls_last(),
        Document.first_seen_at.asc(),
    )


def empty_progress() -> dict[str, Any]:
    progress: dict[str, Any] = {key: 0 for key in PROGRESS_KEYS}
    progress.update({"current_source": None, "reconcile": None, "warnings": []})
    return progress


class JobTracker:
    """Buffers progress counters and flushes them to the job row periodically."""

    def __init__(self, database: Database, job_id: uuid.UUID) -> None:
        self.database = database
        self.job_id = job_id
        self.progress = empty_progress()
        self._last_flush = 0.0
        self._cancel_checked = 0.0
        self._cancelled = False
        self._lock = asyncio.Lock()

    async def start(self) -> IngestionJob:
        async with self.database.session() as session:
            job = await session.get(IngestionJob, self.job_id)
            if job is None:
                raise NotFoundError(messages.JOB_NOT_FOUND)
            job.status = "running"
            job.stage = "starting"
            job.started_at = utcnow()
            job.heartbeat_at = utcnow()
            job.progress = self.progress
            await session.commit()
            return job

    async def incr(self, **counts: int) -> None:
        async with self._lock:
            for key, value in counts.items():
                self.progress[key] = int(self.progress.get(key, 0)) + value
        await self.flush()

    async def set(self, **values: Any) -> None:
        async with self._lock:
            self.progress.update(values)
        await self.flush(force=True)

    async def stage(self, stage: str, **values: Any) -> None:
        async with self._lock:
            self.progress.update(values)
        await self.flush(force=True, stage=stage)

    async def source_stage(self, source_key: str, stage: str) -> None:
        """Per-source stage (sources may run concurrently); the job stage follows the busiest."""
        async with self._lock:
            stages = dict(self.progress.get("source_stages") or {})
            stages[source_key] = stage
            self.progress["source_stages"] = stages
            order = ["discovering", "checking_changes", "processing", "done", "failed"]
            active = [value for value in stages.values() if value not in {"done", "failed"}]
            job_stage = min(active, key=order.index) if active else "processing"
        await self.flush(force=True, stage=job_stage)

    async def flush(self, *, force: bool = False, stage: str | None = None) -> None:
        now = time.monotonic()
        if not force and now - self._last_flush < 1.5:
            return
        self._last_flush = now
        async with self.database.session() as session:
            values: dict[str, Any] = {"progress": dict(self.progress), "heartbeat_at": utcnow()}
            if stage is not None:
                values["stage"] = stage
            # Only while active: a keepalive flush still in flight when finish() commits must not
            # overwrite the final progress with its older snapshot.
            await session.execute(
                update(IngestionJob)
                .where(IngestionJob.id == self.job_id, IngestionJob.status.in_(ACTIVE_STATUSES))
                .values(**values)
            )
            await session.commit()

    async def keepalive(self, interval: float = 30.0) -> None:
        """Refresh ``heartbeat_at`` while workers wait on the embedding quota without
        progress events, so a live job is never mistaken for a dead one (``STALE_AFTER``)."""
        while True:
            await asyncio.sleep(interval)
            try:
                await self.flush(force=True)
            except Exception:
                logger.warning("job_heartbeat_failed", exc_info=True, extra={"job_id": str(self.job_id)})

    async def cancelled(self) -> bool:
        if self._cancelled:
            return True
        now = time.monotonic()
        if now - self._cancel_checked < 2.0:
            return False
        self._cancel_checked = now
        async with self.database.session() as session:
            value = await session.scalar(
                select(IngestionJob.cancel_requested).where(IngestionJob.id == self.job_id)
            )
        self._cancelled = bool(value)
        return self._cancelled

    async def finish(self, status: str, error: str | None = None) -> None:
        async with self.database.session() as session:
            await session.execute(
                update(IngestionJob)
                .where(IngestionJob.id == self.job_id)
                .values(
                    status=status,
                    stage="completed" if status.startswith("completed") else status,
                    progress=dict(self.progress),
                    error_message=error,
                    finished_at=utcnow(),
                    heartbeat_at=utcnow(),
                )
            )
            await session.commit()


class IngestionService:
    def __init__(
        self,
        *,
        settings: Settings,
        database: Database,
        storage: FileStorage,
        embedder: Embedder,
        llm_client: OpenRouterClient,
    ) -> None:
        self.settings = settings
        self.database = database
        self.storage = storage
        self.embedder = embedder
        self.llm_client = llm_client
        self._tasks: set[asyncio.Task[None]] = set()

    def build_processor(self) -> DocumentProcessor:
        settings = self.settings
        return DocumentProcessor(
            settings=settings,
            database=self.database,
            storage=self.storage,
            parser=DocumentParser(settings),
            chunker=LegalChunker(
                target_tokens=settings.chunk_target_tokens,
                max_tokens=settings.chunk_max_tokens,
                min_tokens=settings.chunk_min_tokens,
                overlap_tokens=settings.chunk_overlap_tokens,
            ),
            embedder=self.embedder,
            summarizer=LlmSummarizer(settings, self.llm_client),
        )

    # -- job lifecycle -------------------------------------------------------------------

    async def create_job(
        self, job_type: str, *, params: dict[str, Any] | None = None, requested_by: uuid.UUID | None = None
    ) -> IngestionJob:
        if job_type not in JOB_TYPES:
            raise AppError(messages.UNKNOWN_JOB_TYPE.format(job_type=job_type), code=codes.INVALID_JOB_TYPE)
        # A job whose server stopped (stale heartbeat) must not block new jobs forever.
        await self.mark_interrupted_jobs(at_startup=False)
        async with self.database.session() as session:
            active = await session.scalar(
                select(IngestionJob).where(IngestionJob.status.in_(ACTIVE_STATUSES)).limit(1)
            )
            if active is not None:
                raise ConflictError(
                    messages.JOB_ALREADY_RUNNING,
                    details={"job_id": str(active.id), "job_type": active.job_type},
                    suggested_action=messages.JOB_ALREADY_RUNNING_ACTION,
                )
            job = IngestionJob(
                job_type=job_type,
                status="pending",
                stage="queued",
                params=params or {},
                progress=empty_progress(),
                requested_by=requested_by,
            )
            session.add(job)
            try:
                await session.commit()
            except IntegrityError as exc:  # raced with another worker
                raise ConflictError(messages.JOB_ALREADY_RUNNING) from exc
            return job

    def start_in_background(self, job_id: uuid.UUID) -> None:
        task = asyncio.create_task(self.run_job(job_id), name=f"ingestion-{job_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def request_cancel(self, job_id: uuid.UUID) -> IngestionJob:
        async with self.database.session() as session:
            job = await session.get(IngestionJob, job_id)
            if job is None:
                raise NotFoundError(messages.JOB_NOT_FOUND)
            if job.status in ACTIVE_STATUSES:
                job.cancel_requested = True
                await session.commit()
            return job

    async def mark_interrupted_jobs(self, *, at_startup: bool = True) -> int:
        """Close jobs whose worker died (stale heartbeat) and reset their documents.

        At start-up no job of this process has begun, so one without a heartbeat is dead too;
        later, a job without a heartbeat may just be queued, so only an old one is.
        """
        cutoff = utcnow() - STALE_AFTER
        never_beat = IngestionJob.heartbeat_at.is_(None)
        if not at_startup:
            never_beat = and_(never_beat, IngestionJob.created_at < cutoff)
        async with self.database.session() as session:
            result = await session.execute(
                update(IngestionJob)
                .where(
                    IngestionJob.status.in_(ACTIVE_STATUSES),
                    or_(never_beat, IngestionJob.heartbeat_at < cutoff),
                )
                .values(
                    status="interrupted",
                    finished_at=utcnow(),
                    error_message="The server stopped while this job was running. Run Update to resume.",
                )
            )
            interrupted = result.rowcount or 0
            active = await session.scalar(
                select(IngestionJob.id).where(IngestionJob.status.in_(ACTIVE_STATUSES)).limit(1)
            )
            if active is None:
                await session.execute(
                    update(Document).where(Document.crawl_status == "processing").values(crawl_status="pending")
                )
            await session.commit()
            return interrupted

    def schedule_stale_check(self) -> None:
        """A job that was running when the server restarted still has a fresh heartbeat at
        start-up; close it once the heartbeat is stale, so it does not show as running."""

        async def check() -> None:
            await asyncio.sleep(STALE_AFTER.total_seconds() + 15)
            try:
                interrupted = await self.mark_interrupted_jobs(at_startup=False)
            except Exception:
                logger.warning("stale_job_check_failed", exc_info=True)
                return
            if interrupted:
                logger.warning("ingestion_jobs_interrupted", extra={"count": interrupted})

        task = asyncio.create_task(check(), name="ingestion-stale-check")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # -- execution ----------------------------------------------------------------------

    async def run_job(self, job_id: uuid.UUID) -> None:
        tracker = JobTracker(self.database, job_id)
        heartbeat: asyncio.Task[None] | None = None
        try:
            job = await tracker.start()
            heartbeat = asyncio.create_task(tracker.keepalive(), name=f"ingestion-heartbeat-{job_id}")
            async with self.database.session() as session:
                sources = await repository.sync_sources(session, self.settings)
                await ensure_vector_index(
                    session,
                    spec=VectorIndexSpec(self.embedder.model_key, self.embedder.dimension),
                    provider=self.embedder.provider,
                    model=self.embedder.model,
                )
                await session.commit()
            processor = self.build_processor()
            params = job.params or {}

            if job.job_type in {"initialize", "update"}:
                selected = self._selected_sources(params)
                await tracker.set(sources_total=len(selected))

                async def run_source(definition: SourceDefinition) -> None:
                    if await tracker.cancelled():
                        return
                    try:
                        await self._sync_source(definition, sources[definition.key], job, tracker, processor)
                        await tracker.source_stage(definition.key, "done")
                    except Exception as exc:  # one source failing must not stop the others
                        logger.exception("source_sync_failed", extra={"source": definition.key})
                        await tracker.source_stage(definition.key, "failed")
                        await tracker.incr(source_errors=1)
                        async with self.database.session() as session:
                            await repository.record_error(
                                session, job_id=job.id, document_id=None, source_key=definition.key,
                                stage=getattr(exc, "stage", None) or "discover",
                                error_type=getattr(exc, "code", type(exc).__name__),
                                message=_recorded_message(exc),
                                suggested_action=getattr(exc, "suggested_action", None),
                                url=definition.base_url,
                            )
                            await session.commit()
                    await tracker.incr(sources_done=1)

                if self.settings.ingestion_parallel_sources:
                    await asyncio.gather(*(run_source(definition) for definition in selected))
                else:
                    for definition in selected:
                        await run_source(definition)
            elif job.job_type == "retry_failed":
                async with self.database.session() as session:
                    rows = await session.execute(
                        select(Document.id, Source.key)
                        .join(Source)
                        .where(Document.crawl_status == "failed")
                        # tax sources first (dicts keep insertion order), then by hierarchy
                        .order_by(case((Source.domain == "tax", 0), else_=1), *processing_order())
                    )
                    by_source: dict[str, list[uuid.UUID]] = {}
                    for document_id, source_key in rows.all():
                        by_source.setdefault(source_key, []).append(document_id)
                await tracker.set(sources_total=len(by_source))
                for source_key, document_ids in by_source.items():
                    await self._process_documents(
                        SOURCES.get(source_key), document_ids, job, tracker, processor, force=True
                    )
                    await tracker.incr(sources_done=1)
            elif job.job_type == "upload":
                document_id = uuid.UUID(str(params["document_id"]))
                async with self.database.session() as session:
                    source_key = await session.scalar(
                        select(Source.key).join(Document).where(Document.id == document_id)
                    )
                await self._process_documents(
                    SOURCES.get(source_key or ""), [document_id], job, tracker, processor, force=True
                )

            if not await tracker.cancelled():
                if self.embedder.unavailable_until() is None:
                    await tracker.stage("embedding")
                    try:
                        generated, reused = await processor.embed_missing(should_stop=tracker.cancelled)
                    except EmbeddingQuotaExhausted as exc:
                        await self._note_quota_exhausted(exc, None, None, job, tracker)
                    else:
                        await tracker.incr(embeddings_generated=generated, embeddings_reused=reused)
                await tracker.stage("reconciling")
                async with self.database.session() as session:
                    summary = await repository.reconcile(session)
                await tracker.set(reconcile=summary)

            unavailable_until = self.embedder.unavailable_until()
            if unavailable_until is not None and "quota_exhausted_until" not in tracker.progress:
                # The quota was already gone when the job started: nothing was deferred.
                await tracker.set(quota_exhausted_until=unavailable_until.isoformat())

            if await tracker.cancelled():
                await tracker.finish("cancelled")
            elif "quota_exhausted_until" in tracker.progress:
                await tracker.finish(
                    "completed_with_errors", error=await self._quota_stop_message(tracker, job.job_type)
                )
            elif tracker.progress.get("failed") or tracker.progress.get("source_errors"):
                await tracker.finish("completed_with_errors")
            else:
                await tracker.finish("completed")
        except Exception as exc:
            logger.exception("ingestion_job_failed", extra={"job_id": str(job_id)})
            message = _recorded_message(exc)
            try:
                await tracker.finish("failed", error=message)
            except Exception:
                logger.exception("ingestion_job_finish_failed", extra={"job_id": str(job_id)})
        finally:
            if heartbeat is not None:
                heartbeat.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await heartbeat

    def _selected_sources(self, params: dict[str, Any]) -> list[SourceDefinition]:
        requested = params.get("sources") or self.settings.sources_enabled
        return crawlable_sources([key for key in requested if key in self.settings.sources_enabled])

    async def _sync_source(
        self,
        definition: SourceDefinition,
        source: Source,
        job: IngestionJob,
        tracker: JobTracker,
        processor: DocumentProcessor,
    ) -> None:
        params = job.params or {}
        limit = params.get("max_documents_per_source")
        full = job.job_type == "initialize" or bool(params.get("full_scan"))
        await tracker.source_stage(definition.key, "discovering")
        async with self.database.session() as session:
            known = KnownDocuments(await repository.known_listing_hashes(session, source.id))
            db_source = await session.get(Source, source.id)
            assert db_source is not None
            db_source.crawl_status = "running"
            db_source.last_crawled_at = utcnow()
            await session.commit()

        http = PoliteHttpClient(self.settings, allowed_hosts=set(definition.allowed_hosts))
        assert definition.crawler_class is not None
        crawler = definition.crawler_class(self.settings, http)
        seen: set[str] = set()
        discovery_error: AppError | Exception | None = None
        try:
            batch: list = []
            async for discovered in crawler.discover(known=known, full=full, limit=limit):
                seen.add(discovered.external_id)
                batch.append(discovered)
                if len(batch) >= 50:
                    await self._upsert_batch(batch, source, definition, tracker)
                    batch = []
                if await tracker.cancelled():
                    break
            if batch:
                await self._upsert_batch(batch, source, definition, tracker)
        except Exception as exc:  # discovery failure must not stop other sources
            discovery_error = exc
            logger.warning("discovery_failed", extra={"source": definition.key, "error": str(exc)}, exc_info=True)
            async with self.database.session() as session:
                await repository.record_error(
                    session,
                    job_id=job.id,
                    document_id=None,
                    source_key=definition.key,
                    stage="discover",
                    error_type=getattr(exc, "code", type(exc).__name__),
                    message=_recorded_message(exc),
                    suggested_action=getattr(exc, "suggested_action", None) or messages.SOURCE_UNREACHABLE_ACTION,
                    url=definition.base_url,
                )
                await session.commit()
            await tracker.incr(source_errors=1)

        await tracker.source_stage(definition.key, "checking_changes")
        removed = 0
        complete = discovery_error is None and full and limit is None and not await tracker.cancelled()
        async with self.database.session() as session:
            if complete:
                removed = await repository.mark_removed(session, source_id=source.id, seen_external_ids=seen)
            db_source = await session.get(Source, source.id)
            assert db_source is not None
            db_source.crawl_status = "failed" if discovery_error else "completed"
            db_source.last_error = str(getattr(discovery_error, "message", discovery_error)) if discovery_error else None
            if discovery_error is None:
                db_source.last_success_at = utcnow()
                db_source.last_discovered_count = len(seen)
            await session.commit()
        if removed:
            await tracker.incr(removed=removed)

        try:
            document_ids = await self._documents_to_process(source.id, seen if limit else None, job)
            await self._process_documents(
                definition, document_ids, job, tracker, processor, crawler=crawler, http=http
            )
        finally:
            await http.aclose()

    async def _upsert_batch(self, batch: list, source: Source, definition: SourceDefinition, tracker: JobTracker) -> None:
        counts = {"new": 0, "changed": 0, "unchanged_listing": 0}
        async with self.database.session() as session:
            for discovered in batch:
                change = await repository.upsert_discovered(
                    session, source=source, definition=definition, discovered=discovered
                )
                counts["unchanged_listing" if change == "unchanged" else change] += 1
            await session.commit()
        await tracker.incr(discovered=len(batch), **counts)

    async def _documents_to_process(
        self, source_id: int, restrict_to: set[str] | None, job: IngestionJob
    ) -> list[uuid.UUID]:
        params = job.params or {}
        statuses = ["pending"]
        if params.get("include_failed") or job.job_type == "initialize":
            statuses.append("failed")
        if params.get("reprocess"):  # rebuild chunks after a parser/chunker upgrade
            statuses.extend(["completed", "failed"])
        async with self.database.session() as session:
            statement = select(Document.id).where(
                Document.source_id == source_id, Document.crawl_status.in_(statuses)
            )
            if restrict_to is not None:
                statement = statement.where(Document.external_id.in_(restrict_to))
            ids = list((await session.execute(statement.order_by(*processing_order()))).scalars())
            if job.job_type == "update" and restrict_to is None:
                cutoff = utcnow() - timedelta(days=self.settings.crawler_recheck_after_days)
                recheck = await session.execute(
                    select(Document.id)
                    .where(
                        Document.source_id == source_id,
                        Document.crawl_status == "completed",
                        Document.last_crawled_at < cutoff,
                    )
                    .order_by(Document.last_crawled_at)
                    .limit(int(params.get("recheck_limit", 25)))
                )
                ids.extend(recheck.scalars())
        return ids

    async def _process_documents(
        self,
        definition: SourceDefinition | None,
        document_ids: list[uuid.UUID],
        job: IngestionJob,
        tracker: JobTracker,
        processor: DocumentProcessor,
        *,
        crawler=None,  # type: ignore[no-untyped-def]
        http: PoliteHttpClient | None = None,
        force: bool = False,
    ) -> None:
        if not document_ids:
            return
        own_http = http is None and definition is not None and definition.crawler_class is not None
        if own_http:
            assert definition is not None and definition.crawler_class is not None
            http = PoliteHttpClient(self.settings, allowed_hosts=set(definition.allowed_hosts))
            crawler = definition.crawler_class(self.settings, http)
        if definition is not None:
            await tracker.source_stage(definition.key, "processing")
        else:
            await tracker.stage("processing")
        await tracker.incr(to_process=len(document_ids))
        queue: asyncio.Queue[uuid.UUID] = asyncio.Queue()
        for document_id in document_ids:
            queue.put_nowait(document_id)
        force = force or bool((job.params or {}).get("force"))

        async def worker() -> None:
            while not queue.empty():
                if await tracker.cancelled():
                    return
                # Embedding quota exhausted: the rest of the queue stays pending for the next run.
                # An upload still goes through the pipeline, which marks it failed for Retry failed:
                # Update Vector DB never processes uploads, so a pending one would be stranded.
                if self.embedder.unavailable_until() is not None and job.job_type != "upload":
                    return
                if not self._enough_disk():
                    await self._report_low_disk(job, definition, tracker)
                    return
                try:
                    document_id = queue.get_nowait()
                except asyncio.QueueEmpty:  # another worker took the last one during the awaits above
                    return

                async def on_stage(stage: str) -> None:
                    counter = _STAGE_COUNTERS.get(stage)
                    if counter:
                        await tracker.incr(**{counter: 1})

                outcome = await processor.process(
                    document_id, crawler=crawler, http=http, force=force, on_stage=on_stage
                )
                await self._record_outcome(outcome, document_id, definition, job, tracker)

        try:
            workers = [asyncio.create_task(worker()) for _ in range(max(1, self.settings.ingestion_concurrency))]
            await asyncio.gather(*workers)
        finally:
            if own_http and http is not None:
                await http.aclose()

    def _enough_disk(self) -> bool:
        root = Path(self.settings.storage_dir)
        probe = root if root.exists() else Path.cwd()
        free_mb = shutil.disk_usage(probe).free / 1_048_576
        return free_mb >= self.settings.ingestion_min_free_disk_mb

    async def _report_low_disk(
        self, job: IngestionJob, definition: SourceDefinition | None, tracker: JobTracker
    ) -> None:
        async with tracker._lock:
            if tracker.progress.get("low_disk"):
                return
            tracker.progress["low_disk"] = True
        await tracker.incr(source_errors=1)
        async with self.database.session() as session:
            await repository.record_error(
                session,
                job_id=job.id,
                document_id=None,
                source_key=definition.key if definition else None,
                stage="index",
                error_type="low_disk_space",
                message=(
                    f"Processing paused: less than {self.settings.ingestion_min_free_disk_mb} MB of free disk space."
                ),
                suggested_action=(
                    "Free disk space (or set STORAGE_RETAIN_DOWNLOADS=false), then run Update Vector DB to resume."
                ),
            )
            await session.commit()

    async def _note_quota_exhausted(
        self,
        error: EmbeddingQuotaExhausted,
        document_id: uuid.UUID | None,
        definition: SourceDefinition | None,
        job: IngestionJob,
        tracker: JobTracker,
    ) -> None:
        """Record the quota stop once per job; the first error carries the provider's details."""
        async with tracker._lock:
            if "quota_exhausted_until" in tracker.progress:
                return
            tracker.progress["quota_exhausted_until"] = error.details.get("retry_at")
        await tracker.flush(force=True)
        async with self.database.session() as session:
            url = await session.scalar(select(Document.url).where(Document.id == document_id)) if document_id else None
            await repository.record_error(
                session,
                job_id=job.id,
                document_id=document_id,
                source_key=definition.key if definition else None,
                stage=error.stage or "embed",
                error_type=error.code,
                message=error.message,
                suggested_action=error.suggested_action,
                url=url,
                details=error.details,
            )
            await session.commit()

    async def _quota_stop_message(self, tracker: JobTracker, job_type: str = "update") -> str:
        async with self.database.session() as session:
            rows = await session.execute(
                select(Document.crawl_status, func.count())
                .where(Document.crawl_status.in_(("pending", "failed")))
                .group_by(Document.crawl_status)
            )
            counts = dict(rows.all())
        pending, failed = counts.get("pending", 0), counts.get("failed", 0)
        retry_at = tracker.progress.get("quota_exhausted_until")
        if retry_at:
            with contextlib.suppress(ValueError):
                when = datetime.fromisoformat(retry_at)
                retry_at = f"{when:%Y-%m-%d %H:%M} UTC"
                if when.astimezone(QUOTA_TIMEZONE).strftime("%H:%M") == "00:00":
                    retry_at += ", midnight Pacific"
            reason, later = f"resets {retry_at}", "after that time"
        else:
            reason, later = "the provider kept answering HTTP 429", "later"
        if job_type in {"retry_failed", "upload"}:
            # Retry failed resumes uploads and the documents it never reached (they stay failed);
            # documents of official sources deferred on the quota are pending, for Update Vector DB.
            action = f"{failed} document(s) are failed; run Retry failed {later}"
            if pending:
                action += f", and Update Vector DB for the {pending} pending document(s)"
        else:
            action = f"{pending} document(s) are pending; run Update Vector DB {later}"
        return f"Embedding quota exhausted ({reason}). {action}."

    async def _record_outcome(
        self,
        outcome: ProcessOutcome,
        document_id: uuid.UUID,
        definition: SourceDefinition | None,
        job: IngestionJob,
        tracker: JobTracker,
    ) -> None:
        counts: dict[str, int] = {"processed": 1}
        if outcome.outcome == "new_version":
            counts.update(new_versions=1, indexed=1, chunks_created=outcome.chunks_created)
        elif outcome.outcome == "unchanged":
            counts.update(unchanged=1, downloaded=1)
        elif outcome.outcome == "skipped":
            counts["skipped"] = 1
        elif outcome.outcome == "deferred":
            counts["deferred"] = 1
        else:
            counts["failed"] = 1
        counts["embeddings_generated"] = outcome.embeddings_generated
        counts["embeddings_reused"] = outcome.embeddings_reused
        await tracker.incr(**counts)
        if outcome.warnings:
            warnings = list(tracker.progress.get("warnings", []))[-20:]
            warnings.extend(outcome.warnings[:3])
            await tracker.set(warnings=warnings[-25:])
        if outcome.outcome == "deferred" and isinstance(outcome.error, EmbeddingQuotaExhausted):
            await self._note_quota_exhausted(outcome.error, document_id, definition, job, tracker)
        elif outcome.error is not None:
            async with self.database.session() as session:
                url = await session.scalar(select(Document.url).where(Document.id == document_id))
                await repository.record_error(
                    session,
                    job_id=job.id,
                    document_id=document_id,
                    source_key=definition.key if definition else None,
                    stage=outcome.stage or "unknown",
                    error_type=outcome.error.code,
                    message=outcome.error.message,
                    suggested_action=outcome.error.suggested_action,
                    url=url,
                    details=outcome.error.details,
                )
                await session.commit()


def _recorded_message(exc: BaseException) -> str:
    """What an ingestion error record or a failed job shows the administrator: an AppError's own
    message, else the exception type only (its text may carry URLs or SQL; it is in the log)."""
    if isinstance(exc, AppError):
        return exc.message
    return messages.INGESTION_UNEXPECTED_ERROR.format(error_type=type(exc).__name__)
