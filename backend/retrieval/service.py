"""Retrieval orchestration.

    question → analysis → query plan (heuristic, or one LLM call) → domain(s) to search (retrieve_question)
    per domain (retrieve):
        embed the question + each part's searches → vector searches (question 40, part 24) ┐
        keyword search: the question's concepts + each part's concepts                     ├→ merge,
        regulations named (identifier / article lookup) + planned per part (soft) ────────┘  parts tagged
        → fuse (RRF, per part) → feature scoring (+ succession) → rerank
        → select evidence (per-part minimum) → sufficiency gate per part
        → latest amended wording of articles → succession links → trace
"""

import asyncio
import logging
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config.settings import Settings
from backend.db.session import Database
from backend.domains import DOMAINS
from backend.embeddings.base import Embedder, EmbeddingError
from backend.ingestion.legal_metadata import find_regulation_refs
from backend.models.llm import ChatMessage
from backend.retrieval import amendments as amend
from backend.retrieval import context as ctx
from backend.retrieval import glossary, lexicon, ranking, search
from backend.retrieval.lexicon import ConceptSpec
from backend.retrieval.planner import (
    PlanCache,
    PlannerComplete,
    PlannerMode,
    PlanPart,
    QueryPlan,
    heuristic_plan,
    parts_naming,
    plan_query,
)
from backend.retrieval.query_understanding import (
    QueryAnalysis,
    analyze_query,
    build_retrieval_query,
    domain_scores,
    keyword_concept_specs,
    keyword_concepts,
    topics_in,
)
from backend.retrieval.rerank import NoopReranker, Reranker
from backend.retrieval.types import Candidate, RetrievalFilters, RetrievalResult
from backend.retrieval.vector_index import VectorIndexSpec, format_vector

logger = logging.getLogger(__name__)

# RetrievalResult.domain_reason: why the domain searched was chosen.
REASON_REQUESTED = "requested"  # the caller asked for it
# The domain searched first had no evidence; the question's words (or a regulation it names) pointed here.
REASON_REROUTED = "rerouted"
REASON_HINTS = "hints"  # no domain asked: the question's domain words decided
REASON_COMPARED = "compared"  # no domain asked, a tie: the tied domains were searched, the better kept
REASON_DEFAULT = "default"  # no domain asked, a tie, DOMAIN_DUAL_RETRIEVAL=false: the tie-break domain
REASON_CONVERSATION = "conversation"  # set by the chat: a follow-up kept its conversation's domain
DOMAIN_REASONS = (
    REASON_REQUESTED, REASON_REROUTED, REASON_HINTS, REASON_COMPARED, REASON_DEFAULT, REASON_CONVERSATION,
)
# A question without any domain word stays in the default domain; a tie with words of both
# domains ("PPh atas bunga deposito bank") is usually a tax question about a financial product.
DEFAULT_DOMAIN = "finance"
TIED_HINTS_DOMAIN = "tax"

# The searches of the whole question (as opposed to one plan part's).
QUESTION = "question"
# Chunks searched inside the regulations the question names (per search).
NAMED_SCOPED_CANDIDATES = 12
# Chunks searched inside the regulations the plan proposes for a part (per search).
PLANNED_SCOPED_CANDIDATES = 8
# Hits per search shown in the trace of each plan part.
TRACE_PART_HITS = 8
# Query embeddings kept per process (RetrievalService.query_vectors).
QUERY_VECTOR_CACHE_SIZE = 256
# LLM plans of recent questions are reused for a day (planner.PlanCache, QUERY_PLANNER_CACHE_SIZE).
PLAN_CACHE_TTL_SECONDS = 24 * 3600


class QueryVectors:
    """Query embeddings (formatted for pgvector) of recent searches: the tied domains of one
    question, searched concurrently, embed each text once, and a repeated question is not
    embedded again (quota-limited embedders count every text). Failures are not kept."""

    def __init__(self, embedder: Embedder, max_size: int = QUERY_VECTOR_CACHE_SIZE) -> None:
        self.embedder = embedder
        self.max_size = max_size
        self._vectors: OrderedDict[str, str] = OrderedDict()
        self._pending: dict[str, asyncio.Future[str]] = {}

    async def get(self, text: str) -> str:
        vector = self._vectors.get(text)
        if vector is not None:
            self._vectors.move_to_end(text)
            return vector
        pending = self._pending.get(text)
        if pending is None:
            pending = self._pending[text] = asyncio.ensure_future(self._embed(text))
        # Shielded: a caller that is cancelled (a domain search that failed) leaves it to the others.
        return await asyncio.shield(pending)

    async def _embed(self, text: str) -> str:
        try:
            vector = format_vector(await self.embedder.embed_query(text))
        finally:
            self._pending.pop(text, None)
        if self.max_size > 0:
            self._vectors[text] = vector
            while len(self._vectors) > self.max_size:
                self._vectors.popitem(last=False)
        return vector


@dataclass
class _Search:
    """One search of a retrieval: a text to embed ("vector") or full-text concepts ("keyword"),
    asked for by the whole question (``group`` "question") or a plan part, and the parts its
    hits count for (a search two parts share counts for both; the whole question's searches
    count for the part of a single-part plan)."""

    kind: Literal["vector", "keyword"]
    group: str
    parts: set[str]
    limit: int
    text: str = ""
    concepts: list[ConceptSpec] = field(default_factory=list)
    queries: list[tuple[str, str]] = field(default_factory=list)  # keyword: (tier, tsquery)
    vector: str | None = None
    hits: list[tuple[Candidate, float]] = field(default_factory=list)
    tier_log: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class _References:
    """Regulations looked up by identifier: the ones the question names (``identifier_match``;
    one not indexed in the domain is reported missing) and the ones the plan proposes per part
    (``planned_match``; soft, never reported missing), with the chunks found inside them."""

    named: set[uuid.UUID] = field(default_factory=set)
    other_domain_matches: list[dict[str, str]] = field(default_factory=list)
    # part id -> document id -> regulation key (documents in the domain searched)
    planned: dict[str, dict[uuid.UUID, str]] = field(default_factory=dict)
    named_articles: list[Candidate] = field(default_factory=list)
    named_vector: list[tuple[Candidate, float]] = field(default_factory=list)
    named_keyword: list[tuple[Candidate, float]] = field(default_factory=list)
    planned_articles: dict[str, list[Candidate]] = field(default_factory=dict)
    planned_hits: dict[str, list[tuple[Candidate, float]]] = field(default_factory=dict)

    @staticmethod
    def wanted(analysis: QueryAnalysis, plan: QueryPlan | None) -> list[str]:
        keys = list(analysis.regulation_keys)
        for part in plan.parts if plan is not None else ():
            keys += [key for key, _ in part.regulations]
        return list(dict.fromkeys(keys))

    def resolve(
        self, matches: list[tuple[uuid.UUID, str, str]], analysis: QueryAnalysis, plan: QueryPlan | None, *, domain: str
    ) -> None:
        named_keys = set(analysis.regulation_keys)
        by_key: dict[str, list[uuid.UUID]] = {}
        for document_id, key, match_domain in matches:
            if key in named_keys:
                if match_domain == domain:
                    self.named.add(document_id)
                else:
                    self.other_domain_matches.append({"regulation_key": key, "domain": match_domain})
            elif match_domain == domain:
                by_key.setdefault(key, []).append(document_id)
        for part in plan.parts if plan is not None else ():
            documents = {
                document_id: key for key, _ in part.regulations for document_id in by_key.get(key, ())
            }
            if documents:
                self.planned[part.id] = documents

    def planned_article_groups(self, part: PlanPart) -> list[tuple[str, list[uuid.UUID]]]:
        """(article, its regulation's documents) for the part's planned articles."""
        documents = self.planned.get(part.id, {})
        groups: dict[str, list[uuid.UUID]] = {}
        for key, article in part.regulations:
            if article:
                groups.setdefault(article, []).extend(
                    document_id for document_id, document_key in documents.items() if document_key == key
                )
        return [(article, ids) for article, ids in groups.items() if ids]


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
        self.query_vectors = QueryVectors(embedder)
        self.plan_cache = PlanCache(settings.query_planner_cache_size, PLAN_CACHE_TTL_SECONDS)

    async def retrieve_question(
        self,
        question: str,
        *,
        requested_domain: str | None,
        filters: RetrievalFilters | None = None,
        history: Sequence[ChatMessage] | None = None,
        planner_complete: PlannerComplete | None = None,
        planner_mode: PlannerMode | None = None,
        rewritten_question: str | None = None,
        use_reranker: bool = True,
    ) -> RetrievalResult:
        """Plan a user question and retrieve its evidence in the right knowledge domain.

        The question is analysed and planned once (``planner.plan_query`` in ``planner_mode``,
        default QUERY_PLANNER_MODE: the heuristic plan, refined by one ``planner_complete`` call
        when the mode asks for it; a planner that fails or times out leaves the heuristic plan,
        and a failing heuristic leaves a search of the whole question) in the domain searched
        first. An LLM plan's standalone rewrite of a follow-up replaces ``rewritten_question``.

        Without ``requested_domain`` (auto) the question's domain words decide
        (``domain_scores``, DOMAIN_ROUTING_MARGIN); on a tie the tied domains are searched
        concurrently and the better result is kept (DOMAIN_DUAL_RETRIEVAL). A requested domain
        is honoured unless the question clearly points to another domain (its words, or a
        regulation it names that is indexed only there) and no part is supported there, or
        only by words a chunk happens to share with the question (the "concepts" and
        "similarity" rules of ``context.assess_parts``, not a regulation or the part's topics):
        that domain is then searched and its result used when it supports a part. The same
        applies to a domain chosen by the words alone. Another domain gets the plan re-derived
        for its own vocabulary. ``RetrievalResult.domain_used`` / ``domain_reason`` say what
        happened; ``analysis`` is the analysis in that domain. ``filters.domain`` is ignored.

        ``rewritten_question`` is the standalone rewrite of a follow-up (memory.condense): it is
        analysed and searched, while ``question`` stays the analysis' original. ``history``
        marks a conversation turn (follow-up detection) and is shown to the LLM planner.
        """
        if requested_domain is not None and requested_domain not in DOMAINS:
            raise ValueError(f"Unknown knowledge domain '{requested_domain}'.")
        settings = self.settings
        mode: PlannerMode = planner_mode or settings.query_planner_mode
        # The word statistics (a multi-megabyte file, re-read after a rebuild) load outside the event loop.
        await asyncio.to_thread(lexicon.lexeme_stats)
        has_history = bool(history)
        searched = rewritten_question or question
        base = filters or RetrievalFilters()

        def analyse(domain: str) -> QueryAnalysis:
            return _analyze(
                question, domain, has_history=has_history, rewritten_question=rewritten_question,
                append_topics=settings.retrieval_embed_topic_suffix,
            )

        # The plan is made once, in the domain searched first; other domains re-derive it.
        decided, contenders = rank_domains(domain_scores(searched), margin=settings.domain_routing_margin)
        planned_in = requested_domain or decided or contenders[0]
        planning = analyse(planned_in)
        mark = time.perf_counter()
        plan = await self._plan(planning, question=searched, history=history, complete=planner_complete, mode=mode)
        plan_ms = _ms(mark)
        planned_text = searched
        if plan is not None and plan.source == "llm" and has_history and _text_key(plan.standalone_question) not in {
            _text_key(searched), _text_key(question),
        }:
            # The planner's own standalone rewrite of a follow-up replaces the deterministic one.
            rewritten_question = searched = plan.standalone_question
        scores = domain_scores(searched)
        decided, contenders = rank_domains(scores, margin=settings.domain_routing_margin)

        async def search_in(domain: str) -> RetrievalResult:
            if domain == planned_in and searched == planned_text:
                analysis, domain_plan = planning, plan
            else:
                analysis = analyse(domain)
                domain_plan = self._plan_for(plan, analysis, searched)
            return await self.retrieve(
                analysis, filters=replace(base, domain=domain), use_reranker=use_reranker, plan=domain_plan
            )

        others: list[RetrievalResult] = []  # results searched but not used (for the trace)
        if requested_domain is not None:
            result, reason = await search_in(requested_domain), REASON_REQUESTED
        elif decided is not None:
            result, reason = await search_in(decided), REASON_HINTS
        elif settings.domain_dual_retrieval and len(contenders) > 1:
            (result, others), reason = await _best_of(contenders, search_in), REASON_COMPARED
        else:
            result, reason = await search_in(contenders[0]), REASON_DEFAULT

        # One domain searched and nothing found (or only shared words): try the domain the question points to.
        target = None if reason == REASON_COMPARED or _strongly_supported(result) else _pointed_domain(result, decided)
        if target is not None and _covered_parts(result) and target != decided:
            target = None  # weak evidence stays unless the question's own words point elsewhere
        if target is not None:
            retried = await search_in(target)
            if _covered_parts(retried):
                others.append(result)
                result, reason = retried, REASON_REROUTED
            else:
                others.append(retried)

        result.domain_reason = reason
        result.trace.setdefault("timings", {})["plan_ms"] = plan_ms
        result.trace["planner_mode"] = mode
        if result.plan is not None:
            result.trace.setdefault("plan", result.plan.to_dict())
            result.trace.setdefault("part_coverage", result.part_coverage)
        result.trace["domain"] = {
            "requested": requested_domain,
            "used": result.domain_used,
            "reason": reason,
            "scores": scores,
            "also_searched": [
                {"domain": item.domain_used, "is_sufficient": item.is_sufficient, "evidence": len(item.evidence)}
                for item in others
            ],
        }
        return result

    async def _plan(
        self,
        analysis: QueryAnalysis,
        *,
        question: str,
        history: Sequence[ChatMessage] | None,
        complete: PlannerComplete | None,
        mode: PlannerMode,
    ) -> QueryPlan | None:
        """The question's plan (``planner.plan_query``). A failing planner never fails
        retrieval: the heuristic plan stands in, and without one the question is searched whole."""
        if mode == "off":
            return None
        settings = self.settings
        try:
            return await plan_query(
                analysis, mode=mode, question=question, history=history, complete=complete,
                timeout=settings.query_planner_timeout_seconds, max_parts=settings.query_planner_max_parts,
                max_queries=settings.query_planner_max_queries_per_part, cache=self.plan_cache,
            )
        except Exception:  # plan_query does not raise by contract; a bug must not cost the answer
            logger.warning("query_plan_failed", exc_info=True)
        return self._heuristic_plan(analysis, question)

    def _heuristic_plan(self, analysis: QueryAnalysis, question: str) -> QueryPlan | None:
        try:
            return heuristic_plan(
                analysis, question=question, max_parts=self.settings.query_planner_max_parts,
                max_queries=self.settings.query_planner_max_queries_per_part,
            )
        except Exception:
            logger.warning("heuristic_plan_failed", exc_info=True)
            return None

    def _plan_for(self, plan: QueryPlan | None, analysis: QueryAnalysis, question: str) -> QueryPlan | None:
        """The plan for another domain (or wording) than the one it was made for: an LLM plan
        keeps its parts with their topics and concepts found again; a heuristic plan is made again."""
        if plan is None:
            return None
        if plan.source == "llm":
            return _plan_in_domain(plan, analysis)
        again = self._heuristic_plan(analysis, question)
        return replace(again, fallback_reason=plan.fallback_reason) if again is not None else None

    async def retrieve(
        self,
        analysis: QueryAnalysis,
        *,
        filters: RetrievalFilters,
        use_reranker: bool = True,
        plan: QueryPlan | None = None,
    ) -> RetrievalResult:
        """Hybrid retrieval of one analysed question in ``filters.domain``.

        With a ``plan`` each part is searched as well (its texts embedded, its concepts in full
        text, its planned regulations looked up softly), every chunk is tagged with the parts
        whose searches found it and the evidence is judged part by part
        (``context.assess_parts``: sufficient when any part is supported; ``part_coverage`` and
        ``gaps`` say which). Without one the question is searched as one query and judged as a
        whole (``context.is_sufficient``).
        """
        if not filters.domain:
            raise ValueError("RetrievalFilters.domain is required (retrieve_question chooses it).")
        settings = self.settings
        timings: dict[str, float] = {}
        started = time.perf_counter()
        vector_searches, keyword_searches = self._searches(analysis, plan)
        shared_parts = _shared_parts(plan)
        # The parts that name each regulation the question names (the others must find their own evidence).
        named_parts = parts_naming(plan, analysis.regulation_keys) if plan is not None else {}

        mark = time.perf_counter()
        await self._embed(vector_searches)
        timings["embed_query_ms"] = _ms(mark)
        if vector_searches[0].vector is None:
            timings["vector_unavailable"] = 1.0

        refs = _References()
        pool: dict[uuid.UUID, Candidate] = {}
        superseded: set[uuid.UUID] = set()
        async with self.database.session() as vector_session, self.database.session() as keyword_session:
            # Regulations named or planned, then vector and keyword searches side by side (one session each).
            mark = time.perf_counter()
            wanted = refs.wanted(analysis, plan)
            if wanted:
                matches = await search.documents_by_regulation_key(vector_session, keys=wanted)
                refs.resolve(matches, analysis, plan, domain=filters.domain)
            lookup_ms = _ms(mark)
            vector_refs_ms, keyword_refs_ms = await _together(
                self._vector_phase(vector_session, analysis, plan, vector_searches, refs, filters, timings),
                self._keyword_phase(keyword_session, analysis, plan, keyword_searches, refs, filters, timings),
            )
            timings["identifier_ms"] = round(lookup_ms + max(vector_refs_ms, keyword_refs_ms), 1)

            _merge_hits(pool, vector_searches[0].hits, kind="vector", parts=vector_searches[0].parts, question=True)
            _merge_hits(pool, keyword_searches[0].hits, kind="keyword", parts=keyword_searches[0].parts,
                        question=True)
            for item in [*vector_searches[1:], *keyword_searches[1:]]:
                _merge_hits(pool, item.hits, kind=item.kind, parts=item.parts, question=False)
            self._merge_references(pool, refs, named_parts, shared_parts, offset=len(vector_searches[0].hits))

            candidates = list(pool.values())
            if analysis.temporal_mode != "historical":
                mark = time.perf_counter()
                superseded = await _superseded(vector_session, candidates)
                timings["succession_ms"] = _ms(mark)

        ranking.fuse(pool, settings=settings)
        ranking.score_candidates(candidates, analysis, settings=settings, plan=plan, superseded=superseded)
        candidates.sort(key=lambda item: item.score, reverse=True)

        rerank_info: dict[str, Any] = {"provider": self.reranker.name, "applied": False}
        if use_reranker and not isinstance(self.reranker, NoopReranker) and candidates:
            mark = time.perf_counter()
            head = candidates[: settings.reranker_top_n]
            rerank_scores = await self.reranker.rerank(analysis.retrieval_query, head)
            timings["rerank_ms"] = _ms(mark)
            if rerank_scores is not None:
                ranking.apply_rerank(head, rerank_scores, weight=settings.reranker_weight)
                head.sort(key=lambda item: item.score, reverse=True)
                tail = candidates[len(head):]
                floor = min((item.score for item in head), default=0.0)
                for item in tail:  # keep reranked head above the un-reranked tail
                    item.score = min(item.score, floor - 1e-6)
                candidates = head + tail
                rerank_info["applied"] = True

        selection = ctx.select_evidence(
            candidates, analysis, settings=settings, part_ids=plan.part_ids if plan is not None else ()
        )
        # A regulation named explicitly but not indexed in this domain must not be
        # "answered" from other documents: the honest answer is that it is unavailable.
        # (Regulations the plan proposed are only suggestions: never reported missing.)
        missing_regulations = []
        if analysis.regulation_refs and not refs.named:
            missing_regulations = [ref.label for ref in analysis.regulation_refs]
        support: dict[str, ctx.PartSupport] = {}
        if plan is not None:
            support = ctx.assess_parts(selection.selected, plan, analysis, settings=settings, named_parts=named_parts)
            if missing_regulations:
                support = {part_id: ctx.PartSupport(False) for part_id in support}
            sufficient = any(item.supported for item in support.values())
        else:
            sufficient = ctx.is_sufficient(selection.selected, analysis, settings=settings) and not missing_regulations
        part_coverage = {part_id: item.supported for part_id, item in support.items()}
        gaps = [part.question for part in plan.parts if not part_coverage[part.id]] if plan is not None else []

        amendments: list[amend.Amendment] = []
        skipped_amendments: list[dict[str, Any]] = []
        displaced: list[Candidate] = []
        if sufficient and selection.selected and settings.context_max_amendment_chunks > 0:
            # The gate judged the retrieved evidence; the current wording of the amended
            # articles in it joins afterwards (one indexed query).
            mark = time.perf_counter()
            targets = amend.collect_targets(selection.selected)
            lineage: list[search.LineageChunk] = []
            if targets:
                try:
                    async with self.database.session() as session:
                        lineage = await search.amendment_lineage_chunks(
                            session, targets=amend.lookup_keys(targets), filters=filters
                        )
                except SQLAlchemyError as exc:  # an enhancement: answer from the evidence as selected
                    logger.warning("amendment_lookup_failed", extra={"error": str(exc)[:300]})
            if lineage:
                amendments = amend.plan_amendments(
                    targets, lineage, selection.selected,
                    max_chunks=settings.context_max_amendment_chunks,
                    reference_year=_as_of_year(analysis),
                    asked=_named_regulations(analysis),
                    skipped=skipped_amendments,
                )
                displaced = amend.apply_amendments(selection, amendments, settings=settings)
            timings["amendments_ms"] = _ms(mark)
        evidence = ctx.number_evidence(selection.selected) if sufficient else []
        amend.annotate_evidence(evidence, amendments)

        if evidence:
            async with self.database.session() as session:
                relations = await search.relations_for_documents(
                    session, list({item.candidate.document_id for item in evidence})
                )
            for item in evidence:
                item.relations = relations.get(item.candidate.document_id, [])

        timings["total_ms"] = _ms(started)
        trace: dict[str, Any] = {
            "analysis": analysis.to_dict(),
            "filters": {
                "domain": filters.domain,
                "sources": filters.sources,
                "document_types": filters.document_types,
                "statuses": filters.statuses,
            },
            "keyword_queries": [{"tier": name, "tsquery": query} for name, query in keyword_searches[0].queries],
            "keyword_tiers": keyword_searches[0].tier_log,
            "embedding_model": self.embedder.model_key,
            "timings": timings,
            "vector_candidates": [_brief(candidate) for candidate, _ in vector_searches[0].hits[:25]],
            "keyword_candidates": [_brief(candidate) for candidate, _ in keyword_searches[0].hits[:25]],
            "ranked": [_brief(candidate, full=True) for candidate in candidates[:30]],
            "rerank": rerank_info,
            "removed": selection.removed[:40],
            "selected": [_brief(candidate, full=True) for candidate in selection.selected],
            "amendments": amend.trace_entries(amendments),
            "amendments_displaced": [_brief(candidate) for candidate in displaced],
            "amendments_skipped": skipped_amendments,
            "other_domain_matches": refs.other_domain_matches,
            "missing_regulations": missing_regulations,
            "is_sufficient": sufficient,
        }
        if plan is not None:
            trace["plan"] = plan.to_dict()
            trace["part_coverage"] = part_coverage
            trace["parts"] = _part_traces(plan, vector_searches, keyword_searches, refs, support)
        return RetrievalResult(
            evidence=evidence,
            candidates=candidates,
            is_sufficient=sufficient,
            context_tokens=selection.tokens if sufficient else 0,
            trace=trace,
            near_misses=[] if sufficient else candidates[:3],
            analysis=analysis,
            plan=plan,
            part_coverage=part_coverage,
            gaps=gaps,
            domain_used=filters.domain,
        )

    # -- searches ------------------------------------------------------------------------------

    def _searches(self, analysis: QueryAnalysis, plan: QueryPlan | None) -> tuple[list[_Search], list[_Search]]:
        """The vector and keyword searches of a question, the whole question's first. A part's
        search that repeats another one (the whole question as a single part's clause, or the
        same concepts) is not run twice: that search counts for the part too. At most
        1 + QUERY_PLANNER_MAX_PARTS x QUERY_PLANNER_MAX_QUERIES_PER_PART texts are embedded."""
        settings = self.settings
        shared = _shared_parts(plan)
        question_vector = _Search(
            "vector", QUESTION, set(shared), settings.retrieval_vector_candidates, text=analysis.retrieval_query
        )
        concepts = keyword_concept_specs(analysis, implied=True)
        question_keyword = _Search(
            "keyword", QUESTION, set(shared), settings.retrieval_keyword_candidates, concepts=concepts,
            queries=search.build_concept_queries(concepts, settings=settings),
        )
        vectors, keywords = [question_vector], [question_keyword]
        if plan is None:
            return vectors, keywords
        by_text = {_text_key(question_vector.text): question_vector}
        by_queries = {tuple(question_keyword.queries): question_keyword}
        max_vectors = 1 + settings.query_planner_max_parts * settings.query_planner_max_queries_per_part
        for part in plan.parts:
            for text in part.search:
                key = _text_key(text)
                if not key:
                    continue
                if key in by_text:
                    by_text[key].parts.add(part.id)
                elif len(vectors) < max_vectors:
                    by_text[key] = _Search(
                        "vector", part.id, {part.id}, settings.retrieval_part_vector_candidates, text=text
                    )
                    vectors.append(by_text[key])
            queries = search.build_concept_queries(part.concepts, settings=settings)
            if not queries:
                continue
            if tuple(queries) in by_queries:
                by_queries[tuple(queries)].parts.add(part.id)
            else:
                by_queries[tuple(queries)] = _Search(
                    "keyword", part.id, {part.id}, settings.retrieval_part_keyword_candidates,
                    concepts=list(part.concepts), queries=queries,
                )
                keywords.append(by_queries[tuple(queries)])
        return vectors, keywords

    async def _embed(self, searches: list[_Search]) -> None:
        """Embed every search text concurrently (``query_vectors``). A text that cannot be
        embedded (quota exhausted, provider down) leaves its search without a vector: the
        question is then answered from keyword, identifier and article search instead of failing."""
        outcomes = await asyncio.gather(
            *(self.query_vectors.get(item.text) for item in searches), return_exceptions=True
        )
        failure: EmbeddingError | None = None
        for item, outcome in zip(searches, outcomes, strict=True):
            if isinstance(outcome, EmbeddingError):
                failure = failure or outcome
            elif isinstance(outcome, BaseException):
                raise outcome
            else:
                item.vector = outcome
        if failure is not None:
            logger.warning("query_embedding_unavailable", extra={"error": failure.message})

    async def _vector_phase(
        self,
        session: AsyncSession,
        analysis: QueryAnalysis,
        plan: QueryPlan | None,
        searches: list[_Search],
        refs: _References,
        filters: RetrievalFilters,
        timings: dict[str, float],
    ) -> float:
        """Every vector search (one statement each, HNSW settings once), then the article and
        scoped vector lookups in the named and planned regulations. Returns the lookups' time."""
        mark = time.perf_counter()
        embedded = [(item, item.vector) for item in searches if item.vector is not None]
        if embedded:
            lists = await search.vector_search_many(
                session, spec=self.spec, vectors=[vector for _, vector in embedded], filters=filters,
                limit=[item.limit for item, _ in embedded], settings=self.settings,
            )
            for (item, _), hits in zip(embedded, lists, strict=True):
                item.hits = hits
        timings["vector_ms"] = _ms(mark)

        mark = time.perf_counter()
        # Explicitly named regulations (e.g. "POJK 11/2016 Pasal 5") are looked up
        # by identifier so they are found even when the wording differs.
        if refs.named:
            articles = [f"Pasal {ref.article}" for ref in analysis.article_refs]
            refs.named_articles = await search.article_chunks(
                session, document_ids=list(refs.named), articles=articles, filters=filters
            )
            if searches[0].vector is not None:
                refs.named_vector = await search.vector_search(
                    session, spec=self.spec, query_vector=searches[0].vector,
                    filters=replace(filters, document_ids=list(refs.named)), limit=NAMED_SCOPED_CANDIDATES,
                    settings=self.settings,
                )
        # Planned regulations: their planned articles, and the chunks nearest to the part's statutory search.
        for part in plan.parts if plan is not None else ():
            documents = refs.planned.get(part.id)
            if not documents:
                continue
            found = refs.planned_articles.setdefault(part.id, [])
            for article, document_ids in refs.planned_article_groups(part):
                found += await search.article_chunks(
                    session, document_ids=document_ids, articles=[article], filters=filters
                )
            vector = _part_vector(part, searches)
            if vector is not None:
                refs.planned_hits.setdefault(part.id, []).extend(await search.vector_search(
                    session, spec=self.spec, query_vector=vector,
                    filters=replace(filters, document_ids=list(documents)), limit=PLANNED_SCOPED_CANDIDATES,
                    settings=self.settings,
                ))
        return _ms(mark)

    async def _keyword_phase(
        self,
        session: AsyncSession,
        analysis: QueryAnalysis,
        plan: QueryPlan | None,
        searches: list[_Search],
        refs: _References,
        filters: RetrievalFilters,
        timings: dict[str, float],
    ) -> float:
        """Every keyword search (one after another: each tier runs in a savepoint of the
        session), then the scoped keyword lookups in the named and planned regulations, all
        within KEYWORD_PHASE_BUDGET_MS (``search.KeywordBudget``). A part's own search never runs
        the loose "any" tier: the whole question's does. Returns the lookups' time."""
        budget = search.KeywordBudget.start(self.settings.keyword_phase_budget_ms)
        mark = time.perf_counter()
        for item in searches:
            item.hits = await search.keyword_search(
                session, fts_config=self.settings.fts_config, concepts=item.concepts, filters=filters,
                limit=item.limit, settings=self.settings, tier_log=item.tier_log, budget=budget,
                allow_any=item.group == QUESTION,
            )
        timings["keyword_ms"] = _ms(mark)

        mark = time.perf_counter()
        if refs.named:
            # Words other than the regulation number find the right articles inside it.
            content_concepts = keyword_concepts(analysis, _strip_references(analysis))
            refs.named_keyword = await search.keyword_search(
                session, fts_config=self.settings.fts_config, concepts=content_concepts,
                filters=replace(filters, document_ids=list(refs.named)), limit=NAMED_SCOPED_CANDIDATES,
                settings=self.settings, budget=budget,
            )
        for part in plan.parts if plan is not None else ():
            documents = refs.planned.get(part.id)
            if not documents or not part.concepts:
                continue
            refs.planned_hits.setdefault(part.id, []).extend(await search.keyword_search(
                session, fts_config=self.settings.fts_config, concepts=part.concepts,
                filters=replace(filters, document_ids=list(documents)), limit=PLANNED_SCOPED_CANDIDATES,
                settings=self.settings, budget=budget,
            ))
        # Flags for the trace (the tier logs say which searches were cut short).
        if budget.timed_out:
            timings["keyword_timeout"] = 1.0
        remaining = budget.remaining_ms()
        if remaining is not None and remaining < search.MIN_TIER_MS:
            timings["keyword_budget_exhausted"] = 1.0
        return _ms(mark)

    def _merge_references(
        self,
        pool: dict[uuid.UUID, Candidate],
        refs: _References,
        named_parts: dict[str, set[str]],
        shared_parts: set[str],
        *,
        offset: int,
    ) -> None:
        """Add the chunks found inside named and planned regulations and mark every chunk of
        those regulations: ``identifier_match`` with the tags of the parts that name it
        (``named_parts``) or ``planned_match`` with the planning part's tag. Scoped vector hits
        of a named regulation rank after the question's list (``offset``); chunks of a planned
        one only get the planned relevance floor."""
        for candidate in refs.named_articles:
            pool.setdefault(candidate.chunk_id, candidate).article_match = True
        _merge_hits(pool, refs.named_vector, kind="vector", parts=shared_parts, question=True, offset=offset)
        _merge_hits(pool, refs.named_keyword, kind="keyword", parts=shared_parts, question=True)
        for found in refs.planned_articles.values():
            for candidate in found:
                pool.setdefault(candidate.chunk_id, candidate).article_match = True
        for found_hits in refs.planned_hits.values():
            for candidate, _ in found_hits:
                pool.setdefault(candidate.chunk_id, candidate)
        for candidate in pool.values():
            if candidate.document_id in refs.named:
                candidate.identifier_match = True
                candidate.parts.update(named_parts.get(candidate.regulation_key or "", shared_parts))
                continue
            for part_id, documents in refs.planned.items():
                if candidate.document_id in documents:
                    candidate.planned_match = True
                    candidate.parts.add(part_id)


def rank_domains(scores: dict[str, int], *, margin: int) -> tuple[str | None, list[str]]:
    """(the domain the question's words decide, or None; the domains in contention, preferred
    first). A domain decides when it leads every other one by ``margin`` words; otherwise the
    domains within ``margin`` of the leader contend, a tie going to TIED_HINTS_DOMAIN when the
    tied domains have words and to DEFAULT_DOMAIN when the question has none."""

    def preference(domain: str) -> tuple[int, bool]:
        score = scores.get(domain, 0)
        return -score, domain != (TIED_HINTS_DOMAIN if score >= 1 else DEFAULT_DOMAIN)

    ordered = sorted(DOMAINS, key=preference)
    top = scores.get(ordered[0], 0)
    runner_up = max((scores.get(domain, 0) for domain in ordered[1:]), default=0)
    if top >= 1 and top - runner_up >= margin:
        return ordered[0], [ordered[0]]
    return None, [domain for domain in ordered if top - scores.get(domain, 0) < margin]


async def _best_of(
    domains: list[str], search_in: Callable[[str], Awaitable[RetrievalResult]]
) -> tuple[RetrievalResult, list[RetrievalResult]]:
    """Search the domains concurrently (each retrieval opens its own sessions) and keep the
    strongest result (the first domain wins a tie); a domain whose search fails is skipped."""
    outcomes = await asyncio.gather(*(search_in(domain) for domain in domains), return_exceptions=True)
    results = [outcome for outcome in outcomes if isinstance(outcome, RetrievalResult)]
    for domain, outcome in zip(domains, outcomes, strict=True):
        if isinstance(outcome, BaseException):
            logger.warning("domain_retrieval_failed", extra={"domain": domain}, exc_info=outcome)
    if not results:
        raise next(outcome for outcome in outcomes if isinstance(outcome, BaseException))
    best = max(results, key=_strength)
    return best, [result for result in results if result is not best]


async def _together(*awaitables: Awaitable[float]) -> list[float]:
    """Run concurrently; when one fails the others are cancelled and awaited before the error
    propagates (their sessions close right after), and the error keeps its own type."""
    tasks = [asyncio.ensure_future(awaitable) for awaitable in awaitables]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


def _analyze(
    question: str, domain: str, *, has_history: bool, rewritten_question: str | None, append_topics: bool = True
) -> QueryAnalysis:
    """The question's analysis in a domain; a follow-up is analysed as its standalone rewrite.
    ``append_topics``: RETRIEVAL_EMBED_TOPIC_SUFFIX (the glossary topics in the embedded text)."""
    if not rewritten_question or rewritten_question == question:
        return analyze_query(question, domain=domain, has_history=has_history, append_topics=append_topics)
    analysis = analyze_query(rewritten_question, domain=domain, has_history=True, append_topics=append_topics)
    analysis.original = question
    analysis.rewritten = True
    analysis.retrieval_query = build_retrieval_query(analysis, rewritten_question, append_topics=append_topics)
    return analysis


def _plan_in_domain(plan: QueryPlan, analysis: QueryAnalysis) -> QueryPlan:
    """An LLM plan applied to another analysis (another domain, or the planner's own rewrite of
    a follow-up): each part's glossary topics and full-text concepts are found again in it;
    the model's searches, regulations and clarifying questions stay."""
    related = glossary.RELATED_TOPICS.get(analysis.domain, {})
    parts: list[PlanPart] = []
    for part in plan.parts:
        topics = topics_in(" ".join([*part.search, part.question]), analysis.domain)
        implied = [name for topic in topics for name in related.get(topic, ()) if name not in topics]
        sub = replace(analysis, topics=topics, implied_topics=list(dict.fromkeys(implied)))
        parts.append(replace(part, topics=topics, concepts=keyword_concept_specs(sub, part.question, implied=True)))
    return replace(plan, parts=parts)


def _shared_parts(plan: QueryPlan | None) -> set[str]:
    """The parts the whole question's own searches (and its named regulations) count for: the
    part of a single-part plan, which is the whole question; none of a multi-part one."""
    return set(plan.part_ids) if plan is not None and len(plan.parts) == 1 else set()


def _part_vector(part: PlanPart, searches: list[_Search]) -> str | None:
    """The vector a part's planned regulations are searched with: its first (statutory) search."""
    embedded = {_text_key(item.text): item.vector for item in searches if item.vector is not None}
    return next((embedded[key] for key in map(_text_key, part.search) if key in embedded), None)


def _merge_hits(
    pool: dict[uuid.UUID, Candidate],
    hits: list[tuple[Candidate, float]],
    *,
    kind: Literal["vector", "keyword"],
    parts: set[str],
    question: bool,
    offset: int = 0,
) -> None:
    """Add a search's hits to the pool. The whole question's lists set ``vector_rank`` /
    ``vector_similarity`` (RETRIEVAL_MIN_SIMILARITY judges only these) and ``keyword_rank`` /
    ``keyword_score`` / ``keyword_tier``; every list adds its rank and tier to the parts it
    counts for and tags the chunk with them."""
    for rank, (candidate, value) in enumerate(hits, start=offset + 1):
        existing = pool.setdefault(candidate.chunk_id, candidate)
        if question and kind == "vector":
            existing.vector_rank = existing.vector_rank or rank
            existing.vector_similarity = existing.vector_similarity or value
        elif question:
            existing.keyword_rank = min(existing.keyword_rank or rank, rank)
            existing.keyword_score = max(existing.keyword_score or value, value)
            existing.keyword_tier = existing.keyword_tier or candidate.keyword_tier
        for part in parts:
            existing.parts.add(part)
            existing.part_ranks.setdefault(part, []).append((kind, rank))
            if kind == "keyword" and candidate.keyword_tier:
                existing.part_tiers.setdefault(part, candidate.keyword_tier)


async def _superseded(session: AsyncSession, candidates: list[Candidate]) -> set[uuid.UUID]:
    """Revoked documents among the candidates whose revoking regulation is a candidate too
    (``ranking.superseded_documents``; one relations query). A failing query only skips the demotion."""
    revoked = list({candidate.document_id for candidate in candidates if candidate.is_historical})
    if not revoked:
        return set()
    try:
        relations = await search.relations_for_documents(session, revoked)
    except SQLAlchemyError as exc:
        logger.warning("succession_lookup_failed", extra={"error": str(exc)[:300]})
        return set()
    return ranking.superseded_documents(candidates, relations)


def _part_traces(
    plan: QueryPlan,
    vector_searches: list[_Search],
    keyword_searches: list[_Search],
    refs: _References,
    support: dict[str, ctx.PartSupport],
) -> list[dict[str, Any]]:
    """Per plan part, for the debug view: its searches and their best hits (``shared``: a search
    of the whole question or of another part that counts for it), the planned regulations found
    and the chunks found in them, and whether (and by which rule) the evidence supports it."""
    entries: list[dict[str, Any]] = []
    for part in plan.parts:
        planned = refs.planned.get(part.id, {})
        found = [*refs.planned_articles.get(part.id, []), *(c for c, _ in refs.planned_hits.get(part.id, []))]
        planned_chunks = {candidate.chunk_id: candidate for candidate in found}
        entries.append({
            "id": part.id,
            "kind": part.kind,
            "question": part.question,
            "topics": part.topics,
            "vector": [
                {"text": item.text, "shared": item.group != part.id, "hits": _hit_briefs(item.hits)}
                for item in vector_searches if part.id in item.parts
            ],
            "keyword": [
                {
                    "queries": [{"tier": name, "tsquery": query} for name, query in item.queries],
                    "tiers": item.tier_log, "shared": item.group != part.id, "hits": _hit_briefs(item.hits),
                }
                for item in keyword_searches if part.id in item.parts
            ],
            "planned": {
                "regulations": [list(ref) for ref in part.regulations],
                "found": sorted(set(planned.values())),
                "chunks": [_brief(candidate) for candidate in list(planned_chunks.values())[:TRACE_PART_HITS]],
            },
            **support.get(part.id, ctx.PartSupport(False)).to_dict(),
        })
    return entries


def _hit_briefs(hits: list[tuple[Candidate, float]]) -> list[dict[str, Any]]:
    return [
        {**_brief(candidate), "rank": rank, "value": _round(value)}
        for rank, (candidate, value) in enumerate(hits[:TRACE_PART_HITS], start=1)
    ]


def _text_key(text: str) -> str:
    return " ".join(text.lower().split())


def _pointed_domain(result: RetrievalResult, decided: str | None) -> str | None:
    """Another domain the question clearly belongs to: its words decide for it, or a regulation
    it names is indexed only there (``other_domain_matches``)."""
    if decided is not None and decided != result.domain_used:
        return decided
    named = {match["domain"] for match in result.trace.get("other_domain_matches", [])}
    named = (named & set(DOMAINS)) - {result.domain_used}
    return named.pop() if len(named) == 1 else None


def _covered_parts(result: RetrievalResult) -> int:
    if result.part_coverage:
        return sum(result.part_coverage.values())
    return int(result.is_sufficient)


# Rules of context.assess_parts that tie a chunk to what a part is about (a regulation named or
# planned for it, its glossary topics); "concepts" and "similarity" rest on words a chunk shares
# with the question, which an unrelated regulation of the wrong domain can share too.
STRONG_SUPPORT_RULES = frozenset({"identifier", "planned", "topics"})


def _strongly_supported(result: RetrievalResult) -> bool:
    """Whether a part is supported by a regulation or by the part's topics. A question searched
    without a plan has only the whole-question gate: its verdict counts."""
    parts = result.trace.get("parts")
    if not parts:
        return result.is_sufficient
    return any(entry.get("supported") and entry.get("rule") in STRONG_SUPPORT_RULES for entry in parts)


def _strength(result: RetrievalResult) -> tuple[bool, int, float, float, float]:
    """How well a result answers, to compare domains: evidence that passed the gate, then the
    parts it covers, the best topic and concept coverage of its top three chunks (the evidence,
    else the near misses) and their mean relevance."""
    chunks = [item.candidate for item in result.evidence] or list(result.near_misses)
    top = sorted(chunks, key=lambda candidate: candidate.score, reverse=True)[:3]
    topic = max((candidate.features.get("topic_coverage", 0.0) for candidate in top), default=0.0)
    coverage = max((candidate.features.get("keyword_coverage", 0.0) for candidate in top), default=0.0)
    relevance = sum(candidate.relevance for candidate in top) / len(top) if top else 0.0
    return result.is_sufficient, _covered_parts(result), topic, coverage, relevance


def _as_of_year(analysis: QueryAnalysis) -> int | None:
    """The year a historical question asks about (amendments after it do not apply). The
    year of a cited regulation ("Pasal 17 UU 36 Tahun 2008") is not such a year."""
    if analysis.temporal_mode != "historical" or analysis.reference_year is None:
        return None
    if analysis.reference_year in {ref.year for ref in analysis.regulation_refs}:
        return None
    return analysis.reference_year


def _named_regulations(analysis: QueryAnalysis) -> frozenset[str]:
    """Regulations the question names by number ("Pasal 17 UU 36 Tahun 2008"): their older
    wording is what the user asks about. A name ("UU PPh") means the law as amended."""
    return frozenset(ref.key for ref in find_regulation_refs(analysis.original, include_aliases=False))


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
        "keyword_tier": candidate.keyword_tier,
    }
    if full:
        data.update(
            {
                "vector_rank": candidate.vector_rank,
                "keyword_rank": candidate.keyword_rank,
                "identifier_match": candidate.identifier_match,
                "planned_match": candidate.planned_match,
                "parts": sorted(candidate.parts),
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
