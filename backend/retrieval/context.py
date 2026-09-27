"""Context optimisation: from ranked candidates to a compact, citable evidence set.

    ranked candidates → dedupe (exact text; same article from another source)
                      → per-document cap (diversity) → token budget
                      → group by document, order by position → number citations

The same regulation often exists at several official sources (e.g. a POJK on both the
OJK site and SIKePO); only the highest-ranked copy of an article is kept.
"""

import re
from collections import Counter
from dataclasses import dataclass

from backend.config.settings import Settings
from backend.ingestion.text import sha256_text
from backend.retrieval.glossary import STOPWORDS
from backend.retrieval.query_understanding import QueryAnalysis
from backend.retrieval.types import Candidate, Evidence

_WORD = re.compile(r"[a-z0-9]+")
_PREFIXES = ("meng", "meny", "mem", "men", "me", "peng", "peny", "pem", "pen", "pe", "di", "ke", "ter", "ber", "se")
_SUFFIXES = ("nya", "kan", "lah", "an", "i")


def light_stem(word: str) -> str:
    """Crude Indonesian affix stripping - only used to estimate keyword coverage."""
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[: -len(suffix)]
            break
    for prefix in _PREFIXES:
        if word.startswith(prefix) and len(word) - len(prefix) >= 4:
            word = word[len(prefix):]
            break
    return word


def keyword_coverage(candidate: Candidate, keywords: list[str]) -> float:
    words = [word for word in keywords if word not in STOPWORDS and not word.isdigit()]
    if not words:
        return 0.0
    haystack = f"{candidate.heading} {candidate.text}".lower()
    stems = {light_stem(token) for token in _WORD.findall(haystack)}
    hits = sum(1 for word in words if light_stem(word) in stems or word in haystack)
    return hits / len(words)


@dataclass
class Selection:
    selected: list[Candidate]
    removed: list[dict[str, str]]
    tokens: int


def select_evidence(ranked: list[Candidate], analysis: QueryAnalysis, *, settings: Settings) -> Selection:
    selected: list[Candidate] = []
    removed: list[dict[str, str]] = []
    seen_text: set[str] = set()
    seen_legal: dict[tuple, str] = {}
    per_document: Counter = Counter()
    targeted = bool(analysis.regulation_refs)
    per_document_cap = settings.context_max_chunks_per_document + (3 if targeted else 0)
    tokens = 0
    for candidate in ranked:
        fingerprint = sha256_text(" ".join(candidate.text.lower().split())[:4000])
        if fingerprint in seen_text:
            removed.append({"chunk_id": str(candidate.chunk_id), "reason": "duplicate_text"})
            continue
        legal_key = (
            (candidate.regulation_key, candidate.article, candidate.paragraph, candidate.chunk_type)
            if candidate.regulation_key and candidate.article
            else None
        )
        if legal_key and legal_key in seen_legal and seen_legal[legal_key] != candidate.source_key:
            removed.append({"chunk_id": str(candidate.chunk_id), "reason": "same_article_other_source"})
            continue
        if per_document[candidate.document_id] >= per_document_cap:
            removed.append({"chunk_id": str(candidate.chunk_id), "reason": "document_cap"})
            continue
        if selected and tokens + candidate.token_count > settings.context_max_tokens:
            removed.append({"chunk_id": str(candidate.chunk_id), "reason": "token_budget"})
            continue
        selected.append(candidate)
        seen_text.add(fingerprint)
        if legal_key:
            seen_legal[legal_key] = candidate.source_key
        per_document[candidate.document_id] += 1
        tokens += candidate.token_count
        if len(selected) >= settings.context_max_chunks:
            break
    return Selection(selected=selected, removed=removed, tokens=tokens)


def number_evidence(selected: list[Candidate]) -> list[Evidence]:
    """Group by document (best document first) and order chunks by position."""
    order: list = []
    grouped: dict = {}
    for candidate in selected:
        if candidate.document_id not in grouped:
            grouped[candidate.document_id] = []
            order.append(candidate.document_id)
        grouped[candidate.document_id].append(candidate)
    evidence: list[Evidence] = []
    for document_id in order:
        for candidate in sorted(grouped[document_id], key=lambda item: item.chunk_index):
            evidence.append(Evidence(number=len(evidence) + 1, candidate=candidate))
    return evidence


def concept_coverage(candidate: Candidate, concepts: list[list[list[str]]]) -> float:
    """Share of query concepts present in the chunk; a concept counts when any of its
    glossary equivalents appears (so "governance" is satisfied by "tata kelola")."""
    if not concepts:
        return 0.0
    haystack = f"{candidate.heading} {candidate.text}".lower()
    stems = {light_stem(token) for token in _WORD.findall(haystack)}

    def present(words: list[str]) -> bool:
        return all(light_stem(word) in stems or word in haystack for word in words)

    hits = sum(1 for concept in concepts if any(present(alternative) for alternative in concept))
    return hits / len(concepts)


def is_sufficient(selected: list[Candidate], analysis: QueryAnalysis, *, settings: Settings) -> bool:
    """Is there plausible evidence to answer from? (Otherwise: explicit no-answer.)"""
    from backend.retrieval.query_understanding import keyword_concepts

    concepts = [concept for concept in keyword_concepts(analysis, analysis.original) if not concept[0][0].isdigit()]
    for candidate in selected:
        candidate.features["keyword_coverage"] = round(concept_coverage(candidate, concepts), 3)
    for candidate in selected:
        coverage = candidate.features["keyword_coverage"]
        if candidate.identifier_match:
            return True
        if (candidate.vector_similarity or 0.0) >= settings.retrieval_min_similarity and coverage >= 0.34:
            return True
        if len(concepts) >= 2 and coverage >= 0.6:
            return True
        if len(concepts) == 1 and coverage >= 1.0 and (candidate.keyword_score or 0) > 0:
            return True
    return False
