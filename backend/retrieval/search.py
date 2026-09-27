"""Hybrid search primitives on PostgreSQL: vector (pgvector HNSW), keyword (FTS) and
identifier (regulation number / article) lookups, all with metadata filters."""

import re
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.fts import validate_regconfig
from backend.retrieval.types import Candidate, RetrievalFilters
from backend.retrieval.vector_index import VectorIndexSpec

_CANDIDATE_COLUMNS = """
    dc.id AS chunk_id, dc.document_id, dc.chunk_index, dc.chunk_type, dc.heading, dc.text,
    dc.token_count, dc.article, dc.article_end, dc.paragraph, dc.clause, dc.hierarchy, dc.chapter,
    dc.page_start, dc.page_end, dc.file_url, dc.content_hash,
    d.title, d.subject, d.document_number, d.document_type, d.regulation_key, d.issuer, d.status,
    d.status_basis, d.effective_date, d.enactment_date, d.promulgation_date, d.year, d.url,
    d.document_url, d.domain, d.tags, s.key AS source_key, s.name AS source_name,
    s.source_type, s.authority_score AS authority
"""
_SAFE_TERM = re.compile(r"^[a-z0-9]+$")


def _filter_sql(filters: RetrievalFilters, params: dict[str, Any]) -> str:
    clauses = ["d.domain = :domain", "d.crawl_status <> 'removed'", "s.enabled"]
    params["domain"] = filters.domain
    if filters.sources:
        clauses.append("s.key = ANY(:sources)")
        params["sources"] = filters.sources
    if filters.document_types:
        clauses.append("d.document_type = ANY(:document_types)")
        params["document_types"] = filters.document_types
    if filters.statuses:
        clauses.append("d.status = ANY(:statuses)")
        params["statuses"] = filters.statuses
    if filters.document_ids:
        clauses.append("d.id = ANY(:document_ids)")
        params["document_ids"] = filters.document_ids
    if filters.year_from is not None:
        clauses.append("(d.year IS NULL OR d.year >= :year_from)")
        params["year_from"] = filters.year_from
    if filters.year_to is not None:
        clauses.append("(d.year IS NULL OR d.year <= :year_to)")
        params["year_to"] = filters.year_to
    return " AND ".join(clauses)


def _to_candidate(row: Any) -> Candidate:
    data = dict(row._mapping)
    data.pop("distance", None)
    data.pop("score", None)
    data["tags"] = data.get("tags") or {}
    return Candidate(**data)


async def vector_search(
    session: AsyncSession,
    *,
    spec: VectorIndexSpec,
    query_vector: str,
    filters: RetrievalFilters,
    limit: int,
) -> list[tuple[Candidate, float]]:
    params: dict[str, Any] = {"qvec": query_vector, "limit": limit}
    where = _filter_sql(filters, params)
    distance = spec.distance_sql("ce.embedding", ":qvec")
    # Iterative index scans (pgvector >= 0.8) keep scanning the HNSW graph until enough
    # rows survive the metadata filters; the outer query restores exact ordering.
    await session.execute(text("SET LOCAL hnsw.ef_search = 100"))
    await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    rows = await session.execute(
        text(
            f"""
            WITH knn AS MATERIALIZED (
                SELECT ce.chunk_id, {distance} AS distance
                FROM chunk_embeddings ce
                JOIN document_chunks dc ON dc.id = ce.chunk_id
                JOIN documents d ON d.id = dc.document_id
                JOIN sources s ON s.id = d.source_id
                WHERE ce.model_key = {spec.model_key_literal} AND {where}
                ORDER BY {distance}
                LIMIT :limit
            )
            SELECT {_CANDIDATE_COLUMNS}, knn.distance
            FROM knn
            JOIN document_chunks dc ON dc.id = knn.chunk_id
            JOIN documents d ON d.id = dc.document_id
            JOIN sources s ON s.id = d.source_id
            ORDER BY knn.distance
            """
        ),
        params,
    )
    return [(_to_candidate(row), 1.0 - float(row.distance)) for row in rows]


def build_tsquery(terms: list[list[str]]) -> str | None:
    """OR of sanitised terms; multi-word terms become phrase queries (``a <-> b``)."""
    parts: list[str] = []
    for words in terms:
        safe = [word for word in words if _SAFE_TERM.match(word)]
        if not safe:
            continue
        parts.append(" <-> ".join(safe) if len(safe) > 1 else safe[0])
    return " | ".join(f"({part})" for part in parts) if parts else None


def _concept_sql(concept: list[list[str]]) -> str | None:
    alternatives = []
    for words in concept:
        safe = [word for word in words if _SAFE_TERM.match(word)]
        if safe:
            alternatives.append(" <-> ".join(safe) if len(safe) > 1 else safe[0])
    if not alternatives:
        return None
    return "(" + " | ".join(dict.fromkeys(alternatives)) + ")"


def build_concept_queries(concepts: list[list[list[str]]]) -> list[tuple[str, str]]:
    """Precision-first cascade of tsqueries: all concepts, all-but-one, then any."""
    parts = [part for part in (_concept_sql(concept) for concept in concepts) if part]
    if not parts:
        return []
    queries: list[tuple[str, str]] = []
    core = parts[:6]
    queries.append(("all", " & ".join(core)))
    if len(core) >= 3:
        combos = [" & ".join(core[:index] + core[index + 1:]) for index in range(len(core))]
        queries.append(("all_but_one", " | ".join(f"({combo})" for combo in combos)))
    if len(parts) >= 2:
        queries.append(("any", " | ".join(parts)))
    return queries


async def keyword_search(
    session: AsyncSession,
    *,
    fts_config: str,
    concepts: list[list[list[str]]],
    filters: RetrievalFilters,
    limit: int,
) -> list[tuple[Candidate, float]]:
    """Full-text search that tightens before it loosens.

    Each tier only runs when the previous one found fewer than ``limit`` chunks; results
    of stricter tiers always rank above looser ones. Requiring several distinctive terms
    keeps result sets small (fast GIN lookups) and precise.
    """
    results: list[tuple[Candidate, float]] = []
    seen: set = set()
    for tier_index, (_name, tsquery) in enumerate(build_concept_queries(concepts)):
        rows = await _keyword_query(session, fts_config=fts_config, tsquery=tsquery, filters=filters, limit=limit)
        for candidate, score in rows:
            if candidate.chunk_id in seen:
                continue
            seen.add(candidate.chunk_id)
            # Stricter tiers dominate: shift scores so tier order is preserved.
            results.append((candidate, score + (2 - tier_index)))
        if len(results) >= limit:
            break
    return results[:limit]


async def _keyword_query(
    session: AsyncSession,
    *,
    fts_config: str,
    tsquery: str,
    filters: RetrievalFilters,
    limit: int,
) -> list[tuple[Candidate, float]]:
    config = validate_regconfig(fts_config)
    params: dict[str, Any] = {"tsq": tsquery, "limit": limit}
    where = _filter_sql(filters, params)
    rows = await session.execute(
        text(
            f"""
            SELECT {_CANDIDATE_COLUMNS}, ts_rank_cd(dc.search_vector, q, 32) AS score
            FROM document_chunks dc
            JOIN documents d ON d.id = dc.document_id
            JOIN sources s ON s.id = d.source_id,
                 to_tsquery('{config}'::regconfig, :tsq) q
            WHERE dc.search_vector @@ q AND {where}
            ORDER BY score DESC
            LIMIT :limit
            """
        ),
        params,
    )
    return [(_to_candidate(row), float(row.score)) for row in rows]


async def documents_by_regulation_key(
    session: AsyncSession, *, keys: list[str], domain: str | None = None
) -> list[tuple[uuid.UUID, str, str]]:
    """(document id, regulation key, domain) for exact identifier matches."""
    if not keys:
        return []
    params: dict[str, Any] = {"keys": keys}
    domain_sql = ""
    if domain:
        domain_sql = "AND d.domain = :domain"
        params["domain"] = domain
    rows = await session.execute(
        text(
            f"SELECT d.id, d.regulation_key, d.domain FROM documents d "
            f"WHERE d.regulation_key = ANY(:keys) AND d.crawl_status <> 'removed' {domain_sql}"
        ),
        params,
    )
    return [(row.id, row.regulation_key, row.domain) for row in rows]


async def article_chunks(
    session: AsyncSession,
    *,
    document_ids: list[uuid.UUID],
    articles: list[str],
    filters: RetrievalFilters,
    limit: int = 12,
) -> list[Candidate]:
    """Chunks of the given documents that belong to the requested articles."""
    if not document_ids or not articles:
        return []
    params: dict[str, Any] = {"doc_ids": document_ids, "articles": articles, "limit": limit}
    where = _filter_sql(filters, params)
    rows = await session.execute(
        text(
            f"""
            SELECT {_CANDIDATE_COLUMNS}
            FROM document_chunks dc
            JOIN documents d ON d.id = dc.document_id
            JOIN sources s ON s.id = d.source_id
            WHERE dc.document_id = ANY(:doc_ids) AND dc.article = ANY(:articles) AND {where}
            ORDER BY dc.chunk_type = 'body' DESC, dc.chunk_index
            LIMIT :limit
            """
        ),
        params,
    )
    return [_to_candidate(row) for row in rows]


async def relations_for_documents(
    session: AsyncSession, document_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[dict[str, str]]]:
    """Succession links in both directions (amends / amended by / revokes / revoked by)."""
    if not document_ids:
        return {}
    rows = await session.execute(
        text(
            """
            SELECT r.document_id AS doc, r.relation_type, r.target_reference AS ref,
                   t.document_number AS target_number, t.status AS target_status, 'outgoing' AS direction
            FROM document_relations r LEFT JOIN documents t ON t.id = r.target_document_id
            WHERE r.document_id = ANY(:ids)
              AND r.relation_type IN ('amends', 'revokes', 'partially_revokes', 'amended_by', 'revoked_by')
            UNION ALL
            SELECT r.target_document_id AS doc, r.relation_type, COALESCE(src.document_number, src.title) AS ref,
                   src.document_number AS target_number, src.status AS target_status, 'incoming' AS direction
            FROM document_relations r JOIN documents src ON src.id = r.document_id
            WHERE r.target_document_id = ANY(:ids)
              AND r.relation_type IN ('amends', 'revokes', 'partially_revokes')
            """
        ),
        {"ids": document_ids},
    )
    labels = {
        ("amends", "outgoing"): "Mengubah",
        ("revokes", "outgoing"): "Mencabut",
        ("partially_revokes", "outgoing"): "Mencabut sebagian",
        ("amended_by", "outgoing"): "Diubah oleh",
        ("revoked_by", "outgoing"): "Dicabut oleh",
        ("amends", "incoming"): "Diubah oleh",
        ("revokes", "incoming"): "Dicabut oleh",
        ("partially_revokes", "incoming"): "Dicabut sebagian oleh",
    }
    result: dict[uuid.UUID, list[dict[str, str]]] = {}
    for row in rows:
        label = labels.get((row.relation_type, row.direction))
        if label is None or row.doc is None:
            continue
        entry = {"relation": label, "reference": row.target_number or row.ref}
        bucket = result.setdefault(row.doc, [])
        if entry not in bucket:
            bucket.append(entry)
    return result
