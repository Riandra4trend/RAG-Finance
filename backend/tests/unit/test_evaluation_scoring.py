from types import SimpleNamespace

from backend.evaluation.metrics import aggregate
from backend.evaluation.run import score_retrieval
from backend.retrieval.types import RetrievalResult

CASE = {
    "id": "tax-1", "category": "tax", "domain": "tax", "question": "Apa isi PMK 168/2023?",
    "expected": {"regulation_keys": ["PMK:168:2023"], "answerable": True},
}


def retrieved(timings: dict[str, float]) -> RetrievalResult:
    return RetrievalResult(evidence=[], candidates=[], is_sufficient=False, context_tokens=0,
                           trace={"timings": timings})


def test_cases_scored_without_vector_search_are_flagged() -> None:
    analysis = SimpleNamespace(suggested_domain=None)
    keyword_only = score_retrieval(CASE, retrieved({"vector_unavailable": 1.0}), analysis, 5, 1.0)
    normal = score_retrieval(CASE, retrieved({"embed_query_ms": 4.0}), analysis, 5, 1.0)
    assert keyword_only.vector_unavailable and not normal.vector_unavailable
    assert aggregate([keyword_only, normal])["vector_unavailable"] == 1
