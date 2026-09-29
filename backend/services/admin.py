"""Admin dashboard aggregates: corpus, vector index, jobs, query analytics, cost."""

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.container import Container
from backend.db.models import (
    ChunkEmbedding,
    Document,
    DocumentChunk,
    EmbeddingModelRecord,
    IngestionJob,
    Message,
    RetrievalLog,
    utcnow,
)
from backend.services.resources import sources_with_stats


async def vector_index_status(session: AsyncSession, container: Container) -> dict[str, Any]:
    model_key = container.embedder.model_key
    total_chunks = int(await session.scalar(select(func.count(DocumentChunk.id))) or 0)
    embedded = int(
        await session.scalar(
            select(func.count(ChunkEmbedding.chunk_id)).where(ChunkEmbedding.model_key == model_key)
        )
        or 0
    )
    record = await session.get(EmbeddingModelRecord, model_key)
    others = (
        await session.execute(
            select(ChunkEmbedding.model_key, func.count(ChunkEmbedding.chunk_id))
            .where(ChunkEmbedding.model_key != model_key)
            .group_by(ChunkEmbedding.model_key)
        )
    ).all()
    missing = max(0, total_chunks - embedded)
    return {
        "initialized": embedded > 0,
        "embedding_model": model_key,
        "embedding_dimension": container.embedder.dimension,
        "embedded_chunks": embedded,
        "total_chunks": total_chunks,
        "missing_embeddings": missing,
        "reindex_required": missing > 0 and total_chunks > 0,
        "index_type": record.index_type if record else None,
        "other_models": [{"model_key": key, "vectors": int(count)} for key, count in others],
    }


def job_dict(job: IngestionJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "job_type": job.job_type,
        "status": job.status,
        "stage": job.stage,
        "params": job.params or {},
        "progress": job.progress or {},
        "error_message": job.error_message,
        "cancel_requested": job.cancel_requested,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "heartbeat_at": job.heartbeat_at,
    }


async def admin_stats(session: AsyncSession, container: Container) -> dict[str, Any]:
    async def grouped(column) -> dict[str, int]:  # type: ignore[no-untyped-def]
        rows = await session.execute(select(column, func.count(Document.id)).group_by(column))
        return {str(key): int(count) for key, count in rows.all()}

    week_ago = utcnow() - timedelta(days=7)
    jobs = (
        await session.execute(select(IngestionJob).order_by(IngestionJob.created_at.desc()).limit(10))
    ).scalars().all()
    active = next((job for job in jobs if job.status in {"pending", "running"}), None)
    last_sync = await session.scalar(
        select(func.max(IngestionJob.finished_at)).where(IngestionJob.status.like("completed%"))
    )
    queries_total = int(await session.scalar(select(func.count(RetrievalLog.id))) or 0)
    queries_week = int(
        await session.scalar(select(func.count(RetrievalLog.id)).where(RetrievalLog.created_at >= week_ago)) or 0
    )
    # Questions the indexed sources could not answer, including those answered from general knowledge.
    no_evidence = int(
        await session.scalar(
            select(func.count(RetrievalLog.id)).where(RetrievalLog.status.in_(("no_evidence", "general")))
        )
        or 0
    )
    aggregates = (
        await session.execute(
            select(
                func.avg(RetrievalLog.latency_ms),
                func.coalesce(func.sum(RetrievalLog.input_tokens), 0),
                func.coalesce(func.sum(RetrievalLog.output_tokens), 0),
                func.coalesce(func.sum(RetrievalLog.estimated_cost), 0.0),
            )
        )
    ).one()
    feedback = (
        await session.execute(
            select(Message.feedback_rating, func.count(Message.id))
            .where(Message.feedback_rating.is_not(None))
            .group_by(Message.feedback_rating)
        )
    ).all()
    feedback_counts = {int(rating): int(count) for rating, count in feedback}
    database_bytes = int(await session.scalar(text("SELECT pg_database_size(current_database())")) or 0)
    return {
        "documents": sum((await grouped(Document.domain)).values()),
        "documents_by_status": await grouped(Document.status),
        "documents_by_crawl_status": await grouped(Document.crawl_status),
        "documents_by_domain": await grouped(Document.domain),
        "chunks": int(await session.scalar(select(func.count(DocumentChunk.id))) or 0),
        "sources": await sources_with_stats(session),
        "vector_index": await vector_index_status(session, container),
        "last_sync_at": last_sync,
        "failed_documents": int(
            await session.scalar(select(func.count(Document.id)).where(Document.crawl_status == "failed")) or 0
        ),
        "active_job": job_dict(active) if active else None,
        "recent_jobs": [job_dict(job) for job in jobs],
        "llm_model": container.settings.llm_default_model,
        "llm_configured": container.llm.is_configured,
        "reranker": container.reranker.name,
        "storage_bytes": container.storage.usage_bytes(),
        "database_bytes": database_bytes,
        "queries_total": queries_total,
        "queries_last_7_days": queries_week,
        "no_evidence_rate": round(no_evidence / queries_total, 4) if queries_total else None,
        "avg_latency_ms": round(float(aggregates[0]), 1) if aggregates[0] is not None else None,
        "tokens_input": int(aggregates[1]),
        "tokens_output": int(aggregates[2]),
        "estimated_cost": round(float(aggregates[3]), 6),
        "feedback_positive": feedback_counts.get(1, 0),
        "feedback_negative": feedback_counts.get(-1, 0),
    }
