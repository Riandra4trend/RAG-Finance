"""Evaluation metrics for retrieval and answers.

Retrieval quality is measured on regulation identity (``regulation_key``), which is
stable across sources: a question is "hit" when a chunk of an expected regulation is
retrieved, regardless of whether it came from OJK, SIKePO or BI.
"""

from dataclasses import dataclass, field
from statistics import mean, median
from typing import Any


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

    @property
    def sufficiency_correct(self) -> bool:
        return self.is_sufficient == self.answerable


def _avg(values: list[float]) -> float | None:
    return round(mean(values), 4) if values else None


def aggregate(results: list[CaseResult]) -> dict[str, Any]:
    answerable = [r for r in results if r.answerable]
    unanswerable = [r for r in results if not r.answerable]
    with_keys = [r for r in answerable if r.hit_at_k is not None]
    latencies = sorted(r.latency_ms for r in results)
    summary: dict[str, Any] = {
        "cases": len(results),
        "errors": sum(1 for r in results if r.error),
        "vector_unavailable": sum(1 for r in results if r.vector_unavailable),
        "hit_at_k": _avg([1.0 if r.hit_at_k else 0.0 for r in with_keys]),
        "recall_at_k": _avg([r.recall_at_k for r in with_keys if r.recall_at_k is not None]),
        "mrr": _avg([r.reciprocal_rank or 0.0 for r in with_keys]),
        "article_hit": _avg([1.0 if r.article_hit else 0.0 for r in answerable if r.article_hit is not None]),
        "evidence_precision": _avg([r.evidence_precision for r in answerable if r.evidence_precision is not None]),
        "authority_share": _avg([r.authority_share for r in results if r.authority_share is not None]),
        "status_correct": _avg([1.0 if r.status_ok else 0.0 for r in results if r.status_ok is not None]),
        "answerable_sufficiency_rate": _avg([1.0 if r.is_sufficient else 0.0 for r in answerable]),
        "no_answer_accuracy": _avg([1.0 if not r.is_sufficient else 0.0 for r in unanswerable]),
        "domain_hint_accuracy": _avg([1.0 if r.suggested_domain_ok else 0.0 for r in results if r.suggested_domain_ok is not None]),
        "latency_p50_ms": round(median(latencies), 1) if latencies else None,
        "latency_p95_ms": round(latencies[int(len(latencies) * 0.95) - 1], 1) if latencies else None,
    }
    answers = [r.answer for r in results if r.answer]
    if answers:
        summary.update(
            {
                "citation_validity": _avg([a["citation_validity"] for a in answers if a.get("citation_validity") is not None]),
                "citation_correctness": _avg([a["citation_correctness"] for a in answers if a.get("citation_correctness") is not None]),
                "unverified_reference_rate": _avg([1.0 if a.get("unverified_references") else 0.0 for a in answers]),
                "grounded_refusal_rate": _avg([1.0 if a.get("refused") else 0.0 for a in answers if a.get("generated")]),
                "must_mention_coverage": _avg([a["must_mention_coverage"] for a in answers if a.get("must_mention_coverage") is not None]),
                "faithfulness": _avg([a["faithfulness"] for a in answers if a.get("faithfulness") is not None]),
                "relevance": _avg([a["relevance"] for a in answers if a.get("relevance") is not None]),
                "total_cost": round(sum(a.get("cost") or 0.0 for a in answers), 6),
                "total_input_tokens": sum(a.get("input_tokens") or 0 for a in answers),
                "total_output_tokens": sum(a.get("output_tokens") or 0 for a in answers),
            }
        )
    by_category: dict[str, dict[str, Any]] = {}
    for category in sorted({r.category for r in results}):
        subset = [r for r in results if r.category == category]
        by_category[category] = {
            "cases": len(subset),
            "sufficiency_correct": _avg([1.0 if r.sufficiency_correct else 0.0 for r in subset]),
            "hit_at_k": _avg([1.0 if r.hit_at_k else 0.0 for r in subset if r.hit_at_k is not None]),
        }
    summary["by_category"] = by_category
    return summary
