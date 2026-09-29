"""Evaluate the RAG system on a labelled dataset.

    python -m backend.evaluation.run                         # retrieval only (free, no LLM)
    python -m backend.evaluation.run --mode full             # + answer generation & citation checks
    python -m backend.evaluation.run --mode full --judge-model deepseek/deepseek-v4-flash
    python -m backend.evaluation.run --category historical --k 10 --output report.json

Metrics: retrieval hit@k / recall@k / MRR / article hit, evidence precision, source
authority share, status correctness (current vs historical), sufficiency (answerable
questions get evidence, unanswerable ones get an explicit no-answer), domain hints,
latency; with ``--mode full`` also citation validity/correctness, unverified references,
required-term coverage, cost/tokens and (optionally) LLM-judged faithfulness/relevance.
A good-looking answer is not evidence of a good RAG system - these numbers are.
"""

import argparse
import asyncio
import json
import re
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from backend.config.settings import get_settings
from backend.db.session import get_database
from backend.embeddings import EmbeddingError, create_embedder
from backend.evaluation.metrics import CaseResult, aggregate
from backend.ingestion import status as st
from backend.llm.openrouter import OpenRouterClient
from backend.models.llm import ChatMessage
from backend.rag.citations import validate_answer
from backend.rag.prompts import build_answer_messages
from backend.retrieval.query_understanding import analyze_query
from backend.retrieval.rerank import create_reranker
from backend.retrieval.service import RetrievalService
from backend.retrieval.types import RetrievalFilters, RetrievalResult

DATASET = Path(__file__).with_name("dataset.jsonl")
REPORTS = Path(__file__).with_name("reports")

JUDGE_PROMPT = (
    "You grade answers of a regulatory RAG assistant. Using ONLY the evidence, rate from 0 to 1: "
    "faithfulness (every regulatory claim in the answer is supported by the evidence; unsupported claims "
    "lower the score) and relevance (the answer addresses the question). Return JSON "
    '{"faithfulness": <0-1>, "relevance": <0-1>, "unsupported_claims": ["..."]}.'
)


def load_cases(path: Path, category: str | None) -> list[dict[str, Any]]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [case for case in cases if category is None or case["category"] == category]


def score_retrieval(case: dict[str, Any], result: RetrievalResult, analysis, k: int, latency: float) -> CaseResult:  # type: ignore[no-untyped-def]
    expected = case["expected"]
    keys = set(expected.get("regulation_keys") or [])
    top = result.candidates[:k]
    top_keys = [candidate.regulation_key or "" for candidate in top]
    evidence = [item.candidate for item in result.evidence]

    hit = recall = rr = article_hit = precision = None
    if keys:
        found = {key for key in top_keys if key in keys}
        hit = bool(found)
        recall = len(found) / len(keys)
        rr = next((1.0 / rank for rank, key in enumerate(top_keys, start=1) if key in keys), 0.0)
        if expected.get("articles"):
            wanted = set(expected["articles"])
            article_hit = any(
                candidate.regulation_key in keys and (candidate.article in wanted or candidate.article_end in wanted)
                for candidate in top
            )
        if evidence:
            precision = sum(1 for candidate in evidence if candidate.regulation_key in keys) / len(evidence)
    elif expected.get("any_document_types") and expected.get("answerable"):
        types = set(expected["any_document_types"])
        hit = any(candidate.document_type in types for candidate in top)
        rr = next((1.0 / rank for rank, c in enumerate(top, start=1) if c.document_type in types), 0.0)

    status_ok = None
    if expected.get("expect_status") and keys:
        matches = [candidate for candidate in top if candidate.regulation_key in keys]
        if matches:
            wanted_status = expected["expect_status"]
            status_ok = any(
                candidate.status == wanted_status or (wanted_status == "inactive" and st.is_historical(candidate.status))
                for candidate in matches
            )
        else:
            status_ok = False

    suggested_ok = None
    if expected.get("suggested_domain"):
        hinted = analysis.suggested_domain or next(
            (match["domain"] for match in result.trace.get("other_domain_matches", [])), None
        )
        suggested_ok = hinted == expected["suggested_domain"]

    return CaseResult(
        id=case["id"],
        category=case["category"],
        domain=case["domain"],
        question=case["question"],
        answerable=bool(expected.get("answerable", True)),
        is_sufficient=result.is_sufficient,
        hit_at_k=hit,
        recall_at_k=recall,
        reciprocal_rank=rr,
        article_hit=article_hit,
        evidence_precision=precision,
        authority_share=(
            sum(1 for candidate in evidence if candidate.source_type != "upload") / len(evidence) if evidence else None
        ),
        status_ok=status_ok,
        suggested_domain_ok=suggested_ok,
        latency_ms=latency,
        top_keys=top_keys[:5],
        # Query embedding failed: scored on keyword search only (not the configured model).
        vector_unavailable=bool(result.trace.get("timings", {}).get("vector_unavailable")),
    )


async def score_answer(
    case: dict[str, Any], result: RetrievalResult, analysis, client: OpenRouterClient, judge_model: str | None  # type: ignore[no-untyped-def]
) -> dict[str, Any]:
    expected = case["expected"]
    if not result.is_sufficient:
        return {"generated": False, "citation_validity": None, "citation_correctness": None}
    messages = build_answer_messages(
        question=case["question"], analysis=analysis, evidence=result.evidence, history=[], summary=None, today=date.today()
    )
    response = await client.complete_chat(messages)
    check = validate_answer(response.content, result.evidence)
    keys = set(expected.get("regulation_keys") or [])
    cited = [item for item in result.evidence if item.number in check.cited_numbers]
    correctness = (
        sum(1 for item in cited if item.candidate.regulation_key in keys) / len(cited) if cited and keys else None
    )
    marker_count = len(re.findall(r"\[\d", response.content)) or 1
    must = [term.lower() for term in expected.get("must_mention", [])]
    data: dict[str, Any] = {
        "generated": True,
        "answer": check.answer,
        "citation_validity": 1.0 - len(check.invalid_numbers) / marker_count,
        "citation_correctness": correctness,
        "unverified_references": check.unverified_references,
        "refused": check.is_refusal,
        "must_mention_coverage": (sum(1 for term in must if term in check.answer.lower()) / len(must)) if must else None,
        "input_tokens": response.usage.prompt_tokens if response.usage else None,
        "output_tokens": response.usage.completion_tokens if response.usage else None,
        "cost": response.usage.cost if response.usage else None,
    }
    if judge_model:
        evidence_text = messages[-1].content
        judged = await client.complete_chat(
            [
                ChatMessage(role="system", content=JUDGE_PROMPT),
                ChatMessage(role="user", content=f"{evidence_text}\n\nANSWER:\n{check.answer}"),
            ],
            model=judge_model,
            temperature=0.0,
            max_tokens=400,
            response_format={"type": "json_object"},
        )
        try:
            verdict = json.loads(re.sub(r"^```(?:json)?|```$", "", judged.content.strip()))
            data["faithfulness"] = float(verdict.get("faithfulness"))
            data["relevance"] = float(verdict.get("relevance"))
            data["unsupported_claims"] = verdict.get("unsupported_claims", [])
        except (ValueError, TypeError, json.JSONDecodeError):
            data["judge_error"] = judged.content[:300]
    return data


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--mode", choices=["retrieval", "full"], default="retrieval")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--category")
    parser.add_argument("--judge-model")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    settings = get_settings()
    database = get_database()
    client = OpenRouterClient(settings)
    embedder = create_embedder(settings)
    service = RetrievalService(
        settings=settings, database=database, embedder=embedder, reranker=create_reranker(settings, client)
    )
    if args.mode == "full" and not client.is_configured:
        raise SystemExit("--mode full needs GEMINI_API_KEY or OPENROUTER_API_KEY.")
    ensure_loaded = getattr(embedder, "ensure_loaded", None)
    if ensure_loaded is not None:
        # A local model loads (or downloads) first; meanwhile queries would give up after
        # EMBEDDING_QUERY_MAX_WAIT_SECONDS and be scored on keyword search only.
        try:
            await asyncio.to_thread(ensure_loaded)
        except EmbeddingError as exc:
            raise SystemExit(f"The embedding model could not be loaded: {exc.message}") from exc

    results: list[CaseResult] = []
    for case in load_cases(args.dataset, args.category):
        analysis = analyze_query(case["question"], domain=case["domain"])
        started = time.perf_counter()
        try:
            retrieved = await service.retrieve(analysis, filters=RetrievalFilters(domain=case["domain"]))
            latency = round((time.perf_counter() - started) * 1000, 1)
            outcome = score_retrieval(case, retrieved, analysis, args.k, latency)
            if args.mode == "full":
                outcome.answer = await score_answer(case, retrieved, analysis, client, args.judge_model)
        except Exception as exc:  # keep evaluating the rest
            outcome = CaseResult(
                id=case["id"], category=case["category"], domain=case["domain"], question=case["question"],
                answerable=bool(case["expected"].get("answerable", True)), is_sufficient=False, hit_at_k=None,
                recall_at_k=None, reciprocal_rank=None, article_hit=None, evidence_precision=None,
                authority_share=None, status_ok=None, suggested_domain_ok=None,
                latency_ms=round((time.perf_counter() - started) * 1000, 1), error=f"{type(exc).__name__}: {exc}",
            )
        results.append(outcome)
        ok = outcome.sufficiency_correct and outcome.hit_at_k is not False and not outcome.vector_unavailable
        print(
            f"{'OK ' if ok else '!! '}{outcome.id:22} sufficient={str(outcome.is_sufficient):5} "
            f"hit@{args.k}={outcome.hit_at_k} rr={outcome.reciprocal_rank} top={outcome.top_keys[:3]}"
            + (" NO-VECTOR-SEARCH" if outcome.vector_unavailable else "")
            + (f" ERROR {outcome.error}" if outcome.error else "")
        )

    summary = aggregate(results)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": args.mode,
        "k": args.k,
        "embedding_model": embedder.model_key,
        "reranker": service.reranker.name,
        "llm_model": settings.llm_default_model if args.mode == "full" else None,
        "summary": summary,
        "cases": [result.__dict__ for result in results],
    }
    output = args.output or REPORTS / f"eval-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print("\nSUMMARY")
    for key, value in summary.items():
        if key != "by_category":
            print(f"  {key:30} {value}")
    print("  by_category:")
    for category, values in summary["by_category"].items():
        print(f"    {category:22} {values}")
    print(f"\nReport written to {output}")
    await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
