"""Hybrid search primitives on PostgreSQL: vector (pgvector HNSW), keyword (FTS) and
identifier (regulation number / article) lookups, all with metadata filters."""

import itertools
import logging
import math
import re
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config.settings import Settings, get_settings
from backend.db.fts import validate_regconfig
from backend.retrieval.lexicon import ConceptSpec
from backend.retrieval.types import Candidate, RetrievalFilters
from backend.retrieval.vector_index import (
    HNSW_MAX_EF_SEARCH,
    HNSW_MAX_SCAN_TUPLES,
    VectorIndexSpec,
    iterative_scan_supported,
)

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
_TSQUERY_WORD = re.compile(r"[a-z0-9]+")

# SET takes no bind parameters, so only these settings are set, to integers within these bounds.
_LOCAL_SETTING_BOUNDS = {
    "hnsw.ef_search": (1, HNSW_MAX_EF_SEARCH),
    "hnsw.max_scan_tuples": (1, 10_000_000),
    "statement_timeout": (0, 600_000),
}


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


async def _set_local(session: AsyncSession, name: str, value: int) -> None:
    """``SET LOCAL name = value`` for the rest of the transaction (or savepoint). The value is
    written into the statement, so it must be an integer; it is clamped to the setting's bounds."""
    low, high = _LOCAL_SETTING_BOUNDS[name]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, got {value!r}")
    await session.execute(text(f"SET LOCAL {name} = {min(max(value, low), high)}"))


async def vector_search(
    session: AsyncSession,
    *,
    spec: VectorIndexSpec,
    query_vector: str,
    filters: RetrievalFilters,
    limit: int,
    settings: Settings | None = None,
) -> list[tuple[Candidate, float]]:
    """The ``limit`` chunks nearest to ``query_vector`` that pass ``filters``, with their cosine
    similarity, nearest first."""
    hits = await vector_search_many(
        session, spec=spec, vectors=[query_vector], filters=filters, limit=limit, settings=settings
    )
    return hits[0]


async def vector_search_many(
    session: AsyncSession,
    *,
    spec: VectorIndexSpec,
    vectors: Sequence[str],
    filters: RetrievalFilters,
    limit: int | Sequence[int],
    settings: Settings | None = None,
) -> list[list[tuple[Candidate, float]]]:
    """``vector_search`` for several query vectors (a question and its sub-queries): one hit
    list per vector, in order. ``limit`` is shared, or one per vector.

    The searches run one after another on the one session: a connection runs one statement at a
    time, the HNSW settings are set once for the transaction, and each search takes milliseconds.
    Parallel searches would each need a pooled connection, which domain-parallel retrieval
    already uses.

    A search inside given documents (``filters.document_ids``: a named or planned regulation)
    scans their chunks exactly instead of the index: a few hundred distances, whereas a filtered
    index scan would walk up to HNSW_MAX_SCAN_TUPLES tuples to find so few rows. Each statement
    may run for RETRIEVAL_VECTOR_STATEMENT_TIMEOUT_MS; a search that runs out finds nothing (the
    others and the keyword search still answer).
    """
    limits = [limit] * len(vectors) if isinstance(limit, int) else list(limit)
    if len(limits) != len(vectors):
        raise ValueError(f"{len(vectors)} query vectors but {len(limits)} limits")
    if not vectors:
        return []
    settings = settings or get_settings()
    scoped = bool(filters.document_ids)
    # The index scan over-fetches (limit x RETRIEVAL_VECTOR_OVERFETCH) and the outer query keeps
    # the exact nearest ``limit``: the approximate order of the scan decides less.
    fetches = [max(count, 0) * (1 if scoped else settings.retrieval_vector_overfetch) for count in limits]
    if not scoped:
        # Without iterative scans, a scan returns at most ef_search rows before the filters apply.
        await _set_local(session, "hnsw.ef_search", max(settings.retrieval_hnsw_ef_search, *fetches))
        if await iterative_scan_supported(session):
            # Keep walking the graph until enough rows survive the metadata filters (up to
            # HNSW_MAX_SCAN_TUPLES visited); the outer query restores the exact order.
            await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
            await _set_local(session, "hnsw.max_scan_tuples", HNSW_MAX_SCAN_TUPLES)
    results: list[list[tuple[Candidate, float]]] = []
    for query_vector, count, fetch in zip(vectors, limits, fetches, strict=True):
        if count <= 0:
            results.append([])
            continue
        params: dict[str, Any] = {"qvec": query_vector, "fetch": fetch, "limit": count}
        where = _filter_sql(filters, params)
        sql = _scoped_vector_sql(spec, where) if scoped else _vector_sql(spec, where)
        try:
            rows = await _timed_query(session, sql, params, timeout_ms=settings.retrieval_vector_statement_timeout_ms)
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != _QUERY_CANCELED:
                raise
            logger.warning(
                "vector_search_timeout",
                extra={"timeout_ms": settings.retrieval_vector_statement_timeout_ms, "scoped": scoped},
            )
            rows = []
        results.append([(_to_candidate(row), 1.0 - float(row.distance)) for row in rows])
    return results


async def _timed_query(session: AsyncSession, sql: str, params: dict[str, Any], *, timeout_ms: int) -> list[Any]:
    """The rows of one read-only statement, limited to ``timeout_ms`` (0: no limit). A cancelled
    statement aborts the whole transaction; rolling back to the savepoint keeps the session usable.
    The savepoint is rolled back after a success too, which undoes SET LOCAL: the time limit never
    outlives the statement (settings made before it, such as the HNSW ones, stay)."""
    if timeout_ms <= 0:
        return list(await session.execute(text(sql), params))
    savepoint = await session.begin_nested()
    try:
        await _set_local(session, "statement_timeout", timeout_ms)
        return list(await session.execute(text(sql), params))
    finally:
        await savepoint.rollback()


def _vector_sql(spec: VectorIndexSpec, where: str) -> str:
    distance = spec.distance_sql("ce.embedding", ":qvec")
    return f"""
        WITH knn AS MATERIALIZED (
            SELECT ce.chunk_id, {distance} AS distance
            FROM chunk_embeddings ce
            JOIN document_chunks dc ON dc.id = ce.chunk_id
            JOIN documents d ON d.id = dc.document_id
            JOIN sources s ON s.id = d.source_id
            WHERE ce.model_key = {spec.model_key_literal} AND {where}
            ORDER BY {distance}
            LIMIT :fetch
        )
        SELECT {_CANDIDATE_COLUMNS}, knn.distance
        FROM knn
        JOIN document_chunks dc ON dc.id = knn.chunk_id
        JOIN documents d ON d.id = dc.document_id
        JOIN sources s ON s.id = d.source_id
        ORDER BY knn.distance
        LIMIT :limit
    """


def _scoped_vector_sql(spec: VectorIndexSpec, where: str) -> str:
    """Exact nearest chunks of a few documents: the documents' embeddings are materialised first,
    so the planner cannot order by the HNSW index (whose filtered scan would walk the whole graph)."""
    distance = spec.distance_sql("scoped.embedding", ":qvec")
    return f"""
        WITH scoped AS MATERIALIZED (
            SELECT ce.chunk_id, ce.embedding
            FROM chunk_embeddings ce
            JOIN document_chunks dc ON dc.id = ce.chunk_id
            JOIN documents d ON d.id = dc.document_id
            JOIN sources s ON s.id = d.source_id
            WHERE ce.model_key = {spec.model_key_literal} AND {where}
        ),
        knn AS (
            SELECT scoped.chunk_id, {distance} AS distance
            FROM scoped
            ORDER BY distance
            LIMIT :fetch
        )
        SELECT {_CANDIDATE_COLUMNS}, knn.distance
        FROM knn
        JOIN document_chunks dc ON dc.id = knn.chunk_id
        JOIN documents d ON d.id = dc.document_id
        JOIN sources s ON s.id = d.source_id
        ORDER BY knn.distance
        LIMIT :limit
    """


def build_tsquery(terms: list[list[str]]) -> str | None:
    """OR of sanitised terms; multi-word terms become phrase queries (``a <-> b``)."""
    parts: list[str] = []
    for words in terms:
        safe = [word for word in words if _SAFE_TERM.match(word)]
        if not safe:
            continue
        parts.append(" <-> ".join(safe) if len(safe) > 1 else safe[0])
    return " | ".join(f"({part})" for part in parts) if parts else None


# A concept for full-text search: a ConceptSpec, or the plain format of
# query_understanding.keyword_concepts (alternatives as token lists), read as a required word
# of unknown document frequency.
Concept = ConceptSpec | list[list[str]]

# Full-text tiers, strictest first; Candidate.keyword_tier names the one that found a chunk.
KEYWORD_TIERS = ("all", "all_but_one", "pairs", "topics_and", "any")
# Stricter tiers always rank above looser ones: ts_rank_cd(..., 32) is below 1, so a chunk's
# score is its rank plus the number of looser tiers.
_TIER_BONUS = {name: len(KEYWORD_TIERS) - 1 - index for index, name in enumerate(KEYWORD_TIERS)}
# "all" requires at most this many concepts (topics first, then the rarest).
MAX_REQUIRED_CONCEPTS = 6
# "pairs" combines the rarest distinctive concepts two at a time (4 concepts: 6 pairs).
MAX_PAIR_CONCEPTS = 4
# The loose "any" tier only runs while the stricter tiers found fewer rows than this.
ANY_TIER_MIN_ROWS = 10
# Required concepts: glossary topics first, then implied topics, then words and numbers.
_KIND_ORDER = {"topic": 0, "implied": 1}
_QUERY_CANCELED = "57014"  # SQLSTATE of a statement cancelled by statement_timeout


@dataclass(frozen=True)
class _TsConcept:
    spec: ConceptSpec
    sql: str  # "(alternative | phrase <-> alternative)"
    position: int  # in the question's concept list
    optional: bool  # ranks, never filters

    @property
    def rarity(self) -> tuple[int, float, int]:
        df = self.spec.df if self.spec.df is not None else math.inf
        return _KIND_ORDER.get(self.spec.kind, 2), df, self.position


def _phrase_sql(alternative: str) -> str | None:
    """A tsquery phrase from free text: only lowercase letters and digits reach the query."""
    words = _TSQUERY_WORD.findall(alternative.lower())
    return " <-> ".join(words) if words else None


def _ts_concepts(concepts: Sequence[Concept], *, high_df_ratio: float) -> list[_TsConcept]:
    result: list[_TsConcept] = []
    seen: set[str] = set()
    for concept in concepts:
        spec = concept if isinstance(concept, ConceptSpec) else ConceptSpec.from_terms(concept, "word")
        phrases = [phrase for phrase in map(_phrase_sql, spec.alternatives) if phrase]
        if not phrases:
            continue
        sql = "(" + " | ".join(dict.fromkeys(phrases)) + ")"
        if sql in seen:
            continue
        seen.add(sql)
        optional = spec.optional or (spec.df is not None and spec.df > high_df_ratio)
        result.append(_TsConcept(spec=spec, sql=sql, position=len(result), optional=optional))
    return result


def build_concept_queries(
    concepts: Sequence[Concept], *, settings: Settings | None = None
) -> list[tuple[str, str]]:
    """Precision-first cascade of full-text filters, as (tier, tsquery), strictest first.

    An optional concept (flagged so, or with a df above KEYWORD_HIGH_DF_RATIO) only ranks
    (``build_rank_query``); the others are required, ordered topics first, then implied topics,
    then by df (rarest first; unknown last, in question order). A concept is distinctive when
    its df is known and at most KEYWORD_ANY_TIER_MAX_DF.

    - all: every one of the first MAX_REQUIRED_CONCEPTS required concepts
    - all_but_one: all of those but any one (3 or more)
    - pairs: any two of the MAX_PAIR_CONCEPTS rarest distinctive concepts
    - topics_and: every required glossary topic
    - any: one of the required concepts not known to be common (df unknown or distinctive);
      keyword_search runs it only while the stricter tiers found fewer than ANY_TIER_MIN_ROWS

    A tier that would match exactly what an earlier one matches is left out. Plain concept
    lists (unknown df, no topics) give the earlier cascade: all, all_but_one, any.
    """
    settings = settings or get_settings()
    usable = _ts_concepts(concepts, high_df_ratio=settings.keyword_high_df_ratio)
    required = sorted((concept for concept in usable if not concept.optional), key=lambda item: item.rarity)
    max_df = settings.keyword_any_tier_max_df
    core = required[:MAX_REQUIRED_CONCEPTS]
    distinctive = sorted(
        (item for item in required if item.spec.df is not None and item.spec.df <= max_df),
        key=lambda item: (item.spec.df, item.position),
    )[:MAX_PAIR_CONCEPTS]
    topics = [item for item in required if item.spec.kind == "topic"]
    loose = [item for item in required if item.spec.df is None or item.spec.df <= max_df]

    # Each tier is an OR of AND-groups of concepts.
    tiers: list[tuple[str, list[tuple[_TsConcept, ...]]]] = []
    if core:
        tiers.append(("all", [tuple(core)]))
    if len(core) >= 3:
        tiers.append(("all_but_one", [tuple(item for item in core if item is not left) for left in core]))
    if len(distinctive) >= 2:
        tiers.append(("pairs", list(itertools.combinations(distinctive, 2))))
    if topics:
        tiers.append(("topics_and", [tuple(topics)]))
    if loose:
        tiers.append(("any", [(item,) for item in loose]))

    queries: list[tuple[str, str]] = []
    seen: set[frozenset[frozenset[str]]] = set()
    for name, groups in tiers:
        matches = frozenset(frozenset(item.sql for item in group) for group in groups)
        if matches in seen:
            continue
        seen.add(matches)
        queries.append((name, _tier_sql(groups)))
    return queries


def _tier_sql(groups: list[tuple[_TsConcept, ...]]) -> str:
    ands = [" & ".join(item.sql for item in group) for group in groups]
    if len(ands) == 1:
        return ands[0]
    return " | ".join(f"({expr})" if len(group) > 1 else expr for group, expr in zip(groups, ands, strict=True))


def build_rank_query(concepts: Sequence[Concept]) -> str | None:
    """OR of every concept, optional ones included: what a matched chunk is ranked by."""
    usable = _ts_concepts(concepts, high_df_ratio=math.inf)
    return " | ".join(item.sql for item in usable) or None


# A tier is not started with less time than this left in its KeywordBudget.
MIN_TIER_MS = 25


@dataclass
class KeywordBudget:
    """The time the keyword searches of one retrieval may take together (KEYWORD_PHASE_BUDGET_MS):
    each tier's time limit is at most what is left, and no tier starts once it is spent. It also
    carries whether any tier ran out of time: the loose "any" tiers then no longer run."""

    deadline: float | None = None  # a time.perf_counter() value; None: no budget
    timed_out: bool = False

    @classmethod
    def start(cls, budget_ms: int) -> "KeywordBudget":
        return cls(time.perf_counter() + budget_ms / 1000 if budget_ms > 0 else None)

    def remaining_ms(self) -> float | None:
        return None if self.deadline is None else (self.deadline - time.perf_counter()) * 1000


async def keyword_search(
    session: AsyncSession,
    *,
    fts_config: str,
    concepts: Sequence[Concept],
    filters: RetrievalFilters,
    limit: int,
    settings: Settings | None = None,
    tier_log: list[dict[str, Any]] | None = None,
    budget: KeywordBudget | None = None,
    allow_any: bool = True,
) -> list[tuple[Candidate, float]]:
    """Full-text search that tightens before it loosens (``build_concept_queries``).

    Each tier only runs while fewer than ``limit`` chunks were found, and "any" only while fewer
    than ANY_TIER_MIN_ROWS were (never without ``allow_any``). Tiers filter, but every chunk is
    ranked by all concepts, the optional ones included (``build_rank_query``); stricter tiers
    always rank above looser ones and each chunk is tagged with the tier that found it
    (``Candidate.keyword_tier``).

    Each tier query may run for KEYWORD_STATEMENT_TIMEOUT_MS, and at most for what is left of a
    shared ``budget``. A tier that runs out adds nothing, the rows found so far are kept, and "any"
    no longer runs (in this search, and in any later one sharing the budget). ``tier_log``, when
    given, receives one ``{tier, tsquery, status ("ok" | "timeout" | "skipped"), rows, ms}`` per
    tier tried.
    """
    settings = settings or get_settings()
    rank_tsquery = build_rank_query(concepts)
    results: list[tuple[Candidate, float]] = []
    seen: set[uuid.UUID] = set()
    timed_out = False
    for name, tsquery in build_concept_queries(concepts, settings=settings):
        if len(results) >= limit:
            break
        entry: dict[str, Any] = {"tier": name, "tsquery": tsquery, "status": "ok", "rows": 0, "ms": 0.0}
        if tier_log is not None:
            tier_log.append(entry)
        loose_blocked = timed_out or (budget is not None and budget.timed_out) or not allow_any
        if name == "any" and (loose_blocked or len(results) >= ANY_TIER_MIN_ROWS):
            entry["status"] = "skipped"
            continue
        timeout_ms = settings.keyword_statement_timeout_ms
        remaining = budget.remaining_ms() if budget is not None else None
        if remaining is not None:
            if remaining < MIN_TIER_MS:
                entry["status"] = "skipped"  # the budget is spent
                continue
            timeout_ms = int(remaining) if timeout_ms <= 0 else min(timeout_ms, int(remaining))
        started = time.perf_counter()
        try:
            rows = await _keyword_tier_query(
                session, fts_config=fts_config, tsquery=tsquery, rank_tsquery=rank_tsquery, filters=filters,
                limit=limit, timeout_ms=timeout_ms,
            )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != _QUERY_CANCELED:
                raise
            timed_out = True
            if budget is not None:
                budget.timed_out = True
            entry["status"] = "timeout"
            logger.warning(
                "keyword_tier_timeout",
                extra={"tier": name, "timeout_ms": timeout_ms, "kept": len(results)},
            )
            continue
        finally:
            entry["ms"] = round((time.perf_counter() - started) * 1000, 1)
        for candidate, score in rows:
            if candidate.chunk_id in seen:
                continue
            seen.add(candidate.chunk_id)
            candidate.keyword_tier = name
            results.append((candidate, score + _TIER_BONUS[name]))
            entry["rows"] += 1
    return results[:limit]


async def _keyword_tier_query(
    session: AsyncSession,
    *,
    fts_config: str,
    tsquery: str,
    rank_tsquery: str | None,
    filters: RetrievalFilters,
    limit: int,
    timeout_ms: int,
) -> list[tuple[Candidate, float]]:
    """One tier's query, limited to ``timeout_ms`` (0: no limit)."""
    if timeout_ms <= 0:
        return await _keyword_query(
            session, fts_config=fts_config, tsquery=tsquery, rank_tsquery=rank_tsquery, filters=filters, limit=limit
        )
    # A cancelled statement aborts the whole transaction; rolling back to the savepoint keeps
    # the session usable. The query only reads, so the savepoint is rolled back after a success
    # too, which undoes SET LOCAL: the time limit never outlives the tier.
    savepoint = await session.begin_nested()
    try:
        await _set_local(session, "statement_timeout", timeout_ms)
        return await _keyword_query(
            session, fts_config=fts_config, tsquery=tsquery, rank_tsquery=rank_tsquery, filters=filters, limit=limit
        )
    finally:
        await savepoint.rollback()


async def _keyword_query(
    session: AsyncSession,
    *,
    fts_config: str,
    tsquery: str,
    filters: RetrievalFilters,
    limit: int,
    rank_tsquery: str | None = None,
) -> list[tuple[Candidate, float]]:
    """Chunks matching ``tsquery``, ranked by ``rank_tsquery`` (default: ``tsquery``)."""
    config = validate_regconfig(fts_config)
    params: dict[str, Any] = {"tsq": tsquery, "rank_tsq": rank_tsquery or tsquery, "limit": limit}
    where = _filter_sql(filters, params)
    rows = await session.execute(
        text(
            f"""
            SELECT {_CANDIDATE_COLUMNS}, ts_rank_cd(dc.search_vector, rq, 32) AS score
            FROM document_chunks dc
            JOIN documents d ON d.id = dc.document_id
            JOIN sources s ON s.id = d.source_id,
                 to_tsquery('{config}'::regconfig, :tsq) q,
                 to_tsquery('{config}'::regconfig, :rank_tsq) rq
            WHERE dc.search_vector @@ q AND {where}
            ORDER BY score DESC, dc.id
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
