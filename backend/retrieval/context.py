"""Context optimisation: from ranked candidates to a compact, citable evidence set.

    ranked candidates → per-part minimum (a question with several plan parts, round-robin)
                      → dedupe (exact text; same article or near-identical text from another source)
                      → per-document and per-regulation cap (diversity) → token budget
                      → group by document, order by position → number citations
    selected evidence → sufficiency gate: the whole question (is_sufficient) or each plan part
                        (assess_parts: a question is answerable when any part is supported)

The same regulation often exists at several official sources (e.g. a POJK on both the
OJK site and SIKePO, a PMK at DJP and at JDIH Kemenkeu); only the highest-ranked copy of an
article is kept, near-identical text of another copy is dropped, and the copies share one
regulation quota.
"""

import functools
import re
import uuid
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from backend.config.settings import Settings
from backend.ingestion.text import sha256_text
from backend.retrieval import glossary
from backend.retrieval.glossary import STOPWORDS
from backend.retrieval.lexicon import ConceptSpec
from backend.retrieval.query_understanding import QueryAnalysis
from backend.retrieval.types import Candidate, Evidence

if TYPE_CHECKING:
    from backend.retrieval.planner import PlanPart, QueryPlan

_WORD = re.compile(r"[a-z0-9]+")
_PREFIXES = ("meng", "meny", "mem", "men", "me", "peng", "peny", "pem", "pen", "pe", "di", "ke", "ter", "ber", "se")
_SUFFIXES = ("nya", "kan", "lah", "an", "i")

# Two copies of a regulation from different sources whose chunks share this share of words
# (of the shorter one, when it has at least NEAR_DUPLICATE_MIN_WORDS distinct words) say the
# same thing: only the better-ranked one is kept.
NEAR_DUPLICATE_CONTAINMENT = 0.8
NEAR_DUPLICATE_MIN_WORDS = 12
# Chunks a targeted question (one naming its regulation) may take from one document / regulation, extra.
TARGETED_CAP_BONUS = 3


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
    tokens, stems = _vocabulary(candidate)
    hits = sum(1 for word in words if word in tokens or light_stem(word) in stems)
    return hits / len(words)


def _vocabulary(candidate: Candidate) -> tuple[set[str], set[str]]:
    """Whole words (and their stems) of a chunk. Matching whole words only keeps "ti" out
    of "ditetapkan" and "efek" out of "efektif"."""
    tokens = set(_WORD.findall(f"{candidate.heading} {candidate.text}".lower()))
    return tokens, {light_stem(token) for token in tokens}


@dataclass
class Selection:
    selected: list[Candidate]
    removed: list[dict[str, str]]
    tokens: int


def select_evidence(
    ranked: list[Candidate], analysis: QueryAnalysis, *, settings: Settings, part_ids: Sequence[str] = ()
) -> Selection:
    """The evidence for a question, in rank order.

    A question whose plan has several parts (``part_ids``) gets CONTEXT_MAX_CHUNKS_MULTIPART
    chunks instead of CONTEXT_MAX_CHUNKS, and at least CONTEXT_MIN_CHUNKS_PER_PART of them are
    tagged with each part (``Candidate.parts``): the parts take turns (round-robin, in plan
    order), each its best-ranked chunk still missing; the remaining places go by rank. Every
    chunk passes the same checks: no duplicate text, no article or near-identical text already
    taken from another source, CONTEXT_MAX_CHUNKS_PER_DOCUMENT per document and
    CONTEXT_MAX_CHUNKS_PER_REGULATION per regulation (its copies together; both +3 when the
    question names a regulation) and CONTEXT_MAX_TOKENS.
    """
    multipart = len(part_ids) > 1
    limit = settings.context_max_chunks_multipart if multipart else settings.context_max_chunks
    picker = _Picker(analysis, settings)
    if multipart and settings.context_min_chunks_per_part > 0:
        queues = {part: [candidate for candidate in ranked if part in candidate.parts] for part in part_ids}
        for turn in range(settings.context_min_chunks_per_part):
            for part in part_ids:
                if picker.count(part) > turn:
                    continue
                while queues[part] and len(picker.selected) < limit:
                    if picker.offer(queues[part].pop(0)):
                        break
    for candidate in ranked:
        if len(picker.selected) >= limit:
            break
        picker.offer(candidate)
    order = {candidate.chunk_id: index for index, candidate in enumerate(ranked)}
    selected = sorted(picker.selected, key=lambda candidate: order[candidate.chunk_id])
    removed = [{"chunk_id": str(chunk_id), "reason": reason} for chunk_id, reason in picker.removed.items()]
    return Selection(selected=selected, removed=removed, tokens=picker.tokens)


class _Picker:
    """The evidence taken so far and the checks a further chunk must pass. A chunk that fails a
    check never passes it later (the checks only get stricter as chunks are taken)."""

    def __init__(self, analysis: QueryAnalysis, settings: Settings) -> None:
        bonus = TARGETED_CAP_BONUS if analysis.regulation_refs else 0
        self.settings = settings
        self.document_cap = settings.context_max_chunks_per_document + bonus
        self.regulation_cap = settings.context_max_chunks_per_regulation + bonus
        self.selected: list[Candidate] = []
        self.removed: dict[uuid.UUID, str] = {}
        self.tokens = 0
        self._taken: set[uuid.UUID] = set()
        self._seen_text: set[str] = set()
        self._seen_legal: dict[tuple, str] = {}
        self._per_document: Counter = Counter()
        self._per_regulation: Counter = Counter()
        self._per_part: Counter = Counter()

    def count(self, part: str) -> int:
        return self._per_part[part]

    def offer(self, candidate: Candidate) -> bool:
        """Take the chunk when it passes every check; otherwise record why not."""
        if candidate.chunk_id in self._taken or candidate.chunk_id in self.removed:
            return False
        reason = self._rejection(candidate)
        if reason is not None:
            self.removed[candidate.chunk_id] = reason
            return False
        self.selected.append(candidate)
        self._taken.add(candidate.chunk_id)
        self._seen_text.add(_fingerprint(candidate))
        legal_key = _legal_key(candidate)
        if legal_key:
            self._seen_legal[legal_key] = candidate.source_key
        self._per_document[candidate.document_id] += 1
        self._per_regulation[candidate.regulation_key or candidate.document_id] += 1
        self._per_part.update(candidate.parts)
        self.tokens += candidate.token_count
        return True

    def _rejection(self, candidate: Candidate) -> str | None:
        if _fingerprint(candidate) in self._seen_text:
            return "duplicate_text"
        legal_key = _legal_key(candidate)
        if legal_key and legal_key in self._seen_legal and self._seen_legal[legal_key] != candidate.source_key:
            return "same_article_other_source"
        if any(_near_duplicate(candidate, other) for other in self.selected):
            return "near_duplicate_other_source"
        if self._per_document[candidate.document_id] >= self.document_cap:
            return "document_cap"
        if self._per_regulation[candidate.regulation_key or candidate.document_id] >= self.regulation_cap:
            return "regulation_cap"
        if self.selected and self.tokens + candidate.token_count > self.settings.context_max_tokens:
            return "token_budget"
        return None


def _fingerprint(candidate: Candidate) -> str:
    return sha256_text(" ".join(candidate.text.lower().split())[:4000])


def _legal_key(candidate: Candidate) -> tuple | None:
    if candidate.regulation_key and candidate.article:
        return candidate.regulation_key, candidate.article, candidate.paragraph, candidate.chunk_type
    return None


def _near_duplicate(candidate: Candidate, other: Candidate) -> bool:
    """The same regulation's text from another source, chunked differently (DJP and JDIH
    Kemenkeu copies): most words of the shorter chunk occur in the other one."""
    if (
        not candidate.regulation_key
        or candidate.regulation_key != other.regulation_key
        or candidate.source_key == other.source_key
    ):
        return False
    words, other_words = set(_WORD.findall(candidate.text.lower())), set(_WORD.findall(other.text.lower()))
    smaller = min(len(words), len(other_words))
    if smaller < NEAR_DUPLICATE_MIN_WORDS:
        return False
    return len(words & other_words) / smaller >= NEAR_DUPLICATE_CONTAINMENT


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


def concept_hits(candidate: Candidate, concepts: list[list[list[str]]]) -> list[bool]:
    """Per query concept: is it present in the chunk? A concept counts when any of its
    glossary equivalents appears (so "governance" is satisfied by "tata kelola")."""
    tokens, stems = _vocabulary(candidate)

    def present(words: list[str]) -> bool:
        return all(word in tokens or light_stem(word) in stems for word in words)

    return [any(present(alternative) for alternative in concept) for concept in concepts]


def phrase_hits(candidate: Candidate, concepts: list[list[list[str]]]) -> list[bool]:
    """Like ``concept_hits``, but a phrase must occur as written, word after word ("jasa lain",
    not "jasa ... lain" anywhere in the chunk); each word may carry affixes (light_stem)."""
    sequence = _WORD.findall(f"{candidate.heading} {candidate.text}".lower())
    stems = [light_stem(token) for token in sequence]

    def at(position: int, word: str) -> bool:
        return sequence[position] == word or stems[position] == light_stem(word)

    def present(words: list[str]) -> bool:
        span = len(words)
        return span > 0 and any(
            all(at(start + offset, word) for offset, word in enumerate(words))
            for start in range(len(sequence) - span + 1)
        )

    return [any(present(alternative) for alternative in concept) for concept in concepts]


def concept_coverage(candidate: Candidate, concepts: list[list[list[str]]]) -> float:
    """Share of query concepts present in the chunk."""
    if not concepts:
        return 0.0
    return sum(concept_hits(candidate, concepts)) / len(concepts)


# Full-text tiers that required (nearly) every concept of the question (search.build_concept_queries).
STRICT_KEYWORD_TIERS = frozenset({"all", "all_but_one"})
# For a plan part, two of its rarest concepts found together also count as a strict match.
PART_STRICT_TIERS = STRICT_KEYWORD_TIERS | {"pairs"}
# A chunk this high in one of a part's vector searches counts as close to the part (rule c).
PART_TOP_RANK = 10
# A part concept found in at most this share of the domain's chunks is distinctive (unknown df:
# distinctive, as full-text search orders it); common words say little about relevance.
DISTINCTIVE_DF = 0.05
# Share of a part's topics (or, without topics, of its distinctive concepts) a chunk must contain.
PART_MIN_COVERAGE = 0.5
# Without topics and without similarity, a strictly matched chunk must contain this share of the
# part's distinctive concepts (as the whole-question gate): shared everyday words are not enough.
PART_MIN_STRICT_COVERAGE = 0.6


def question_concepts(analysis: QueryAnalysis) -> tuple[list[list[list[str]]], int]:
    """The whole question's gate concepts (numbers left out) and how many of them, first, are
    its glossary topics."""
    from backend.retrieval.query_understanding import keyword_concepts

    concepts = [concept for concept in keyword_concepts(analysis, analysis.original) if not concept[0][0].isdigit()]
    return concepts, min(len(analysis.topics), len(concepts))


def annotate_coverage(selected: list[Candidate], analysis: QueryAnalysis) -> tuple[list[list[list[str]]], int]:
    """Record on each chunk the share of the question's concepts (``keyword_coverage``) and of its
    topics (``topic_coverage``) it contains; returns the concepts and the number of topics."""
    concepts, n_topic = question_concepts(analysis)
    for candidate in selected:
        hits = concept_hits(candidate, concepts)
        candidate.features["keyword_coverage"] = round(sum(hits) / len(concepts), 3) if concepts else 0.0
        if n_topic:
            candidate.features["topic_coverage"] = round(sum(hits[:n_topic]) / n_topic, 3)
    return concepts, n_topic


def is_sufficient(selected: list[Candidate], analysis: QueryAnalysis, *, settings: Settings) -> bool:
    """Is there plausible evidence to answer from? (Otherwise: explicit no-answer.) The gate of
    a question searched without a plan; a planned question is judged part by part (assess_parts).

    Vector similarity alone cannot tell relevant from unrelated chunks (with some embedding
    models every chunk scores ~0.55-0.62), so a similar chunk must also cover the query's
    concepts. When the question names glossary topics (keyword_concepts lists them first),
    half of the topics must be present: generic words shared with unrelated regulations
    ("pajak", "bulan") are not enough. Covering most concepts is not enough on its own
    either: the chunk must also be similar, or match a strict full-text tier.
    """
    concepts, n_topic = annotate_coverage(selected, analysis)
    min_similarity = settings.retrieval_min_similarity
    if not concepts:
        # Nothing distinctive to match (e.g. "apa itu pajak?"): rely on the similarity floor.
        return any(
            candidate.identifier_match or (candidate.vector_similarity or 0.0) >= min_similarity
            for candidate in selected
        )
    for candidate in selected:
        coverage = candidate.features["keyword_coverage"]
        if candidate.identifier_match:
            return True
        similar = (candidate.vector_similarity or 0.0) >= min_similarity
        if similar and (
            (n_topic and candidate.features["topic_coverage"] >= 0.5 and coverage >= 0.25)
            or (not n_topic and coverage >= 0.34)
        ):
            return True
        # Common words shared by chance (found by the loose "any" tier, or only by the
        # coverage count) do not count without similarity or a strict full-text match.
        if len(concepts) >= 2 and coverage >= 0.6 and (similar or candidate.keyword_tier in STRICT_KEYWORD_TIERS):
            return True
        if len(concepts) == 1 and coverage >= 1.0 and (candidate.keyword_score or 0) > 0:
            return True
    return False


# -- per-part gate --------------------------------------------------------------------------------


@dataclass(frozen=True)
class PartSupport:
    """Whether the evidence supports a plan part, and through which rule and chunk:
    "identifier" (a regulation the user named), "planned" (a regulation the plan proposed, at
    its article or with a distinctive concept of the part), "topics" (the part's topics, in a
    chunk close to the part), "concepts" (no topics: its distinctive concepts, in a similar or
    strictly matched chunk) or "similarity" (nothing to match: the similarity floor)."""

    supported: bool
    rule: str | None = None
    chunk_id: uuid.UUID | None = None

    def to_dict(self) -> dict[str, str | bool | None]:
        chunk_id = str(self.chunk_id) if self.chunk_id else None
        return {"supported": self.supported, "rule": self.rule, "chunk_id": chunk_id}


def distinctive(spec: ConceptSpec, max_df: float = DISTINCTIVE_DF) -> bool:
    """A concept that says what a chunk is about: a glossary topic or content word (not an
    implied topic or a number) that is required in full-text search and at most ``max_df``
    common (an unknown df counts as rare)."""
    return spec.kind in ("topic", "word") and not spec.optional and (spec.df is None or spec.df < max_df)


@functools.lru_cache(maxsize=1024)
def topic_terms(topic: str, domain: str) -> tuple[tuple[str, ...], ...]:
    """A glossary topic's searchable wordings as word tuples: the canonical and its variants
    (not slang or brand names, which regulations do not use)."""
    variants = glossary.synonyms_for(domain).get(topic, ())
    terms = (tuple(_WORD.findall(term.lower())) for term in (topic, *variants) if glossary.searchable(term))
    return tuple(dict.fromkeys(term for term in terms if term))


def assess_parts(
    selected: list[Candidate],
    plan: "QueryPlan",
    analysis: QueryAnalysis,
    *,
    settings: Settings,
    named_parts: Mapping[str, Collection[str]] | None = None,
) -> dict[str, PartSupport]:
    """Per plan part: is it supported by a selected chunk tagged with it (``Candidate.parts``;
    a chunk found only by the whole question's searches counts for every part)? A chunk
    supports a part when:

    (a) it belongs to a regulation the user named for this part (``identifier_match``;
        ``named_parts``: regulation key -> the parts that name it, ``planner.parts_naming``;
        without it, a named regulation counts for every part);
    (b) it belongs to a regulation the plan proposed for the part (``planned_match``) and is the
        planned article or contains a distinctive concept of the part (other than a broad topic
        of glossary.GENERIC_TOPICS, when the part has specific ones);
    (c) the part has specific topics (not glossary.GENERIC_TOPICS): it contains half of them,
        as phrases, and is close to the part (in the top PART_TOP_RANK of one of the part's
        vector searches, found by a strict tier of its keyword search, or similar to the
        question above RETRIEVAL_MIN_SIMILARITY);
    (d) the part has no specific topics: it contains half of the part's distinctive concepts and
        is similar to the question, or PART_MIN_STRICT_COVERAGE of them and is strictly matched;
        without distinctive concepts the similarity floor alone decides.

    The chunks' question-level coverage features are recorded as well (``annotate_coverage``).
    """
    annotate_coverage(selected, analysis)
    return {
        part.id: _assess_part(
            part, [candidate for candidate in selected if part.id in candidate.parts or not candidate.parts],
            analysis, settings, named_parts,
        )
        for part in plan.parts
    }


def _assess_part(
    part: "PlanPart",
    chunks: list[Candidate],
    analysis: QueryAnalysis,
    settings: Settings,
    named_parts: Mapping[str, Collection[str]] | None = None,
) -> PartSupport:
    topics = [
        [list(term) for term in topic_terms(topic, analysis.domain)]
        for topic in part.topics
        if topic not in glossary.GENERIC_TOPICS
    ]
    topics = [terms for terms in topics if terms]
    concepts = [spec.terms() for spec in part.concepts if distinctive(spec)]
    # A chunk of a regulation planned for a part with specific topics must say something specific
    # to the part: a broad topic ("pajak pertambahan nilai") runs through every regulation planned for it.
    broad = {
        " ".join(term) for topic in part.topics if topic in glossary.GENERIC_TOPICS
        for term in topic_terms(topic, analysis.domain)
    }
    planned_concepts = [
        spec.terms() for spec in part.concepts
        if distinctive(spec) and not (topics and spec.kind == "topic" and broad & set(spec.alternatives))
    ]
    planned: dict[str, set[str]] = {}  # planned regulation -> its planned articles (none: the whole regulation)
    for key, article in part.regulations:
        planned.setdefault(key, set()).update([article] if article else [])
    floor = settings.retrieval_min_similarity
    for candidate in chunks:
        # A named regulation answers the parts that name it; for another part it is judged like any chunk.
        if candidate.identifier_match and (
            named_parts is None or part.id in named_parts.get(candidate.regulation_key or "", (part.id,))
        ):
            return PartSupport(True, "identifier", candidate.chunk_id)
        # A chunk tagged with the part is judged by the part's searches, an untagged one by the question's.
        if part.id in candidate.parts:
            tier = candidate.part_tiers.get(part.id)
            ranks = [rank for kind, rank in candidate.part_ranks.get(part.id, ()) if kind == "vector"]
        else:
            tier = candidate.keyword_tier
            ranks = [candidate.vector_rank] if candidate.vector_rank is not None else []
        similar = (candidate.vector_similarity or 0.0) >= floor
        strict = tier in PART_STRICT_TIERS
        close = bool(ranks) and min(ranks) <= PART_TOP_RANK
        concept_found = phrase_hits(candidate, concepts) if concepts else []
        if candidate.planned_match and candidate.regulation_key in planned and (
            (candidate.article and candidate.article in planned[candidate.regulation_key])
            or any(phrase_hits(candidate, planned_concepts))
        ):
            return PartSupport(True, "planned", candidate.chunk_id)
        if topics:
            coverage = sum(phrase_hits(candidate, topics)) / len(topics)
            if coverage >= PART_MIN_COVERAGE and (close or strict or similar):
                return PartSupport(True, "topics", candidate.chunk_id)
        elif concepts:
            coverage = sum(concept_found) / len(concepts)
            if (similar and coverage >= PART_MIN_COVERAGE) or (strict and coverage >= PART_MIN_STRICT_COVERAGE):
                return PartSupport(True, "concepts", candidate.chunk_id)
        elif similar:
            return PartSupport(True, "similarity", candidate.chunk_id)
    return PartSupport(False)
