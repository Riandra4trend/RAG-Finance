import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.evaluation.metrics import CaseResult, aggregate, failures, group_hits, percentile
from backend.evaluation.run import (
    ChatTranscript,
    PlannerProbe,
    PlannerRun,
    expected_domain,
    grounded_part,
    load_cases,
    plan_summary,
    planner_fallback,
    requested_domain,
    route_offline,
    routing_ok,
    routing_summary,
    score_answer,
    score_retrieval,
    sufficiency_scored,
    summary_table,
)
from backend.retrieval.planner import PlanPart, QueryPlan
from backend.retrieval.types import Candidate, Evidence, RetrievalResult

EVALUATION = Path(__file__).resolve().parents[2] / "evaluation"
CASE = {
    "id": "tax-1", "category": "tax", "domain": "tax", "question": "Apa isi PMK 168/2023?",
    "expected": {"regulation_keys": ["PMK:168:2023"], "answerable": True},
}
Q2 = {
    "id": "tax-coll-02", "category": "ppn", "domain": "auto", "expected_domain": "tax", "split": "dev",
    "question": "Jual ke kawasan berikat? Cangkang sawit berbeda?",
    "expected": {
        "regulation_keys": ["PMK:131:2018", "PMK:64:2022", "PMK:131:2024"],
        "groups": [["PMK:131:2018", "PMK:65:2021"], ["PMK:64:2022"], ["PMK:131:2024"]],
        "answerable": True,
        "must_mention": ["kawasan berikat", "tidak dipungut", "besaran tertentu"],
    },
}


def retrieved(timings: dict[str, float]) -> RetrievalResult:
    return RetrievalResult(evidence=[], candidates=[], is_sufficient=False, context_tokens=0,
                           trace={"timings": timings})


def candidate(key: str, *, domain: str = "tax") -> Candidate:
    return Candidate(
        chunk_id=uuid.uuid4(), document_id=uuid.uuid4(), chunk_index=0, chunk_type="body", heading="",
        text="teks", token_count=10, article=None, article_end=None, paragraph=None, clause=None,
        hierarchy=None, chapter=None, page_start=None, page_end=None, file_url=None, content_hash="h",
        title=key, subject=None, document_number=key, document_type=key.split(":")[0], regulation_key=key,
        issuer=None, status="active", status_basis=None, effective_date=None, enactment_date=None,
        promulgation_date=None, year=None, url=None, document_url=None, domain=domain, source_key="djp",
        source_name="DJP", source_type="official", authority=1.0,
    )


def routed_result(keys: list[str], evidence_keys: list[str], *, domain: str = "tax", reason: str = "hints",
                  plan: QueryPlan | None = None, sufficient: bool = True) -> RetrievalResult:
    evidence = [Evidence(number, candidate(key, domain=domain)) for number, key in enumerate(evidence_keys, 1)]
    return RetrievalResult(
        evidence=evidence, candidates=[candidate(key, domain=domain) for key in keys], is_sufficient=sufficient,
        context_tokens=0, trace={"timings": {"keyword_ms": 40.0, "vector_ms": 12.5}, "domain": {"scores": {"tax": 2}}},
        plan=plan, part_coverage={"p1": True, "p2": False}, gaps=["Cangkang sawit berbeda?"],
        domain_used=domain, domain_reason=reason,
    )


def two_part_plan(*, source: str = "heuristic", fallback_reason: str | None = None) -> QueryPlan:
    parts = [PlanPart(id="p1", question="Jual ke kawasan berikat?"), PlanPart(id="p2", question="Cangkang sawit?")]
    return QueryPlan(
        domain="tax", standalone_question=Q2["question"], parts=parts,
        source=source, fallback_reason=fallback_reason,  # type: ignore[arg-type]
    )


def test_cases_scored_without_vector_search_are_flagged() -> None:
    analysis = SimpleNamespace(suggested_domain=None)
    keyword_only = score_retrieval(CASE, retrieved({"vector_unavailable": 1.0}), analysis, 5, 1.0)
    normal = score_retrieval(CASE, retrieved({"embed_query_ms": 4.0}), analysis, 5, 1.0)
    assert keyword_only.vector_unavailable and not normal.vector_unavailable
    assert aggregate([keyword_only, normal])["vector_unavailable"] == 1


def test_domain_choice_and_expected_domain() -> None:
    asked_in_finance = {**CASE, "domain": "finance", "expected_domain": "tax"}
    off_topic = {**CASE, "domain": "auto", "expected_domain": None}
    assert expected_domain(CASE) == "tax" and expected_domain(asked_in_finance) == "tax"
    assert expected_domain(off_topic) is None and expected_domain({**CASE, "domain": "auto"}) is None
    assert requested_domain(CASE, "case") == "tax" and requested_domain(off_topic, "case") is None
    assert requested_domain(CASE, "auto") is None and requested_domain(CASE, "finance") == "finance"


def test_routing_is_scored_only_when_something_was_routed() -> None:
    asked_in_finance = {**CASE, "domain": "finance", "expected_domain": "tax"}
    assert routing_ok(CASE, "tax", "hints") is True
    assert routing_ok(CASE, "finance", "compared") is False
    assert routing_ok(CASE, "tax", "requested") is None  # asked in its own domain and kept there
    assert routing_ok(asked_in_finance, "finance", "requested") is False  # should have been rerouted
    assert routing_ok(asked_in_finance, "tax", "rerouted") is True
    assert routing_ok(CASE, "tax", None) is None  # the legacy path does not route
    assert routing_ok({**CASE, "expected_domain": None}, "finance", "compared") is None


def test_answerable_label_is_not_scored_after_a_correct_reroute() -> None:
    # dataset.jsonl noans-domain-01: unanswerable in finance, answerable once routed to tax.
    asked_in_finance = {**CASE, "domain": "finance", "expected_domain": "tax"}
    assert not sufficiency_scored(asked_in_finance, "tax")
    assert sufficiency_scored(asked_in_finance, "finance")
    assert sufficiency_scored(CASE, "tax") and sufficiency_scored(CASE, "finance")
    assert sufficiency_scored({**CASE, "domain": "auto", "expected_domain": "tax"}, "tax")

    result = routed_result([], [], reason="rerouted", sufficient=True)
    outcome = score_retrieval({**asked_in_finance, "expected": {"regulation_keys": [], "answerable": False}},
                              result, None, 10, 1.0)
    assert outcome.sufficiency_correct is None and failures(outcome) == []
    assert aggregate([outcome])["no_answer_accuracy"] is None


def test_part_hits_routing_and_wrong_domain_evidence() -> None:
    top = ["PP:85:2015", "PMK:65:2021", "PMK:81:2024", "PMK:131:2024"]
    outcome = score_retrieval(Q2, routed_result(top, ["PMK:65:2021", "PMK:81:2024"], plan=two_part_plan()), None,
                              10, 900.0)
    assert outcome.part_hits == [True, False, True] and outcome.part_hit == pytest.approx(2 / 3)
    assert outcome.evidence_part_hit == pytest.approx(1 / 3)
    assert outcome.routing_ok is True and outcome.domain_used == "tax" and outcome.domain_reason == "hints"
    assert outcome.wrong_domain_evidence == 0 and outcome.evidence_count == 2
    assert outcome.keyword_ms == 40.0 and outcome.vector_ms == 12.5
    assert outcome.part_coverage == {"p1": True, "p2": False} and outcome.gaps == ["Cangkang sawit berbeda?"]
    assert [part["id"] for part in outcome.plan["parts"]] == ["p1", "p2"]
    assert "parts 2/3" in failures(outcome)

    finance = score_retrieval(Q2, routed_result(["POJK:27:2015"], ["POJK:27:2015"], domain="finance",
                                                reason="compared"), None, 10, 1.0)
    assert finance.routing_ok is False and finance.wrong_domain_evidence == 1 and finance.part_hit == 0.0
    summary = aggregate([outcome, finance])
    assert summary["routing_accuracy"] == 0.5
    assert summary["wrong_domain_evidence_rate"] == pytest.approx(1 / 3, abs=1e-4)
    assert summary["wrong_domain_evidence_cases"] == 1
    assert summary["part_hit"] == pytest.approx(1 / 3, abs=1e-4) and summary["all_parts_hit"] == 0.0
    assert summary["keyword_ms_p95"] == 40.0


def test_planner_fallback_is_counted_only_when_the_llm_planner_was_asked() -> None:
    heuristic = two_part_plan(fallback_reason="timeout")
    assert planner_fallback(heuristic, PlannerRun("llm", calls=1, ms=3500.0)) is True
    assert planner_fallback(two_part_plan(source="llm"), PlannerRun("llm", calls=1)) is False
    assert planner_fallback(two_part_plan(source="llm"), PlannerRun("llm")) is False  # a cached LLM plan
    assert planner_fallback(two_part_plan(), PlannerRun("auto")) is None  # auto skipped the call
    assert planner_fallback(two_part_plan(), PlannerRun("heuristic")) is None
    assert planner_fallback(None, None) is None

    outcome = score_retrieval(Q2, routed_result([], [], plan=heuristic), None, 10, 1.0,
                              planner=PlannerRun("llm", calls=1, ms=3500.4))
    assert outcome.planner_fallback is True and outcome.planner_ms == 3500.4 and outcome.planner_calls == 1
    summary = aggregate([outcome])
    assert summary["planner_fallback_rate"] == 1.0 and summary["planner_ms_p50"] == 3500.4
    # the retrieval service's own planning time (heuristic and LLM) wins over the probe's call time
    timed = routed_result([], [], plan=two_part_plan())
    timed.trace["timings"]["plan_ms"] = 1.2
    assert score_retrieval(Q2, timed, None, 10, 1.0, planner=PlannerRun("heuristic")).planner_ms == 1.2


async def test_the_planner_probe_counts_and_times_the_chats_own_planner_call() -> None:
    seen: list[list] = []

    async def complete(messages: list) -> str:
        seen.append(messages)
        return "{}"

    probe = PlannerProbe(complete, "llm")
    assert await probe(["m"]) == "{}" and seen == [["m"]]  # type: ignore[list-item]
    assert probe.run.calls == 1 and probe.run.ms >= 0 and probe.reset().calls == 0
    rag = SimpleNamespace(complete_plan=complete)
    assert PlannerProbe.for_chat(rag, "auto").complete is complete  # type: ignore[arg-type]


def test_plan_summary_drops_the_concepts() -> None:
    assert plan_summary(None) is None
    data = plan_summary(two_part_plan())
    assert data is not None and "concepts" not in data["parts"][0] and data["source"] == "heuristic"
    json.dumps(data)


def test_percentile_is_nearest_rank() -> None:
    assert percentile([], 95) is None
    assert percentile([5.0, 1.0], 95) == 5.0
    assert percentile([float(value) for value in range(1, 21)], 95) == 19.0
    assert percentile([3.0, 1.0, 2.0], 50) == 2.0


def test_aggregate_reports_each_split_when_there_are_several() -> None:
    dev = score_retrieval(Q2, routed_result(["PMK:64:2022"], []), None, 10, 1.0)
    holdout = score_retrieval({**Q2, "id": "x", "split": "holdout"}, routed_result(["PP:1:2000"], []), None, 10, 1.0)
    summary = aggregate([dev, holdout])
    assert set(summary["by_split"]) == {"dev", "holdout"}
    assert summary["by_split"]["dev"]["hit_at_k"] == 1.0 and summary["by_split"]["holdout"]["hit_at_k"] == 0.0
    assert aggregate([dev])["by_split"] == {}
    table = "\n".join(summary_table(summary, {**summary, "hit_at_k": 0.25}))
    assert "holdout" in table and "+0.250" in table


def test_saved_reports_load_without_the_newer_fields() -> None:
    old = {key: value for key, value in vars(score_retrieval(CASE, retrieved({}), None, 5, 1.0)).items()
           if key in {"id", "category", "domain", "question", "answerable", "is_sufficient", "hit_at_k",
                      "recall_at_k", "reciprocal_rank", "article_hit", "evidence_precision", "authority_share",
                      "status_ok", "suggested_domain_ok", "latency_ms", "top_keys"}}
    loaded = CaseResult.from_dict({**old, "some_future_field": 1})
    assert loaded.id == "tax-1" and loaded.split == "dev" and loaded.routing_ok is None


def test_group_hits() -> None:
    assert group_hits([["A", "B"], ["C"]], ["B", "Z"]) == [True, False]
    assert group_hits([], ["A"]) == []


def chat(answer: str, *, mode: str = "grounded", domain: str = "tax", cited: tuple[int, ...] = (1,)) -> ChatTranscript:
    transcript = ChatTranscript()
    sources = [{"number": 1, "regulation_key": "PMK:131:2018", "text": "tidak dipungut"},
               {"number": 2, "regulation_key": "PMK:81:2024", "text": "coretax"}]
    for event, data in [
        ("conversation", {"conversation_id": str(uuid.uuid4())}),
        ("domain", {"requested": None, "used": domain, "reason": "hints"}),
        ("sources", {"sources": sources}),
        ("token", {"text": answer}),
        ("done", {"answer": answer.replace("[7]", ""), "answer_mode": mode, "domain": domain,
                  "citations": [{**source, "cited": source["number"] in cited} for source in sources],
                  "usage": {"prompt_tokens": 900, "completion_tokens": 300}, "cost": 0.001, "latency_ms": 4200.0}),
    ]:
        transcript.add(event, data)
    return transcript


def test_answer_scoring_covers_mode_mentions_and_citations() -> None:
    answer = "Penyerahan ke Kawasan Berikat: PPN tidak dipungut [1][7]. Cangkang sawit: besaran tertentu."
    data = score_answer(Q2, chat(answer, mode="hybrid"))
    assert data["answer_mode"] == "hybrid" and data["answer_mode_ok"] is True
    assert data["must_mention_coverage"] == 1.0 and data["missing_mentions"] == []
    assert data["citation_validity"] == 0.5  # [7] is not in the evidence
    assert data["citation_correctness"] == 1.0 and data["citations"] == 1 and data["wrong_domain_citations"] == 0
    assert data["input_tokens"] == 900 and data["cost"] == 0.001

    wrong = score_answer(Q2, chat("Menurut POJK 27/2015 [1] ...", domain="finance"))
    assert wrong["wrong_domain_citations"] == 1 and wrong["missing_mentions"] == Q2["expected"]["must_mention"]

    declined = score_answer({**Q2, "expected": {"answerable": False}}, chat("Tidak ada dasar.", mode="no_answer",
                                                                            cited=()))
    assert declined["answer_mode_ok"] is True and declined["citation_validity"] is None


def test_answer_mode_switch_discards_the_streamed_text() -> None:
    transcript = chat("Draft [1] [2] [3]")
    transcript.add("answer_mode", {"mode": "general", "reason": "evidence_not_relevant"})
    assert transcript.raw == [] and transcript.modes[0]["reason"] == "evidence_not_relevant"
    transcript.add("token", {"text": "Jawaban umum."})
    assert "".join(transcript.raw) == "Jawaban umum."

    failed = ChatTranscript()
    failed.add("error", {"message": "LLM tidak tersedia"})
    assert score_answer(Q2, failed) == {"generated": False, "error": "LLM tidak tersedia"}
    outcome = score_retrieval(Q2, routed_result(["PMK:131:2018", "PMK:64:2022", "PMK:131:2024"], []), None, 10, 1.0)
    outcome.answer = score_answer(Q2, failed)
    assert "answer error: LLM tidak tersedia" in failures(outcome)


def test_grounded_part_drops_the_general_knowledge_section() -> None:
    answer = "PPN tidak dipungut [1].\n\n### Pengetahuan umum (belum diverifikasi)\nTarif 12%."
    assert grounded_part(answer) == "PPN tidak dipungut [1]."
    assert grounded_part("Tanpa bagian umum.") == "Tanpa bagian umum."


def test_load_cases_filters_by_split_and_ids(tmp_path: Path) -> None:
    path = tmp_path / "cases.jsonl"
    path.write_text("\n".join(json.dumps(case) for case in [CASE, Q2, {**Q2, "id": "h", "split": "holdout"}]),
                    encoding="utf-8")
    assert [case["id"] for case in load_cases(path, None, split="dev")] == ["tax-1", "tax-coll-02"]
    assert [case["id"] for case in load_cases(path, None, split="holdout")] == ["h"]
    assert [case["id"] for case in load_cases(path, "ppn", ids=["h", "tax-1"])] == ["h"]


def test_offline_routing_counts_ties_separately() -> None:
    cases = [
        {"id": "t", "domain": "auto", "expected_domain": "tax", "question": "Berapa tarif PPN dan PPh?"},
        {"id": "f", "domain": "auto", "expected_domain": "finance", "question": "Apa isi POJK tentang perbankan?"},
        {"id": "o", "domain": "auto", "expected_domain": None, "question": "Bagaimana resep nasi goreng?"},
    ]
    rows = route_offline(cases, margin=1)
    assert [row["decided"] for row in rows] == ["tax", "finance", None]
    summary = routing_summary(rows)
    assert summary["decided_correct"] == 2 and summary["decided_wrong"] == 0 and summary["ties"] == 0
    assert summary["accuracy_lower"] == 1.0 and summary["no_expectation_decided"] == 0


def _jsonl(name: str) -> list[dict]:
    return [json.loads(line) for line in (EVALUATION / name).read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.parametrize("name", ["dataset.jsonl", "dataset_tax.jsonl", "dataset_routing.jsonl"])
def test_datasets_are_well_formed(name: str) -> None:
    cases = _jsonl(name)
    assert len({case["id"] for case in cases}) == len(cases)
    for case in cases:
        assert {"id", "category", "domain", "question", "expected"} <= set(case), case["id"]
        assert case["domain"] in {"auto", "tax", "finance"} and case.get("split", "dev") in {"dev", "holdout"}
        assert expected_domain(case) in {None, "tax", "finance"}
        groups = case["expected"].get("groups") or []
        assert all(isinstance(group, list) and group and all(":" in key for key in group) for group in groups)


def test_tax_dataset_holdout_and_groups_follow_the_plan() -> None:
    cases = {case["id"]: case for case in _jsonl("dataset_tax.jsonl")}
    holdout = {case_id for case_id, case in cases.items() if case.get("split") == "holdout"}
    assert holdout == {f"tax-coll-{n:02d}" for n in (7, 11, 14, 19, 22, 25, 27, 28, 30, 34)}
    assert cases["tax-coll-01"]["expected"]["groups"] == [
        ["UU:36:2008", "PMK:141:2015"], ["PMK:168:2023"], ["UU:42:2009", "PMK:131:2024"]
    ]
    assert cases["tax-coll-02"]["expected"]["groups"][1:] == [["PMK:64:2022"], ["PMK:131:2024"]]
    routing = _jsonl("dataset_routing.jsonl")
    assert {case["id"] for case in routing} >= set(cases) | {case["id"] for case in _jsonl("dataset.jsonl")}
    assert {case["expected_domain"] for case in routing if case["category"] == "routing_offtopic"} == {None}
