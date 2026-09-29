"""Hybrid search primitives on PostgreSQL: vector (pgvector HNSW), keyword (FTS) and
identifier (regulation number / article) lookups, all with metadata filters."""

import logging
import re
import uuid
from dataclasses import dataclass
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
logger = logging.getLogger(__name__)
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


@dataclass
class LineageChunk:
    """A body chunk of an article in a target regulation's amendment lineage."""

    candidate: Candidate
    target_key: str  # the regulation whose article was asked for
    role: str  # "original" (the target's own wording) or "amending" (a linked regulation)
    # amending: the strongest link to the target's family (amends > partially_revokes > revokes);
    # a chunker host label "(mengubah X)" naming a family member counts as "amends"
    relation: str | None
    family: tuple[str, ...]  # the target and the regulations it amends (UU 36/2008 → UU 7/1983)


LINEAGE_ROWS_PER_TARGET = 150


async def amendment_lineage_chunks(
    session: AsyncSession,
    *,
    targets: list[tuple[str, str, int, str]],
    filters: RetrievalFilters,
    per_target: int = LINEAGE_ROWS_PER_TARGET,
) -> list[LineageChunk]:
    """Body chunks of the given articles in each target regulation and in the regulations
    that amend or revoke it (or a regulation it amends itself), in one indexed query.

    ``targets`` are ``(regulation key, article, year, host law key or "")`` in rank order;
    the host law (the chunker's "(mengubah X)" label on the evidence chunk) joins the
    target's family. Amending regulations older than the target's year are skipped.
    Links count from either side's relations ("A amends R" / "A revokes R" on A,
    "R amended_by A" / "R revoked_by A" on R) and from the host labels of the article's
    chunks ("Pasal 113 (mengubah UU 6 Tahun 1983) › Pasal 11"), which also find amending
    laws that no relation row links. Each chunk comes once per target (with its strongest
    link); at most ``per_target`` rows per target: the target's own wording first, then
    the latest amending regulations.
    """
    if not targets:
        return []
    params: dict[str, Any] = {
        "keys": [key for key, _, _, _ in targets],
        "articles": [article for _, article, _, _ in targets],
        "years": [year for _, _, year, _ in targets],
        "hosts": [host or "" for _, _, _, host in targets],
        "per_target": per_target,
    }
    where = _filter_sql(filters, params)
    rows = await session.execute(
        text(
            f"""
            WITH input AS (
                SELECT *
                FROM unnest(CAST(:keys AS text[]), CAST(:articles AS text[]), CAST(:years AS int[]),
                            CAST(:hosts AS text[])) WITH ORDINALITY AS i(regulation_key, article, year, host, ord)
            ),
            target AS (
                SELECT regulation_key, article, min(year) AS year, min(ord) AS ord
                FROM input GROUP BY regulation_key, article
            ),
            family AS (
                SELECT regulation_key AS target_key, regulation_key AS member_key FROM input
                UNION
                SELECT regulation_key, host FROM input WHERE host <> ''
                UNION
                SELECT i.regulation_key, r.target_regulation_key
                FROM (SELECT DISTINCT regulation_key FROM input) i
                JOIN documents d ON d.regulation_key = i.regulation_key
                JOIN document_relations r ON r.document_id = d.id
                WHERE r.relation_type = 'amends' AND r.target_regulation_key IS NOT NULL
            ),
            labelled AS (
                SELECT DISTINCT c.article, a.regulation_key, substring(c.hierarchy FROM '[(]mengubah ([^)]+)[)]') AS law
                FROM document_chunks c
                JOIN documents a ON a.id = c.document_id
                WHERE c.article IN (SELECT article FROM target) AND c.hierarchy LIKE '%(mengubah %'
                  AND a.regulation_key IS NOT NULL
            ),
            links AS (
                SELECT f.target_key, a.regulation_key, r.relation_type AS relation
                FROM family f
                JOIN document_relations r ON r.target_regulation_key = f.member_key
                JOIN documents a ON a.id = r.document_id
                WHERE r.relation_type IN ('amends', 'revokes', 'partially_revokes') AND a.regulation_key IS NOT NULL
                UNION
                SELECT f.target_key, r.target_regulation_key,
                       CASE r.relation_type WHEN 'amended_by' THEN 'amends' ELSE 'revokes' END
                FROM family f
                JOIN documents m ON m.regulation_key = f.member_key
                JOIN document_relations r ON r.document_id = m.id
                WHERE r.relation_type IN ('amended_by', 'revoked_by') AND r.target_regulation_key IS NOT NULL
                UNION
                SELECT f.target_key, l.regulation_key, 'amends'
                FROM family f
                JOIN target t ON t.regulation_key = f.target_key
                JOIN labelled l ON l.article = t.article
                 AND l.law = split_part(f.member_key, ':', 1) || ' ' || split_part(f.member_key, ':', 2) || ' Tahun '
                             || split_part(f.member_key, ':', 3)
            ),
            lineage AS (
                SELECT DISTINCT regulation_key AS target_key, regulation_key, 'original' AS role, NULL AS relation
                FROM target
                UNION ALL
                SELECT target_key, regulation_key, 'amending',
                       (array_agg(relation ORDER BY CASE relation WHEN 'amends' THEN 0
                                                    WHEN 'partially_revokes' THEN 1 ELSE 2 END))[1]
                FROM links
                WHERE regulation_key <> target_key
                GROUP BY target_key, regulation_key
            ),
            members AS (
                SELECT target_key, array_agg(DISTINCT member_key) AS family FROM family GROUP BY target_key
            ),
            ranked AS (
                SELECT {_CANDIDATE_COLUMNS}, l.target_key, l.role, l.relation, mb.family, t.ord AS target_ord,
                       row_number() OVER (
                           PARTITION BY l.target_key, t.article
                           ORDER BY l.role = 'original' DESC,
                                    COALESCE(d.enactment_date, d.promulgation_date, make_date(d.year, 1, 1))
                                        DESC NULLS LAST,
                                    d.id, dc.chunk_index
                       ) AS target_row
                FROM lineage l
                JOIN target t ON t.regulation_key = l.target_key
                JOIN members mb ON mb.target_key = l.target_key
                JOIN documents d ON d.regulation_key = l.regulation_key
                JOIN sources s ON s.id = d.source_id
                JOIN document_chunks dc ON dc.document_id = d.id AND dc.article = t.article
                WHERE dc.chunk_type = 'body'
                  AND (l.role = 'original' OR d.year IS NULL OR t.year IS NULL OR d.year >= t.year)
                  AND {where}
            )
            SELECT * FROM ranked WHERE target_row <= :per_target
            ORDER BY target_ord, target_row
            """
        ),
        params,
    )
    result: list[LineageChunk] = []
    counts: dict[tuple[str, str], int] = {}
    for row in rows:
        data = dict(row._mapping)
        extra = {
            name: data.pop(name) for name in ("target_key", "role", "relation", "family", "target_ord", "target_row")
        }
        data["tags"] = data.get("tags") or {}
        candidate = Candidate(**data)
        counted = (extra["target_key"], candidate.article or "")
        counts[counted] = counts.get(counted, 0) + 1
        result.append(
            LineageChunk(
                candidate=candidate,
                target_key=extra["target_key"],
                role=extra["role"],
                relation=extra["relation"],
                family=tuple(extra["family"] or ()),
            )
        )
    capped = [f"{key} {article}" for (key, article), count in counts.items() if count >= per_target]
    if capped:  # the oldest amending regulations' rows were left out
        logger.warning("amendment_lineage_capped", extra={"targets": capped, "per_target": per_target})
    return result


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
