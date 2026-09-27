"""Retrieval orchestration.

    query analysis → embed query → vector search ┐
                                  keyword search ├→ merge → fuse (RRF) → feature scoring
               identifier / article lookup ─────┘        → rerank → select evidence
                                                          → succession links → trace
"""

import logging
import time
import uuid
from dataclasses import replace
from typing import Any

from backend.config.settings import Settings
from backend.db.session import Database
from backend.embeddings.base import Embedder
from backend.retrieval import context as ctx
from backend.retrieval import ranking, search
from backend.retrieval.query_understanding import QueryAnalysis, keyword_concepts
from backend.retrieval.rerank import NoopReranker, Reranker
from backend.retrieval.types import Candidate, RetrievalFilters, RetrievalResult
from backend.retrieval.vector_index import VectorIndexSpec, format_vector

logger = logging.getLogger(__name__)


class RetrievalService:
    def __init__(
        self,
        *,
        settings: Settings,
        database: Database,
        embedder: Embedder,
        reranker: Reranker | None = None,
    ) -> None:
        self.settings = settings
        self.database = database
        self.embedder = embedder
        self.reranker = reranker or NoopReranker()
        self.spec = VectorIndexSpec(embedder.model_key, embedder.dimension)

    async def retrieve(
        self,
        analysis: QueryAnalysis,
        *,
        filters: RetrievalFilters,
        use_reranker: bool = True,
    ) -> RetrievalResult:
        timings: dict[str, float] = {}
        started = time.perf_counter()

        mark = time.perf_counter()
        query_vector = format_vector(await self.embedder.embed_query(analysis.retrieval_query))
        timings["embed_query_ms"] = _ms(mark)

        concepts = keyword_concepts(analysis)
        pool: dict[uuid.UUID, Candidate] = {}
        other_domain_matches: list[dict[str, str]] = []
        mark = time.perf_counter()
        async with self.database.session() as session:
            vector_hits = await search.vector_search(
                session, spec=self.spec, query_vector=query_vector, filters=filters,
                limit=self.settings.retrieval_vector_candidates,
            )
            timings["vector_ms"] = _ms(mark)
            mark = time.perf_counter()
            keyword_hits = await search.keyword_search(
                session, fts_config=self.settings.fts_config, concepts=concepts, filters=filters,
                limit=self.settings.retrieval_keyword_candidates,
            )
            timings["keyword_ms"] = _ms(mark)

            for rank, (candidate, similarity) in enumerate(vector_hits, start=1):
                candidate.vector_rank = rank
                candidate.vector_similarity = similarity
                pool[candidate.chunk_id] = candidate
            for rank, (candidate, score) in enumerate(keyword_hits, start=1):
                existing = pool.setdefault(candidate.chunk_id, candidate)
                existing.keyword_rank = rank
                existing.keyword_score = score

            # Explicitly named regulations (e.g. "POJK 11/2016 Pasal 5") are looked up
            # by identifier so they are found even when the wording differs.
            mark = time.perf_counter()
            identifier_doc_ids: set[uuid.UUID] = set()
            if analysis.regulation_keys:
                matches = await search.documents_by_regulation_key(session, keys=analysis.regulation_keys)
                for document_id, key, domain in matches:
                    if domain == filters.domain:
                        identifier_doc_ids.add(document_id)
                    else:
                        other_domain_matches.append({"regulation_key": key, "domain": domain})
            if identifier_doc_ids:
                scoped = replace(filters, document_ids=list(identifier_doc_ids))
                articles = [f"Pasal {ref.article}" for ref in analysis.article_refs]
                for candidate in await search.article_chunks(
                    session, document_ids=list(identifier_doc_ids), articles=articles, filters=filters
                ):
                    existing = pool.setdefault(candidate.chunk_id, candidate)
                    existing.article_match = True
                scoped_vector = await search.vector_search(
                    session, spec=self.spec, query_vector=query_vector, filters=scoped, limit=12
                )
                for rank, (candidate, similarity) in enumerate(scoped_vector, start=1):
                    existing = pool.setdefault(candidate.chunk_id, candidate)
                    existing.vector_similarity = existing.vector_similarity or similarity
                    existing.vector_rank = existing.vector_rank or len(vector_hits) + rank
                # Words other than the regulation number find the right articles inside it.
                content_concepts = keyword_concepts(analysis, _strip_references(analysis))
                scoped_keyword = await search.keyword_search(
                    session, fts_config=self.settings.fts_config, concepts=content_concepts,
                    filters=scoped, limit=12,
                )
                for rank, (candidate, score) in enumerate(scoped_keyword, start=1):
                    existing = pool.setdefault(candidate.chunk_id, candidate)
                    existing.keyword_score = max(existing.keyword_score or 0.0, score)
                    existing.keyword_rank = min(existing.keyword_rank or 10_000, rank)
                for candidate in pool.values():
                    if candidate.document_id in identifier_doc_ids:
                        candidate.identifier_match = True
            timings["identifier_ms"] = _ms(mark)

        candidates = list(pool.values())
        ranking.fuse(pool, settings=self.settings)
        ranking.score_candidates(candidates, analysis, settings=self.settings)
        candidates.sort(key=lambda item: item.score, reverse=True)

        rerank_info: dict[str, Any] = {"provider": self.reranker.name, "applied": False}
        if use_reranker and not isinstance(self.reranker, NoopReranker) and candidates:
            mark = time.perf_counter()
            head = candidates[: self.settings.reranker_top_n]
            scores = await self.reranker.rerank(analysis.retrieval_query, head)
            timings["rerank_ms"] = _ms(mark)
            if scores is not None:
                ranking.apply_rerank(head, scores, weight=self.settings.reranker_weight)
                head.sort(key=lambda item: item.score, reverse=True)
                tail = candidates[len(head):]
                floor = min((item.score for item in head), default=0.0)
                for item in tail:  # keep reranked head above the un-reranked tail
                    item.score = min(item.score, floor - 1e-6)
                candidates = head + tail
                rerank_info["applied"] = True

        selection = ctx.select_evidence(candidates, analysis, settings=self.settings)
        sufficient = ctx.is_sufficient(selection.selected, analysis, settings=self.settings)
        # A regulation named explicitly but not indexed in this domain must not be
        # "answered" from other documents: the honest answer is that it is unavailable.
        missing_regulations = []
        if analysis.regulation_refs and not identifier_doc_ids:
            missing_regulations = [ref.label for ref in analysis.regulation_refs]
            sufficient = False
        evidence = ctx.number_evidence(selection.selected) if sufficient else []

        if evidence:
            async with self.database.session() as session:
                relations = await search.relations_for_documents(
                    session, list({item.candidate.document_id for item in evidence})
                )
            for item in evidence:
                item.relations = relations.get(item.candidate.document_id, [])

        timings["total_ms"] = _ms(started)
        trace = {
            "analysis": analysis.to_dict(),
            "filters": {
                "domain": filters.domain,
                "sources": filters.sources,
                "document_types": filters.document_types,
                "statuses": filters.statuses,
            },
            "keyword_queries": [
                {"tier": name, "tsquery": query} for name, query in search.build_concept_queries(concepts)
            ],
            "embedding_model": self.embedder.model_key,
            "timings": timings,
            "vector_candidates": [_brief(candidate) for candidate, _ in vector_hits[:25]],
            "keyword_candidates": [_brief(candidate) for candidate, _ in keyword_hits[:25]],
            "ranked": [_brief(candidate, full=True) for candidate in candidates[:30]],
            "rerank": rerank_info,
            "removed": selection.removed[:40],
            "selected": [_brief(candidate, full=True) for candidate in selection.selected],
            "other_domain_matches": other_domain_matches,
            "missing_regulations": missing_regulations,
            "is_sufficient": sufficient,
        }
        return RetrievalResult(
            evidence=evidence,
            candidates=candidates,
            is_sufficient=sufficient,
            context_tokens=selection.tokens if sufficient else 0,
            trace=trace,
            near_misses=[] if sufficient else candidates[:3],
        )


def _strip_references(analysis: QueryAnalysis) -> str:
    """The question without regulation numbers/article labels (for in-document search)."""
    text = analysis.original
    for ref in analysis.regulation_refs:
        if ref.raw:
            text = text.replace(ref.raw, " ")
    return text


def _brief(candidate: Candidate, *, full: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "chunk_id": str(candidate.chunk_id),
        "document_id": str(candidate.document_id),
        "document": candidate.document_number or candidate.title,
        "location": candidate.location,
        "source": candidate.source_key,
        "status": candidate.status,
        "vector_similarity": _round(candidate.vector_similarity),
        "keyword_score": _round(candidate.keyword_score),
    }
    if full:
        data.update(
            {
                "vector_rank": candidate.vector_rank,
                "keyword_rank": candidate.keyword_rank,
                "identifier_match": candidate.identifier_match,
                "features": candidate.features,
                "score": _round(candidate.score),
                "rerank_score": _round(candidate.rerank_score),
                "tokens": candidate.token_count,
                "preview": " ".join(candidate.text.split())[:240],
            }
        )
    return data


def _round(value: float | None) -> float | None:
    return round(value, 4) if value is not None else None


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)
