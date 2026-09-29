"""Configurable ranking of hybrid-retrieval candidates.

    final = W_rel  * relevance      (weighted reciprocal-rank fusion of vector + keyword)
          + W_auth * authority      (official regulator > codification > uploads)
          + W_stat * status         (current mode: active > unknown > inactive/revoked)
          + W_meta * metadata_match (regulation number, article, type, issuer, tax type)
          + W_rec  * recency        (only meaningful when the user asks for the latest)
          + W_title* title_match    (query terms found in the regulation's title/subject)
          + chunk-type prior        (regulation body > elucidation > attachments > preamble)
          - W_off  * off_topic      (tax catalogue entries without a tax category)

Every weight comes from settings (``RANKING_WEIGHT_*``) and every feature value is kept
on the candidate, so the RAG debug view can explain exactly why a chunk ranked where it
did. Official regulatory text therefore cannot be outranked by a lower-authority source
merely because of a slightly higher embedding similarity.
"""

import re
from datetime import date

from backend.config.settings import Settings
from backend.ingestion import status as st
from backend.retrieval import glossary
from backend.retrieval.context import light_stem
from backend.retrieval.glossary import STOPWORDS
from backend.retrieval.query_understanding import QueryAnalysis
from backend.retrieval.types import Candidate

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


def fuse(
    candidates: dict,  # chunk_id -> Candidate
    *,
    settings: Settings,
) -> None:
    """Weighted reciprocal-rank fusion, normalised to [0, 1]."""
    k = settings.retrieval_rrf_k
    w_sem = settings.ranking_weight_semantic
    w_kw = settings.ranking_weight_keyword
    best_possible = (w_sem + w_kw) / (k + 1) or 1.0
    for candidate in candidates.values():
        score = 0.0
        if candidate.vector_rank is not None:
            score += w_sem / (k + candidate.vector_rank)
        if candidate.keyword_rank is not None:
            score += w_kw / (k + candidate.keyword_rank)
        normalized = min(1.0, score / best_possible)
        if candidate.identifier_match:
            # Chunks of an explicitly named regulation are lifted above unrelated
            # documents while keeping their relative (in-document) relevance order.
            floor = 0.7 if candidate.article_match else 0.55
            normalized = floor + (1.0 - floor) * normalized
        candidate.relevance = normalized


def score_candidates(candidates: list[Candidate], analysis: QueryAnalysis, *, settings: Settings) -> None:
    newest_year = max((candidate.year or 0) for candidate in candidates) if candidates else 0
    oldest_year = min((candidate.year or newest_year) for candidate in candidates) if candidates else 0
    wanted_issuers = {glossary.INSTITUTION_ISSUERS[name] for name in analysis.institutions if name in glossary.INSTITUTION_ISSUERS}
    wanted_articles = {ref.article for ref in analysis.article_refs}
    wanted_keys = set(analysis.regulation_keys)
    recency_weight = settings.ranking_weight_recency * (4.0 if analysis.wants_latest else 1.0)
    query_stems = _query_stems(analysis)

    for candidate in candidates:
        status_score = _status_score(candidate, analysis)
        metadata = 0.0
        if candidate.regulation_key and candidate.regulation_key in wanted_keys:
            metadata += 1.0
        if wanted_articles and candidate.article and candidate.article.replace("Pasal ", "") in wanted_articles:
            metadata += 0.5 if (candidate.identifier_match or not wanted_keys) else 0.15
        if analysis.document_types and candidate.document_type in analysis.document_types:
            metadata += 0.2
        if wanted_issuers and candidate.issuer in wanted_issuers:
            metadata += 0.2
        jenis = (candidate.tags or {}).get("jenis_pajak")
        if analysis.tax_types and jenis and set(jenis).intersection(analysis.tax_types):
            metadata += 0.2
        metadata = min(metadata, 1.5)
        # The DJP catalogue also lists laws without a tax category (Mata Uang, Mahkamah
        # Agung, ...): down-rank them softly. A missing key means "not enriched yet".
        off_topic = 1.0 if candidate.domain == "tax" and jenis is not None and not (set(jenis) - {"Lainnya"}) else 0.0
        recency = 0.0
        if candidate.year and newest_year > oldest_year:
            recency = (candidate.year - oldest_year) / (newest_year - oldest_year)
        title = title_match(candidate, query_stems)
        prior = CHUNK_TYPE_PRIOR.get(candidate.chunk_type, 0.0)
        if analysis.intent in {"definition", "procedure", "summarization"} and candidate.chunk_type in {"faq", "abstract"}:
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
        )


_WORD = re.compile(r"[a-z0-9]+")


def _query_stems(analysis: QueryAnalysis) -> set[str]:
    """Distinctive query stems (content words + canonical glossary terms)."""
    words = set(analysis.keywords)
    for topic in analysis.topics:
        words.update(_WORD.findall(topic.lower()))
    return {
        light_stem(word)
        for word in words
        if word not in STOPWORDS and word not in COMMON_TITLE_WORDS and not word.isdigit() and len(word) > 2
    }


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
    for candidate, rerank in zip(candidates, scores):
        normalized = (candidate.score - bottom) / spread
        candidate.rerank_score = rerank
        candidate.features["rerank"] = round(rerank, 4)
        candidate.score = (1 - weight) * normalized + weight * rerank


def effective_on(candidate: Candidate, on: date) -> bool | None:
    if candidate.effective_date is None:
        return None
    return candidate.effective_date <= on
