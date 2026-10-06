import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from backend.ingestion import status as st

if TYPE_CHECKING:
    from backend.retrieval.planner import QueryPlan
    from backend.retrieval.query_understanding import QueryAnalysis


@dataclass
class RetrievalFilters:
    # Required by RetrievalService.retrieve; retrieve_question replaces it with the domain it resolves.
    domain: str = ""
    sources: list[str] = field(default_factory=list)
    document_types: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)
    document_ids: list[uuid.UUID] = field(default_factory=list)
    year_from: int | None = None
    year_to: int | None = None


@dataclass
class Candidate:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int
    chunk_type: str
    heading: str
    text: str
    token_count: int
    article: str | None
    article_end: str | None
    paragraph: str | None
    clause: str | None
    hierarchy: str | None
    chapter: str | None
    page_start: int | None
    page_end: int | None
    file_url: str | None
    content_hash: str
    title: str
    subject: str | None
    document_number: str | None
    document_type: str | None
    regulation_key: str | None
    issuer: str | None
    status: str
    status_basis: str | None
    effective_date: date | None
    enactment_date: date | None
    promulgation_date: date | None
    year: int | None
    url: str | None
    document_url: str | None
    domain: str
    source_key: str
    source_name: str
    source_type: str
    authority: float
    tags: dict[str, Any] = field(default_factory=dict)
    vector_rank: int | None = None
    vector_similarity: float | None = None
    keyword_rank: int | None = None
    keyword_score: float | None = None
    identifier_match: bool = False
    article_match: bool = False
    # Found through a regulation the query planner proposed (not one the user named): lifted
    # softly, but it neither passes the sufficiency gate on its own nor reports a missing regulation.
    planned_match: bool = False
    # The strictest full-text tier that matched ("all", "all_but_one", ...); None = no keyword hit.
    keyword_tier: str | None = None
    # Plan parts (PlanPart.id) whose searches found the chunk; empty = the whole question only.
    parts: set[str] = field(default_factory=set)
    # Per plan part: (list kind "vector" | "keyword", rank) in each of the part's searches that
    # found the chunk; ranking.fuse scores every part's lists like the whole question's.
    part_ranks: dict[str, list[tuple[str, int]]] = field(default_factory=dict)
    # Per plan part: the full-text tier of the part's keyword search that found the chunk.
    part_tiers: dict[str, str] = field(default_factory=dict)
    relevance: float = 0.0
    features: dict[str, float] = field(default_factory=dict)
    score: float = 0.0
    rerank_score: float | None = None

    @property
    def is_historical(self) -> bool:
        return st.is_historical(self.status)

    @property
    def location(self) -> str:
        parts: list[str] = []
        if self.chunk_type == "elucidation":
            parts.append("Penjelasan")
        if self.article:
            label = self.article
            if self.article_end and self.article_end != self.article:
                label += "–" + self.article_end.replace("Pasal ", "").replace("Diktum ", "")
            parts.append(label)
        if self.paragraph:
            parts.append(f"ayat {self.paragraph}")
        if self.clause:
            parts.append(self.clause)
        if not self.article:
            if self.chunk_type in {"preamble", "closing", "faq", "abstract", "attachment"}:
                parts.append(
                    {
                        "preamble": "Pembukaan",
                        "closing": "Penutup",
                        "faq": "FAQ",
                        "abstract": "Abstrak",
                        "attachment": "Lampiran",
                    }[self.chunk_type]
                )
            elif self.chapter:
                parts.append(self.chapter)
        return " ".join(parts)

    @property
    def parent_context(self) -> str | None:
        """Host article of an embedded (amended) article, e.g. 'Pasal I (mengubah PADG 21 Tahun 2025)'."""
        if not self.hierarchy or not self.article:
            return None
        parts = [part.strip() for part in self.hierarchy.split("›")]
        if len(parts) >= 2 and parts[-1] == self.article and parts[-2].startswith("Pasal"):
            return parts[-2]
        return None

    @property
    def page_label(self) -> str | None:
        if self.page_start is None:
            return None
        if self.page_end and self.page_end != self.page_start:
            return f"{self.page_start}–{self.page_end}"
        return str(self.page_start)


@dataclass
class Evidence:
    """A retrieved chunk selected for the answer, with its citation number."""

    number: int
    candidate: Candidate
    relations: list[dict[str, str]] = field(default_factory=list)
    # Links between older and current wording of an amended article (retrieval/amendments.py):
    # {"role": "superseded" | "amending" | "cited", "article", "regulation", "amended_by",
    #  "numbers": evidence numbers of the other side}
    amendments: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RetrievalResult:
    evidence: list[Evidence]
    candidates: list[Candidate]
    is_sufficient: bool
    context_tokens: int
    trace: dict[str, Any]
    near_misses: list[Candidate] = field(default_factory=list)
    # The analysis of the question in the domain searched (topics and synonyms are per domain).
    analysis: "QueryAnalysis | None" = None
    plan: "QueryPlan | None" = None
    # Per plan part (PlanPart.id): does the evidence support it?
    part_coverage: dict[str, bool] = field(default_factory=dict)
    # The parts (their questions) no evidence supports.
    gaps: list[str] = field(default_factory=list)
    # The domain searched, and why (DOMAIN_REASONS in retrieval/service.py).
    domain_used: str = ""
    domain_reason: str = ""
