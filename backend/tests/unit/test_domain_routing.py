"""Domain routing in RetrievalService.retrieve_question (no database: retrieve() or the search
primitives are faked)."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from backend.retrieval import lexicon, search
from backend.retrieval import service as retrieval_service
from backend.retrieval.planner import QueryPlan
from backend.retrieval.query_understanding import QueryAnalysis
from backend.retrieval.service import RetrievalService, rank_domains
from backend.retrieval.types import RetrievalFilters, RetrievalResult
from backend.tests.conftest import make_settings
from backend.tests.helpers import make_candidate, make_evidence

VENDOR_QUESTION = "Kalau perusahaan saya bayar jasa ke vendor Rp100 juta, apakah ada pajaknya?"
NEUTRAL_QUESTION = "Apa kewajiban pelaporan berkala yang berlaku saat ini?"  # no domain word
MIXED_QUESTION = "Berapa PPh atas bunga deposito di sistem pembayaran?"  # one word of each domain


# -- rank_domains ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scores", "margin", "expected"),
    [
        ({"tax": 1, "finance": 0}, 1, ("tax", ["tax"])),
        ({"tax": 0, "finance": 2}, 1, ("finance", ["finance"])),
        ({"tax": 0, "finance": 0}, 1, (None, ["finance", "tax"])),  # no domain word: finance first
        ({"tax": 1, "finance": 1}, 1, (None, ["tax", "finance"])),  # words of both: tax first
        ({"tax": 1, "finance": 0}, 2, (None, ["tax", "finance"])),  # leads, but by less than the margin
        ({"tax": 3, "finance": 0}, 2, ("tax", ["tax"])),
        ({"finance": 1}, 1, ("finance", ["finance"])),  # a domain without hints scores 0
    ],
)
def test_rank_domains(scores: dict[str, int], margin: int, expected: tuple) -> None:
    assert rank_domains(scores, margin=margin) == expected


# -- retrieve_question with a faked retrieve() ------------------------------------------------------


@dataclass
class Outcome:
    sufficient: bool
    relevance: float = 0.5
    fail: bool = False
    named_in: str | None = None  # the domain where a regulation the question names is indexed


@dataclass
class FakeRetrieve:
    """retrieve() per domain; with ``together`` set, each call waits until that many run at once."""

    outcomes: dict[str, Outcome]
    together: int = 0
    calls: list[tuple[QueryAnalysis, RetrievalFilters]] = field(default_factory=list)
    _running: int = 0
    _all_started: asyncio.Event = field(default_factory=asyncio.Event)

    async def __call__(self, analysis: QueryAnalysis, *, filters: RetrievalFilters,
                       use_reranker: bool = True, plan: QueryPlan | None = None) -> RetrievalResult:
        self.calls.append((analysis, filters))
        if self.together:
            self._running += 1
            if self._running >= self.together:
                self._all_started.set()
            await asyncio.wait_for(self._all_started.wait(), timeout=2)  # sequential calls would time out
        outcome = self.outcomes[filters.domain]
        if outcome.fail:
            raise RuntimeError(f"{filters.domain} search failed")
        candidates = [make_candidate(domain=filters.domain, relevance=outcome.relevance, score=outcome.relevance)]
        named = [{"regulation_key": "PMK:77:2026", "domain": outcome.named_in}] if outcome.named_in else []
        return RetrievalResult(
            evidence=make_evidence(*candidates) if outcome.sufficient else [], candidates=candidates,
            is_sufficient=outcome.sufficient, context_tokens=0,
            trace={"analysis": analysis.to_dict(), "other_domain_matches": named},
            near_misses=[] if outcome.sufficient else candidates, analysis=analysis, domain_used=filters.domain,
            plan=plan, part_coverage={part.id: outcome.sufficient for part in plan.parts} if plan else {},
            gaps=[part.question for part in plan.parts if not outcome.sufficient] if plan else [],
        )

    @property
    def domains(self) -> list[str]:
        return [filters.domain for _, filters in self.calls]


def service(fake: FakeRetrieve, **overrides: Any) -> RetrievalService:
    embedder = SimpleNamespace(model_key="fake:model:8", dimension=8)
    instance = RetrievalService(settings=make_settings(**overrides), database=None, embedder=embedder)  # type: ignore[arg-type]
    instance.retrieve = fake  # type: ignore[method-assign]
    return instance


async def test_auto_domain_follows_the_question_words() -> None:
    fake = FakeRetrieve({"tax": Outcome(True), "finance": Outcome(True)})
    result = await service(fake).retrieve_question(
        VENDOR_QUESTION, requested_domain=None, filters=RetrievalFilters(sources=["djp_peraturan"])
    )
    assert fake.domains == ["tax"]
    analysis, filters = fake.calls[0]
    assert analysis.domain == "tax" and filters.sources == ["djp_peraturan"]
    assert result.domain_used == "tax" and result.domain_reason == "hints"
    assert result.analysis is analysis
    assert result.trace["domain"] == {
        "requested": None, "used": "tax", "reason": "hints", "scores": {"tax": 1, "finance": 0}, "also_searched": [],
    }
    # the heuristic plan: PPh 23, and the other taxes a service fee may carry (PPh 21, PPN)
    assert result.plan is not None and result.plan.part_ids == ["p1", "p2", "p3"] and result.plan.domain == "tax"
    assert result.part_coverage == {"p1": True, "p2": True, "p3": True} and result.gaps == []
    assert result.trace["plan"]["parts"][0]["question"] == VENDOR_QUESTION


async def test_tie_searches_both_domains_concurrently_and_keeps_the_sufficient_one() -> None:
    fake = FakeRetrieve({"finance": Outcome(False, relevance=0.9), "tax": Outcome(True, relevance=0.2)}, together=2)
    result = await service(fake).retrieve_question(NEUTRAL_QUESTION, requested_domain=None)
    assert sorted(fake.domains) == ["finance", "tax"]
    assert {analysis.domain for analysis, _ in fake.calls} == {"finance", "tax"}  # analysed per domain
    assert result.domain_used == "tax" and result.domain_reason == "compared"
    assert result.trace["domain"]["also_searched"] == [{"domain": "finance", "is_sufficient": False, "evidence": 0}]
    assert result.gaps == [] and result.part_coverage == {"p1": True}


async def test_tie_without_a_winner_keeps_the_preferred_domain() -> None:
    fake = FakeRetrieve({"finance": Outcome(False), "tax": Outcome(False)})
    result = await service(fake).retrieve_question(NEUTRAL_QUESTION, requested_domain=None)
    assert result.domain_used == "finance" and result.domain_reason == "compared"
    assert result.part_coverage == {"p1": False} and result.gaps == [NEUTRAL_QUESTION]
    fake = FakeRetrieve({"finance": Outcome(False, relevance=0.3), "tax": Outcome(False, relevance=0.6)})
    result = await service(fake).retrieve_question(NEUTRAL_QUESTION, requested_domain=None)
    assert result.domain_used == "tax"  # the closer near misses


async def test_tie_without_dual_retrieval_uses_the_tie_break_domain() -> None:
    fake = FakeRetrieve({"finance": Outcome(True), "tax": Outcome(True)})
    result = await service(fake, domain_dual_retrieval=False).retrieve_question(NEUTRAL_QUESTION, requested_domain=None)
    assert fake.domains == ["finance"] and result.domain_reason == "default"
    fake = FakeRetrieve({"finance": Outcome(True), "tax": Outcome(True)})
    result = await service(fake, domain_dual_retrieval=False).retrieve_question(MIXED_QUESTION, requested_domain=None)
    assert fake.domains == ["tax"] and result.domain_reason == "default"


async def test_a_failing_domain_leaves_the_other_one() -> None:
    fake = FakeRetrieve({"finance": Outcome(True), "tax": Outcome(True, fail=True)})
    result = await service(fake).retrieve_question(NEUTRAL_QUESTION, requested_domain=None)
    assert result.domain_used == "finance" and result.domain_reason == "compared"
    fake = FakeRetrieve({"finance": Outcome(True, fail=True), "tax": Outcome(True, fail=True)})
    with pytest.raises(RuntimeError, match="search failed"):
        await service(fake).retrieve_question(NEUTRAL_QUESTION, requested_domain=None)


async def test_requested_domain_is_honoured_when_it_has_evidence() -> None:
    fake = FakeRetrieve({"finance": Outcome(True), "tax": Outcome(True)})
    result = await service(fake).retrieve_question(VENDOR_QUESTION, requested_domain="finance")
    assert fake.domains == ["finance"]
    assert result.domain_used == "finance" and result.domain_reason == "requested"


async def test_requested_domain_without_evidence_is_rerouted_where_the_words_point() -> None:
    fake = FakeRetrieve({"finance": Outcome(False), "tax": Outcome(True)})
    result = await service(fake).retrieve_question(VENDOR_QUESTION, requested_domain="finance")
    assert fake.domains == ["finance", "tax"]
    assert result.domain_used == "tax" and result.domain_reason == "rerouted"
    assert result.trace["domain"]["requested"] == "finance"
    assert result.trace["domain"]["also_searched"] == [{"domain": "finance", "is_sufficient": False, "evidence": 0}]

    # nothing there either: the requested domain's result stands
    fake = FakeRetrieve({"finance": Outcome(False), "tax": Outcome(False)})
    result = await service(fake).retrieve_question(VENDOR_QUESTION, requested_domain="finance")
    assert fake.domains == ["finance", "tax"]
    assert result.domain_used == "finance" and result.domain_reason == "requested"
    assert result.trace["domain"]["also_searched"] == [{"domain": "tax", "is_sufficient": False, "evidence": 0}]

    # no clear pointer elsewhere: no second search
    fake = FakeRetrieve({"finance": Outcome(False), "tax": Outcome(True)})
    result = await service(fake).retrieve_question(NEUTRAL_QUESTION, requested_domain="finance")
    assert fake.domains == ["finance"] and result.domain_reason == "requested"


async def test_a_named_regulation_indexed_in_another_domain_points_there() -> None:
    question = "Apa isi Pasal 1 PMK 77 Tahun 2026?"  # no domain word
    fake = FakeRetrieve({"finance": Outcome(False, named_in="tax"), "tax": Outcome(True)})
    result = await service(fake).retrieve_question(question, requested_domain="finance")
    assert fake.domains == ["finance", "tax"] and result.domain_used == "tax" and result.domain_reason == "rerouted"
    # words that decide for one domain, a named regulation found only in the other
    fake = FakeRetrieve({"finance": Outcome(False, named_in="tax"), "tax": Outcome(True)})
    result = await service(fake).retrieve_question("Apa isi PMK 77 Tahun 2026 soal kredit?", requested_domain=None)
    assert fake.domains == ["finance", "tax"] and result.domain_reason == "rerouted"
    # a tie was already searched in both domains: no third search
    fake = FakeRetrieve({"finance": Outcome(False, named_in="tax"), "tax": Outcome(False, named_in="finance")})
    result = await service(fake).retrieve_question(question, requested_domain=None)
    assert sorted(fake.domains) == ["finance", "tax"] and result.domain_reason == "compared"


async def test_rewritten_followup_planner_off_and_unknown_domain() -> None:
    fake = FakeRetrieve({"finance": Outcome(True), "tax": Outcome(True)})
    result = await service(fake).retrieve_question(
        "bagaimana dengan sanksinya?", requested_domain=None, history=[object()],  # type: ignore[list-item]
        rewritten_question="sanksi keterlambatan pelaporan SPT masa PPN", planner_mode="off",
    )
    analysis = result.analysis
    assert result.domain_used == "tax" and result.domain_reason == "hints"  # the rewrite's words decide
    assert analysis is not None and analysis.rewritten and analysis.original == "bagaimana dengan sanksinya?"
    assert analysis.retrieval_query.startswith("sanksi keterlambatan pelaporan SPT masa PPN")
    assert result.plan is None and result.part_coverage == {} and result.gaps == []
    with pytest.raises(ValueError, match="Unknown knowledge domain"):
        await service(fake).retrieve_question("x", requested_domain="crypto")


# -- through the real retrieve() -----------------------------------------------------------------


class NoDatabase:
    @asynccontextmanager
    async def session(self):  # noqa: ANN202
        yield None


async def test_retrieve_question_end_to_end_keeps_the_keyword_tier(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.embeddings.local import HashingEmbedder

    chunk_text = "Atas penghasilan dari jasa yang dibayarkan kepada vendor dipotong pajak oleh perusahaan pembayar."
    searched: list[str] = []

    async def vector_search_many(session, *, spec, vectors, filters, limit, settings=None):  # noqa: ANN001, ANN202
        searched.append(filters.domain)
        return [[] for _ in vectors]

    async def keyword_search(session, *, fts_config, concepts, filters, limit, settings=None,  # noqa: ANN001, ANN202
                             tier_log=None, budget=None, allow_any=True):
        hit = make_candidate(domain=filters.domain, heading="", text=chunk_text, regulation_key="PMK:141:2015",
                             keyword_tier="all_but_one")
        return [(hit, 1.2)]

    async def documents_by_regulation_key(*args: object, **kwargs: object) -> list:
        return []  # the planned regulations are not indexed here

    async def relations_for_documents(*args: object, **kwargs: object) -> dict:
        return {}

    async def amendment_lineage_chunks(*args: object, **kwargs: object) -> list:
        return []

    monkeypatch.setattr(lexicon, "lexeme_stats", lambda: None)
    monkeypatch.setattr(search, "vector_search_many", vector_search_many)
    monkeypatch.setattr(search, "keyword_search", keyword_search)
    monkeypatch.setattr(search, "documents_by_regulation_key", documents_by_regulation_key)
    monkeypatch.setattr(search, "relations_for_documents", relations_for_documents)
    monkeypatch.setattr(search, "amendment_lineage_chunks", amendment_lineage_chunks)
    retrieval = RetrievalService(settings=make_settings(), database=NoDatabase(),  # type: ignore[arg-type]
                                 embedder=HashingEmbedder(dimension=8))
    result = await retrieval.retrieve_question(VENDOR_QUESTION, requested_domain=None)
    assert searched == ["tax"] and result.domain_used == "tax" and result.domain_reason == "hints"
    assert result.candidates[0].keyword_tier == "all_but_one"
    assert result.trace["keyword_candidates"][0]["keyword_tier"] == "all_but_one"
    assert result.trace["filters"]["domain"] == "tax" and result.trace["domain"]["used"] == "tax"
    with pytest.raises(ValueError, match="domain is required"):
        await retrieval.retrieve(result.analysis, filters=RetrievalFilters())  # type: ignore[arg-type]


def test_reasons_are_one_vocabulary() -> None:
    assert set(retrieval_service.DOMAIN_REASONS) == {
        "requested", "rerouted", "hints", "compared", "default", "conversation",
    }


# -- contracts ---------------------------------------------------------------------------------


def test_api_requests_default_to_the_automatic_domain() -> None:
    from backend.schemas.api import ChatRequest, ChatResponse, DebugRetrieveRequest

    assert ChatRequest(message="x").domain is None and ChatRequest(message="x", domain="tax").domain == "tax"
    debug = DebugRetrieveRequest(query="x")
    assert debug.domain is None and debug.use_planner is False
    assert ChatResponse.model_fields["domain"].default is None


def test_new_fields_keep_existing_constructors_working() -> None:
    candidate = make_candidate()
    assert candidate.parts == set() and candidate.planned_match is False and candidate.keyword_tier is None
    assert make_candidate().parts is not candidate.parts  # no shared default
    result = RetrievalResult(evidence=[], candidates=[], is_sufficient=False, context_tokens=0, trace={})
    assert result.analysis is None and result.plan is None and result.part_coverage == {} and result.gaps == []
    assert result.domain_used == "" and result.domain_reason == ""
    assert RetrievalFilters().domain == "" and RetrievalFilters(domain="tax").domain == "tax"
