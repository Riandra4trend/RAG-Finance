"""Evaluation metrics for retrieval, routing and answers.

Retrieval quality is measured on regulation identity (``regulation_key``), which is
stable across sources: a question is "hit" when a chunk of an expected regulation is
retrieved, regardless of whether it came from OJK, SIKePO or BI. A multi-part question
lists one group of acceptable regulations per part (``expected.groups``): ``part_hit`` is
the share of its groups with at least one regulation retrieved.
"""

import math
from collections import Counter
from dataclasses import dataclass, field, fields
from statistics import mean, median
from typing import Any

# The answer modes that count as answering (grounded or partly grounded) or as declining.
ANSWERING_MODES = ("grounded", "hybrid")
DECLINING_MODES = ("no_answer", "general")


@dataclass
class CaseResult:
    id: str
    category: str
    domain: str
    question: str
    answerable: bool
    is_sufficient: bool
    hit_at_k: bool | None
    recall_at_k: float | None
    reciprocal_rank: float | None
    article_hit: bool | None
    evidence_precision: float | None
    authority_share: float | None
    status_ok: bool | None
    suggested_domain_ok: bool | None
    latency_ms: float
    top_keys: list[str] = field(default_factory=list)
    answer: dict[str, Any] | None = None
    error: str | None = None
    vector_unavailable: bool = False  # the query was not embedded: keyword search only
    split: str = "dev"
    expected_keys: list[str] = field(default_factory=list)
    # Routing: the domain that should answer (None = any), the domain searched and why
    # (RetrievalResult.domain_used / domain_reason), and the trace's routing record.
    expected_domain: str | None = None
    domain_used: str | None = None
    domain_reason: str | None = None
    routing_ok: bool | None = None
    routing: dict[str, Any] = field(default_factory=dict)
    # False when the question was routed away from the domain its ``answerable`` label is for.
    sufficiency_scored: bool = True
    # Per expected group (part): is one of its regulations in the top k?
    part_hits: list[bool] = field(default_factory=list)
    part_hit: float | None = None
    evidence_part_hit: float | None = None  # the same, over the selected evidence
    evidence_count: int = 0
    wrong_domain_evidence: int = 0  # evidence chunks outside the expected domain
    plan: dict[str, Any] | None = None
    part_coverage: dict[str, bool] = field(default_factory=dict)
    gaps: list[str] = field(default_factory=list)
    keyword_ms: float | None = None
    vector_ms: float | None = None
    planner_ms: float | None = None
    planner_calls: int = 0
    # None: the LLM planner was not asked; True: it was, and the heuristic plan was used instead.
    planner_fallback: bool | None = None

    @property
    def sufficiency_correct(self) -> bool | None:
        return self.is_sufficient == self.answerable if self.sufficiency_scored else None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CaseResult":
        """A case of a saved report (older reports lack the newer fields)."""
        names = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in names})


def group_hits(groups: list[list[str]], keys: list[str] | set[str]) -> list[bool]:
    """Per group: is any of its regulation keys among ``keys``?"""
    found = set(keys)
    return [any(key in found for key in group) for group in groups]


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile (p95 of 2 values is the larger one)."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return round(ordered[rank - 1], 1)


def expected_answer_modes(expected: dict[str, Any]) -> tuple[str, ...]:
    """``expected.answer_modes``, else answering modes for an answerable question."""
    if expected.get("answer_modes"):
        return tuple(expected["answer_modes"])
    return ANSWERING_MODES if expected.get("answerable", True) else DECLINING_MODES


def failures(result: CaseResult) -> list[str]:
    """Why a case needs a look (empty = it passed every check that applies to it)."""
    reasons: list[str] = []
    if result.error:
        reasons.append("error")
    if result.vector_unavailable:
        reasons.append("no vector search")
    if result.routing_ok is False:
        reasons.append(f"routed to {result.domain_used} ({result.domain_reason}), expected {result.expected_domain}")
    if result.hit_at_k is False:
        reasons.append("no expected regulation in top k")
    if result.part_hit is not None and result.part_hit < 1:
        reasons.append(f"parts {sum(result.part_hits)}/{len(result.part_hits)}")
    if result.article_hit is False:
        reasons.append("article missed")
    if result.status_ok is False:
        reasons.append("status")
    if result.sufficiency_correct is False:
        reasons.append("answered without basis" if result.is_sufficient else "no evidence (answerable)")
    if result.wrong_domain_evidence:
        reasons.append(f"{result.wrong_domain_evidence} wrong-domain evidence")
    answer = result.answer or {}
    if answer.get("error"):
        reasons.append(f"answer error: {answer['error']}")
    if answer.get("answer_mode_ok") is False:
        reasons.append(f"answer mode {answer.get('answer_mode')}")
    if answer.get("missing_mentions"):
        reasons.append("missing " + ", ".join(answer["missing_mentions"]))
    if answer.get("wrong_domain_citations"):
        reasons.append(f"{answer['wrong_domain_citations']} wrong-domain citations")
    return reasons


def _avg(values: list[float]) -> float | None:
    return round(mean(values), 4) if values else None


def _rate(flags: list[bool | None]) -> float | None:
    return _avg([1.0 if flag else 0.0 for flag in flags if flag is not None])


def aggregate(results: list[CaseResult]) -> dict[str, Any]:
    summary = _retrieval_summary(results)
    answers = [r.answer for r in results if r.answer]
    if answers:
        summary.update(_answer_summary(answers))
    by_category: dict[str, dict[str, Any]] = {}
    for category in sorted({r.category for r in results}):
        subset = [r for r in results if r.category == category]
        by_category[category] = {
            "cases": len(subset),
            "sufficiency_correct": _rate([r.sufficiency_correct for r in subset]),
            "hit_at_k": _rate([r.hit_at_k for r in subset]),
            "routing_accuracy": _rate([r.routing_ok for r in subset]),
        }
    summary["by_category"] = by_category
    splits = sorted({r.split for r in results})
    summary["by_split"] = (
        {split: _retrieval_summary([r for r in results if r.split == split]) for split in splits}
        if len(splits) > 1 else {}
    )
    return summary


def _retrieval_summary(results: list[CaseResult]) -> dict[str, Any]:
    scored = [r for r in results if r.sufficiency_scored]
    answerable = [r for r in scored if r.answerable]
    unanswerable = [r for r in scored if not r.answerable]
    with_keys = [r for r in results if r.answerable and r.hit_at_k is not None]
    latencies = [r.latency_ms for r in results]
    evidence_total = sum(r.evidence_count for r in results if r.expected_domain)
    attempted = [r for r in results if r.planner_fallback is not None]
    return {
        "cases": len(results),
        "errors": sum(1 for r in results if r.error),
        "vector_unavailable": sum(1 for r in results if r.vector_unavailable),
        "hit_at_k": _rate([r.hit_at_k for r in with_keys]),
        "recall_at_k": _avg([r.recall_at_k for r in with_keys if r.recall_at_k is not None]),
        "mrr": _avg([r.reciprocal_rank or 0.0 for r in with_keys]),
        "article_hit": _rate([r.article_hit for r in results if r.answerable]),
        "part_hit": _avg([r.part_hit for r in results if r.part_hit is not None]),
        "all_parts_hit": _rate([r.part_hit == 1.0 for r in results if r.part_hit is not None]),
        "evidence_part_hit": _avg([r.evidence_part_hit for r in results if r.evidence_part_hit is not None]),
        "evidence_precision": _avg([r.evidence_precision for r in results if r.evidence_precision is not None]),
        "authority_share": _avg([r.authority_share for r in results if r.authority_share is not None]),
        "status_correct": _rate([r.status_ok for r in results]),
        "sufficiency_correct": _rate([r.sufficiency_correct for r in results]),
        "answerable_sufficiency_rate": _rate([r.is_sufficient for r in answerable]),
        "no_answer_accuracy": _rate([not r.is_sufficient for r in unanswerable]),
        "domain_hint_accuracy": _rate([r.suggested_domain_ok for r in results]),
        "routing_accuracy": _rate([r.routing_ok for r in results]),
        "wrong_domain_evidence_rate": (
            round(sum(r.wrong_domain_evidence for r in results) / evidence_total, 4) if evidence_total else None
        ),
        "wrong_domain_evidence_cases": sum(1 for r in results if r.wrong_domain_evidence),
        "latency_p50_ms": round(median(latencies), 1) if latencies else None,
        "latency_p95_ms": percentile(latencies, 95),
        "keyword_ms_p50": percentile([r.keyword_ms for r in results if r.keyword_ms is not None], 50),
        "keyword_ms_p95": percentile([r.keyword_ms for r in results if r.keyword_ms is not None], 95),
        "vector_ms_p50": percentile([r.vector_ms for r in results if r.vector_ms is not None], 50),
        "vector_ms_p95": percentile([r.vector_ms for r in results if r.vector_ms is not None], 95),
        "planner_ms_p50": percentile([r.planner_ms for r in results if r.planner_ms is not None], 50),
        "planner_ms_p95": percentile([r.planner_ms for r in results if r.planner_ms is not None], 95),
        "planner_calls": sum(r.planner_calls for r in results),
        "planner_fallback_rate": _rate([r.planner_fallback for r in attempted]),
    }


def _answer_summary(answers: list[dict[str, Any]]) -> dict[str, Any]:
    generated = [a for a in answers if a.get("generated")]
    latencies = [a["latency_ms"] for a in generated if a.get("latency_ms") is not None]
    return {
        "answer_errors": sum(1 for a in answers if a.get("error")),
        "answer_mode_counts": dict(Counter(a.get("answer_mode") for a in generated)),
        "answer_mode_accuracy": _rate([a.get("answer_mode_ok") for a in generated]),
        "citation_validity": _avg([a["citation_validity"] for a in answers if a.get("citation_validity") is not None]),
        "citation_correctness": _avg(
            [a["citation_correctness"] for a in answers if a.get("citation_correctness") is not None]
        ),
        "wrong_domain_citations": sum(a.get("wrong_domain_citations") or 0 for a in answers),
        "unverified_reference_rate": _rate([bool(a.get("unverified_references")) for a in generated]),
        "grounded_refusal_rate": _rate([a.get("refused") for a in generated]),
        "must_mention_coverage": _avg(
            [a["must_mention_coverage"] for a in answers if a.get("must_mention_coverage") is not None]
        ),
        "faithfulness": _avg([a["faithfulness"] for a in answers if a.get("faithfulness") is not None]),
        "relevance": _avg([a["relevance"] for a in answers if a.get("relevance") is not None]),
        "answer_latency_p50_ms": round(median(latencies), 1) if latencies else None,
        "answer_latency_p95_ms": percentile(latencies, 95),
        "total_cost": round(sum(a.get("cost") or 0.0 for a in answers), 6),
        "total_input_tokens": sum(a.get("input_tokens") or 0 for a in answers),
        "total_output_tokens": sum(a.get("output_tokens") or 0 for a in answers),
    }
