"""Configurable ranking of hybrid-retrieval candidates.

    final = W_rel  * relevance      (weighted reciprocal-rank fusion of vector + keyword lists)
          + W_auth * authority      (official regulator > codification > uploads)
          + W_stat * status         (current mode: active > unknown > inactive/revoked)
          + W_meta * metadata_match (regulation number, article, type, issuer, tax type)
          + W_rec  * recency        (only meaningful when the user asks for the latest)
          + W_title* title_match    (distinctive query terms found in the regulation's title/subject)
          + chunk-type prior        (regulation body > elucidation > attachments > preamble)
          - W_off  * off_topic      (tax catalogue entries whose only category is "Lainnya")
          - succession_demotion     (current mode: revoked, and the regulation that revoked it was found too)

Relevance is fused per plan part: the whole question's lists and each part's own searches
are scored separately and a chunk keeps its best, so a part's best chunk competes with the
question's. Every weight comes from settings (``RANKING_WEIGHT_*``, RANKING_SUCCESSION_DEMOTION)
and every feature value is kept on the candidate, so the RAG debug view can explain exactly
why a chunk ranked where it did. Official regulatory text therefore cannot be outranked by a
lower-authority source merely because of a slightly higher embedding similarity.
"""

import re
import uuid
from collections.abc import Collection, Iterable
from datetime import date
from typing import TYPE_CHECKING

from backend.config.settings import Settings
from backend.ingestion import status as st
from backend.ingestion.legal_metadata import find_regulation_refs
from backend.retrieval import context as ctx
from backend.retrieval import glossary, lexicon
from backend.retrieval.context import light_stem
from backend.retrieval.glossary import STOPWORDS
from backend.retrieval.query_understanding import QueryAnalysis
from backend.retrieval.types import Candidate

if TYPE_CHECKING:
    from backend.retrieval.planner import QueryPlan

CHUNK_TYPE_PRIOR = {
    "body": 0.0,
    "text": 0.0,
    "elucidation": -0.02,
    "faq": -0.02,
    "abstract": -0.04,
    "attachment": -0.06,
    "preamble": -0.08,
    "closing": -0.12,
}
# A chunk of a regulation the plan proposed at its planned article is lifted this much more.
PLANNED_ARTICLE_BONUS = 0.15
# An attachment with a part concept this rare (a commodity list: "cangkang", "sawit") is the
# answer itself, not an appendix: its chunk-type prior is dropped.
ATTACHMENT_CONCEPT_MAX_DF = 0.01
# Query words in more of a domain's chunks than this say nothing about a title ("pajak", "barang").
TITLE_MAX_DF = 0.05
# Title words of a tax regulation: a DJP catalogue entry tagged only "Lainnya" with one of these
# in its title is still a tax rule (Bea Meterai, Kawasan Berikat, ...).
TAX_TITLE_STEMS = frozenset(
    {"pajak", "ppn", "pph", "ppnbm", "bea", "cukai", "meterai", "materai", "pabean", "faktur", "fiskal", "pbb", "bphtb"}
)
TAX_TITLE_WORDS = frozenset({"berikat", "kepabeanan", "perpajakan"})
# The relation label (search.relations_for_documents) naming the regulation that revoked a document.
REVOKED_BY = "Dicabut oleh"


def fuse(
    candidates: dict,  # chunk_id -> Candidate
    *,
    settings: Settings,
) -> None:
    """Weighted reciprocal-rank fusion, normalised to [0, 1]: the best of the whole question's
    lists (``vector_rank`` + ``keyword_rank``) and of each plan part's lists (``part_ranks``),
    each normalised as if it were one vector and one keyword list. Chunks of a regulation the
    user named are lifted to 0.55 (0.7 at a named article); chunks of a regulation the plan
    proposed to RETRIEVAL_PLANNED_REF_FLOOR (+0.15 at a planned article)."""
    k = settings.retrieval_rrf_k
    weights = {"vector": settings.ranking_weight_semantic, "keyword": settings.ranking_weight_keyword}
    best_possible = (weights["vector"] + weights["keyword"]) / (k + 1) or 1.0
    for candidate in candidates.values():
        question = [("vector", candidate.vector_rank), ("keyword", candidate.keyword_rank)]
        groups = [question, *candidate.part_ranks.values()]
        score = max(
            sum(weights[kind] / (k + rank) for kind, rank in group if rank is not None) for group in groups
        )
        normalized = min(1.0, score / best_possible)
        floor = 0.0
        if candidate.identifier_match:
            # Chunks of an explicitly named regulation are lifted above unrelated
            # documents while keeping their relative (in-document) relevance order.
            floor = 0.7 if candidate.article_match else 0.55
        elif candidate.planned_match:
            # Proposed, not asked for: lifted less, so a named regulation still comes first.
            floor = settings.retrieval_planned_ref_floor
            if candidate.article_match:
                floor = min(1.0, floor + PLANNED_ARTICLE_BONUS)
        if floor:
            normalized = floor + (1.0 - floor) * normalized
        candidate.relevance = normalized


def score_candidates(
    candidates: list[Candidate],
    analysis: QueryAnalysis,
    *,
    settings: Settings,
    plan: "QueryPlan | None" = None,
    superseded: Collection[uuid.UUID] = frozenset(),
) -> None:
    """Feature scores of the fused candidates. ``plan``: the question's plan (rare part concepts
    lift attachments); ``superseded``: documents whose revoking regulation is among the
    candidates (``superseded_documents``), demoted in current mode unless the user named them."""
    newest_year = max((candidate.year or 0) for candidate in candidates) if candidates else 0
    oldest_year = min((candidate.year or newest_year) for candidate in candidates) if candidates else 0
    wanted_issuers = {glossary.INSTITUTION_ISSUERS[name] for name in analysis.institutions if name in glossary.INSTITUTION_ISSUERS}
    wanted_articles = {ref.article for ref in analysis.article_refs}
    wanted_keys = set(analysis.regulation_keys)
    recency_weight = settings.ranking_weight_recency * (4.0 if analysis.wants_latest else 1.0)
    query_stems = _query_stems(analysis)
    tax_types = inherited_tax_types(candidates)
    rare_concepts = _rare_part_concepts(plan)
    current = analysis.temporal_mode != "historical"

    for candidate in candidates:
        status_score = _status_score(candidate, analysis)
        jenis = tax_types.get(candidate.regulation_key or "") or (candidate.tags or {}).get("jenis_pajak")
        metadata = 0.0
        if candidate.regulation_key and candidate.regulation_key in wanted_keys:
            metadata += 1.0
        if wanted_articles and candidate.article and candidate.article.replace("Pasal ", "") in wanted_articles:
            metadata += 0.5 if (candidate.identifier_match or not wanted_keys) else 0.15
        if analysis.document_types and candidate.document_type in analysis.document_types:
            metadata += 0.2
        if wanted_issuers and candidate.issuer in wanted_issuers:
            metadata += 0.2
        if analysis.tax_types and jenis and set(jenis).intersection(analysis.tax_types):
            metadata += 0.2
        metadata = min(metadata, 1.5)
        # The DJP catalogue also lists laws without a tax category (Mata Uang, Mahkamah
        # Agung, ...): down-rank those tagged only "Lainnya" softly, unless the title shows a tax
        # rule. A missing key or an empty list means "not categorised" (hundreds of tax rules,
        # e.g. PMK 131/2018 Kawasan Berikat); the source copies of a regulation share their tags.
        off_topic = 1.0 if (
            candidate.domain == "tax" and jenis and set(jenis) == {"Lainnya"} and not _tax_title(candidate)
        ) else 0.0
        succession = 1.0 if (
            current and candidate.document_id in superseded and not candidate.identifier_match
        ) else 0.0
        recency = 0.0
        if candidate.year and newest_year > oldest_year:
            recency = (candidate.year - oldest_year) / (newest_year - oldest_year)
        title = title_match(candidate, query_stems)
        prior = CHUNK_TYPE_PRIOR.get(candidate.chunk_type, 0.0)
        if analysis.intent in {"definition", "procedure", "summarization"} and candidate.chunk_type in {"faq", "abstract"}:
            prior = 0.0
        if candidate.chunk_type == "attachment" and rare_concepts and _names_rare_concept(candidate, rare_concepts):
            prior = 0.0
        candidate.features = {
            "relevance": round(candidate.relevance, 4),
            "authority": round(candidate.authority, 4),
            "status": round(status_score, 4),
            "metadata": round(metadata, 4),
            "recency": round(recency, 4),
            "title_match": round(title, 4),
            "chunk_prior": prior,
            "off_topic": off_topic,
            "succession": succession,
        }
        candidate.score = (
            candidate.relevance
            + settings.ranking_weight_authority * candidate.authority
            + settings.ranking_weight_status * status_score
            + settings.ranking_weight_metadata * metadata
            + recency_weight * recency
            + settings.ranking_weight_title * title
            + prior
            - settings.ranking_weight_off_topic * off_topic
            - settings.ranking_succession_demotion * succession
        )


def inherited_tax_types(candidates: Iterable[Candidate]) -> dict[str, list[str]]:
    """Per regulation key, the DJP tax categories (``tags.jenis_pajak``) of all its copies in the
    pool: a JDIH Kemenkeu copy (never tagged) is scored like the DJP copy of the same regulation."""
    merged: dict[str, list[str]] = {}
    for candidate in candidates:
        jenis = (candidate.tags or {}).get("jenis_pajak")
        if candidate.regulation_key and isinstance(jenis, list) and jenis:
            bucket = merged.setdefault(candidate.regulation_key, [])
            bucket.extend(name for name in jenis if name not in bucket)
    return merged


def superseded_documents(
    candidates: Iterable[Candidate], relations: dict[uuid.UUID, list[dict[str, str]]]
) -> set[uuid.UUID]:
    """Documents whose revoking regulation is itself among the candidates: their current
    successor was found, so the revoked wording should not outrank it. ``relations`` are the
    documents' succession links (``search.relations_for_documents``); a revoking regulation is
    recognised by its regulation key or its document number."""
    pool = list(candidates)
    keys = {candidate.regulation_key for candidate in pool if candidate.regulation_key}
    numbers = {_number(candidate.document_number) for candidate in pool if candidate.document_number}
    own_keys = {candidate.document_id: candidate.regulation_key for candidate in pool}
    superseded: set[uuid.UUID] = set()
    for document_id, links in relations.items():
        for link in links:
            if link.get("relation") != REVOKED_BY or not link.get("reference"):
                continue
            reference = link["reference"]
            successors = {ref.key for ref in find_regulation_refs(reference)} - {own_keys.get(document_id)}
            if successors & keys or _number(reference) in numbers:
                superseded.add(document_id)
                break
    return superseded


def _number(value: str) -> str:
    return " ".join(value.lower().split())


def _tax_title(candidate: Candidate) -> bool:
    words = _WORD.findall(f"{candidate.title} {candidate.subject or ''}".lower())
    return any(word in TAX_TITLE_WORDS or lexicon.stem(word) in TAX_TITLE_STEMS for word in words)


def _rare_part_concepts(plan: "QueryPlan | None") -> dict[str, list[list[list[str]]]]:
    """Per plan part, its rarest concepts (df below ATTACHMENT_CONCEPT_MAX_DF, or unknown)."""
    if plan is None:
        return {}
    rare = {
        part.id: [spec.terms() for spec in part.concepts if ctx.distinctive(spec, ATTACHMENT_CONCEPT_MAX_DF)]
        for part in plan.parts
    }
    return {part: concepts for part, concepts in rare.items() if concepts}


def _names_rare_concept(candidate: Candidate, rare: dict[str, list[list[list[str]]]]) -> bool:
    """Does the chunk name a rare concept of one of its parts (of any part when it is untagged)?"""
    parts = candidate.parts or rare.keys()
    return any(any(ctx.phrase_hits(candidate, rare[part])) for part in parts if part in rare)


_WORD = re.compile(r"[a-z0-9]+")


def _query_stems(analysis: QueryAnalysis) -> set[str]:
    """Distinctive query stems (content words + canonical glossary terms); words common in the
    domain's chunks (df at least TITLE_MAX_DF, lexicon.df_ratio) are left out."""
    words = set(analysis.keywords)
    for topic in analysis.topics:
        words.update(_WORD.findall(topic.lower()))
    return {
        light_stem(word)
        for word in words
        if word not in STOPWORDS and word not in COMMON_TITLE_WORDS and not word.isdigit() and len(word) > 2
        and not _common_word(analysis.domain, word)
    }


def _common_word(domain: str, word: str) -> bool:
    ratio = lexicon.df_ratio(domain, word)
    return ratio is not None and ratio >= TITLE_MAX_DF


COMMON_TITLE_WORDS = frozenset({"peraturan", "ketentuan", "tentang", "nomor", "tahun", "pasal", "ayat"})


def title_match(candidate: Candidate, query_stems: set[str]) -> float:
    """Share of distinctive query terms that appear in the document title/subject."""
    if not query_stems:
        return 0.0
    title = f"{candidate.title} {candidate.subject or ''}".lower()
    title_stems = {light_stem(word) for word in _WORD.findall(title)}
    return len(query_stems & title_stems) / len(query_stems)


def _status_score(candidate: Candidate, analysis: QueryAnalysis) -> float:
    if analysis.temporal_mode == "historical":
        # Historical questions: prefer documents that existed at the reference date.
        if analysis.reference_year and candidate.year:
            return 1.0 if candidate.year <= analysis.reference_year else 0.2
        return 0.6
    return {st.ACTIVE: 1.0, st.UNKNOWN: 0.6, st.INACTIVE: 0.0, st.REVOKED: 0.0}.get(candidate.status, 0.5)


def apply_rerank(candidates: list[Candidate], scores: list[float], *, weight: float) -> None:
    """Blend reranker scores (0..1) with the normalised feature score."""
    if not candidates:
        return
    top = max(candidate.score for candidate in candidates)
    bottom = min(candidate.score for candidate in candidates)
    spread = (top - bottom) or 1.0
    for candidate, rerank in zip(candidates, scores, strict=False):  # a reranker may score fewer
        normalized = (candidate.score - bottom) / spread
        candidate.rerank_score = rerank
        candidate.features["rerank"] = round(rerank, 4)
        candidate.score = (1 - weight) * normalized + weight * rerank


def effective_on(candidate: Candidate, on: date) -> bool | None:
    if candidate.effective_date is None:
        return None
    return candidate.effective_date <= on
