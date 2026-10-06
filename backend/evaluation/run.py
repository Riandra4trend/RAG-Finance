"""Evaluate the RAG system on a labelled dataset.

    python -m backend.evaluation.run                         # retrieval only (free, no LLM)
    python -m backend.evaluation.run --mode full             # + answers through the chat pipeline
    python -m backend.evaluation.run --mode full --judge-model deepseek/deepseek-v4-flash
    python -m backend.evaluation.run --category historical --k 10 --output report.json
    python -m backend.evaluation.run --dataset backend/evaluation/dataset_tax.jsonl --split dev
    python -m backend.evaluation.run --domain auto --planner llm     # routing + the LLM query planner
    python -m backend.evaluation.run --dataset backend/evaluation/dataset_routing.jsonl --routing-only
    python -m backend.evaluation.run --baseline backend/evaluation/reports/baseline.json   # deltas

Dataset lines: ``id``, ``category``, ``domain`` (the domain the question is asked in; "auto"
= none), ``expected_domain`` (the domain that should answer it; defaults to ``domain``, null =
any, e.g. an off-topic question), ``split`` ("dev" by default; "holdout" cases are kept away
from whoever tunes the glossary), ``question`` and ``expected``: ``regulation_keys``,
``articles``, ``groups`` (a multi-part question: one list of acceptable regulations per part),
``answerable`` (in the labelled domain), ``expect_status``, ``suggested_domain``,
``must_mention`` and ``answer_modes`` (default: grounded/hybrid when answerable,
no_answer/general otherwise).

``--domain``: ``case`` asks each question in its case's domain ("auto" = routed), ``auto``
routes every question, ``tax``/``finance`` asks every question there (the service may still
reroute it). ``--planner``: ``off`` (no plan), ``heuristic`` (free), ``llm`` (the LLM planner on
every question, falling back to the heuristic plan) or ``auto`` (production: the LLM only when
needed). ``retrieve_question`` is used when the retrieval service has it; ``--legacy`` scores
``retrieve()`` in the case's domain instead (finance for a case without one, the old UI default).

Metrics: retrieval hit@k / recall@k / MRR / article hit, part hit (per expected group),
evidence precision, source authority share, status correctness (current vs historical),
sufficiency (answerable questions get evidence, unanswerable ones an explicit no-answer),
routing accuracy, wrong-domain evidence, domain hints, latency (total, keyword, vector,
planner), planner fallbacks; with ``--mode full`` (the real chat pipeline: routing, planner,
answer modes; the eval conversations are deleted afterwards) also the answer mode,
citation validity/correctness, unverified references, required-term coverage, cost/tokens
and (optionally) LLM-judged faithfulness/relevance. ``--routing-only`` needs no database: it
reports which domain the question's words decide (a tie is searched in both domains).
A good-looking answer is not evidence of a good RAG system - these numbers are.
"""

import argparse
import asyncio
import inspect
import json
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import delete

from backend.config.settings import get_settings
from backend.db.models import Conversation
from backend.db.session import Database, get_database
from backend.embeddings import EmbeddingError, create_embedder
from backend.evaluation.metrics import CaseResult, aggregate, expected_answer_modes, failures, group_hits
from backend.ingestion import status as st
from backend.llm.openrouter import OpenRouterClient
from backend.models.llm import ChatMessage
from backend.rag.citations import split_general_section
from backend.rag.memory import ConversationMemory
from backend.rag.service import ChatInput, RagService
from backend.retrieval.planner import PlannerComplete
from backend.retrieval.query_understanding import analyze_query, domain_scores
from backend.retrieval.rerank import create_reranker
from backend.retrieval.service import DEFAULT_DOMAIN, REASON_REQUESTED, RetrievalService, rank_domains
from backend.retrieval.types import RetrievalFilters, RetrievalResult

DATASET = Path(__file__).with_name("dataset.jsonl")
REPORTS = Path(__file__).with_name("reports")
AUTO = "auto"  # a case's domain when the question is asked without one
# --planner -> QUERY_PLANNER_MODE ("llm" = the LLM planner on every question).
PLANNER_MODES = {"off": "off", "heuristic": "heuristic", "llm": "always", "auto": "auto"}
LLM_PLANNERS = ("llm", "auto")

JUDGE_PROMPT = (
    "You grade answers of a regulatory RAG assistant. Using ONLY the evidence, rate from 0 to 1: "
    "faithfulness (every regulatory claim in the answer is supported by the evidence; unsupported claims "
    "lower the score) and relevance (the answer addresses the question). Return JSON "
    '{"faithfulness": <0-1>, "relevance": <0-1>, "unsupported_claims": ["..."]}.'
)
_MARKER = re.compile(r"\[(\d{1,3}(?:\s*[,;–-]\s*\d{1,3})*)\]")


def load_cases(
    path: Path, category: str | None, *, split: str = "all", ids: list[str] | None = None
) -> list[dict[str, Any]]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [
        case
        for case in cases
        if (category is None or case["category"] == category)
        and (split == "all" or case_split(case) == split)
        and (not ids or case["id"] in ids)
    ]


def case_split(case: dict[str, Any]) -> str:
    return case.get("split") or "dev"


def expected_domain(case: dict[str, Any]) -> str | None:
    """The domain that should answer the question (None = any)."""
    if "expected_domain" in case:
        return case["expected_domain"]
    return None if case["domain"] == AUTO else case["domain"]


def requested_domain(case: dict[str, Any], choice: str) -> str | None:
    """The domain the question is asked in for ``--domain`` (None = routed)."""
    if choice == AUTO:
        return None
    if choice == "case":
        return None if case["domain"] == AUTO else case["domain"]
    return choice


def routing_ok(case: dict[str, Any], domain_used: str | None, reason: str | None) -> bool | None:
    """Did the question end up in the domain that should answer it? Not scored without an
    expectation, without routing (the legacy path), or when it was asked in that domain and
    kept there (nothing was routed)."""
    wanted = expected_domain(case)
    if wanted is None or not domain_used or not reason:
        return None
    if reason == REASON_REQUESTED and domain_used == wanted:
        return None
    return domain_used == wanted


def sufficiency_scored(case: dict[str, Any], domain_used: str | None) -> bool:
    """``answerable`` is labelled for the case's domain: a question correctly routed away
    from it (asked in finance, answered in tax) has no label in the domain it went to."""
    wanted = expected_domain(case)
    labelled = wanted if case["domain"] == AUTO else case["domain"]
    return not (domain_used and wanted and domain_used == wanted and labelled != wanted)


@dataclass
class PlannerRun:
    """The LLM planner calls made for one case (``--planner`` llm/auto)."""

    mode: str
    calls: int = 0
    ms: float = 0.0


class PlannerProbe:
    """The ``planner_complete`` callable given to ``retrieve_question``: the chat's own planner call
    (``RagService.complete_plan``: QUERY_PLANNER_MODEL or the cheapest configured model, JSON only,
    QUERY_PLANNER_TIMEOUT_SECONDS, the pause after a failure), counted and timed per case."""

    def __init__(self, complete: PlannerComplete, mode: str) -> None:
        self.complete = complete
        self.run = PlannerRun(mode)

    @classmethod
    def for_chat(cls, rag: RagService, mode: str) -> "PlannerProbe":
        return cls(rag.complete_plan, mode)

    def reset(self) -> PlannerRun:
        self.run = PlannerRun(self.run.mode)
        return self.run

    async def __call__(self, messages: list[ChatMessage]) -> str:
        started = time.perf_counter()
        self.run.calls += 1
        try:
            return await self.complete(messages)
        finally:
            self.run.ms += (time.perf_counter() - started) * 1000


def plan_summary(plan: Any) -> dict[str, Any] | None:
    """The plan for the report, without its full-text concepts (they are in the trace)."""
    if plan is None:
        return None
    data = plan.to_dict() if hasattr(plan, "to_dict") else dict(vars(plan))
    for part in data.get("parts", []):
        part.pop("concepts", None)
    return data


def planner_fallback(plan: Any, run: PlannerRun | None) -> bool | None:
    """True when the LLM planner was asked but the heuristic plan was used (timeout, invalid
    JSON, quota); None when it was not asked (``--planner`` off/heuristic, or auto skipped it)."""
    if run is None or run.mode not in LLM_PLANNERS:
        return None
    source = getattr(plan, "source", None)
    reason = getattr(plan, "fallback_reason", None)
    if run.mode == "auto" and not (run.calls or source == "llm" or reason):
        return None
    return source != "llm" or bool(reason)


def score_retrieval(
    case: dict[str, Any],
    result: RetrievalResult,
    analysis: Any,
    k: int,
    latency: float,
    *,
    planner: PlannerRun | None = None,
) -> CaseResult:
    expected = case["expected"]
    analysis = analysis if analysis is not None else result.analysis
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

    domain_used = result.domain_used or None
    reason = result.domain_reason or None
    suggested_ok = None
    if expected.get("suggested_domain"):
        if domain_used and domain_used != case["domain"]:
            hinted = domain_used  # routed there
        else:
            hinted = getattr(analysis, "suggested_domain", None) or next(
                (match["domain"] for match in result.trace.get("other_domain_matches", [])), None
            )
        suggested_ok = hinted == expected["suggested_domain"]

    wanted_domain = expected_domain(case)
    groups = expected.get("groups") or []
    part_hits = group_hits(groups, top_keys)
    evidence_hits = group_hits(groups, [candidate.regulation_key or "" for candidate in evidence])
    timings = result.trace.get("timings", {})
    # The retrieval service times the whole planning (heuristic, and the LLM call when there is one).
    planner_ms = timings.get("plan_ms", timings.get("planner_ms"))
    if planner_ms is None and planner is not None and planner.calls:
        planner_ms = round(planner.ms, 1)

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
        top_keys=top_keys,
        # Query embedding failed: scored on keyword search only (not the configured model).
        vector_unavailable=bool(timings.get("vector_unavailable")),
        split=case_split(case),
        expected_keys=sorted(keys),
        expected_domain=wanted_domain,
        domain_used=domain_used,
        domain_reason=reason,
        routing_ok=routing_ok(case, domain_used, reason),
        routing=result.trace.get("domain", {}),
        sufficiency_scored=sufficiency_scored(case, domain_used),
        part_hits=part_hits,
        part_hit=sum(part_hits) / len(part_hits) if part_hits else None,
        evidence_part_hit=sum(evidence_hits) / len(evidence_hits) if evidence_hits else None,
        evidence_count=len(evidence),
        wrong_domain_evidence=(
            sum(1 for candidate in evidence if candidate.domain != wanted_domain) if wanted_domain else 0
        ),
        plan=plan_summary(result.plan),
        part_coverage=dict(result.part_coverage),
        gaps=list(result.gaps),
        keyword_ms=timings.get("keyword_ms"),
        vector_ms=timings.get("vector_ms"),
        planner_ms=planner_ms,
        planner_calls=planner.calls if planner is not None else 0,
        planner_fallback=planner_fallback(result.plan, planner),
    )


def error_result(case: dict[str, Any], error: str, latency: float) -> CaseResult:
    return CaseResult(
        id=case["id"], category=case["category"], domain=case["domain"], question=case["question"],
        answerable=bool(case["expected"].get("answerable", True)), is_sufficient=False, hit_at_k=None,
        recall_at_k=None, reciprocal_rank=None, article_hit=None, evidence_precision=None,
        authority_share=None, status_ok=None, suggested_domain_ok=None, latency_ms=latency, error=error,
        split=case_split(case), expected_keys=sorted(case["expected"].get("regulation_keys") or []),
        expected_domain=expected_domain(case),
    )


# -- answers (--mode full) -------------------------------------------------------------------


@dataclass
class ChatTranscript:
    """What the chat pipeline streamed for one question."""

    conversation_id: str | None = None
    domain: dict[str, Any] = field(default_factory=dict)  # the "domain" event {requested, used, reason}
    sources: list[dict[str, Any]] = field(default_factory=list)  # the evidence given to the model
    modes: list[dict[str, Any]] = field(default_factory=list)  # "answer_mode" events {mode, reason}
    raw: list[str] = field(default_factory=list)  # tokens since the last answer_mode switch (uncleaned)
    done: dict[str, Any] | None = None
    error: dict[str, Any] | None = None

    def add(self, event: str, data: dict[str, Any]) -> None:
        if event == "conversation":
            self.conversation_id = data.get("conversation_id")
        elif event == "domain":
            self.domain = data
        elif event == "sources":
            self.sources = list(data.get("sources") or [])
        elif event == "answer_mode":
            self.modes.append(data)
            self.raw.clear()  # the client discards the text streamed so far
        elif event == "token":
            self.raw.append(data.get("text") or "")
        elif event == "done":
            self.done = data
        elif event == "error":
            self.error = data


def _fold(text: str) -> str:
    return " ".join(text.replace(" ", " ").lower().split())


def score_answer(case: dict[str, Any], chat: ChatTranscript) -> dict[str, Any]:
    """Score one chat answer against the case's expectations."""
    expected = case["expected"]
    if chat.done is None:
        message = (chat.error or {}).get("message") or "the chat ended without a done event"
        return {"generated": False, "error": message}
    done = chat.done
    mode = done.get("answer_mode")
    answer = done.get("answer") or ""
    domain_used = chat.domain.get("used") or done.get("domain")
    wanted_domain = expected_domain(case)
    cited = [item for item in done.get("citations") or [] if item.get("cited")]
    keys = set(expected.get("regulation_keys") or [])

    numbers = [int(n) for group in _MARKER.findall("".join(chat.raw)) for n in re.findall(r"\d+", group)]
    valid = {item.get("number") for item in chat.sources}
    validity = None
    if chat.sources and mode in ("grounded", "hybrid"):
        validity = 1.0 - sum(1 for number in numbers if number not in valid) / max(len(numbers), 1)
    must = expected.get("must_mention") or []
    folded = _fold(answer)
    missing = [term for term in must if _fold(term) not in folded]
    usage = done.get("usage") or {}
    return {
        "generated": True,
        "answer_mode": mode,
        "answer_mode_ok": mode in expected_answer_modes(expected),
        "mode_reasons": [item.get("reason") for item in chat.modes if item.get("reason")],
        "domain_used": domain_used,
        "domain_reason": chat.domain.get("reason"),
        "answer": answer,
        "citations": len(cited),
        "citation_validity": validity,
        "citation_correctness": (
            sum(1 for item in cited if item.get("regulation_key") in keys) / len(cited) if cited and keys else None
        ),
        "cited_keys": sorted({item.get("regulation_key") or "" for item in cited}),
        "wrong_domain_citations": len(cited) if wanted_domain and domain_used and domain_used != wanted_domain else 0,
        "unverified_references": done.get("unverified_references") or [],
        "warnings": done.get("warnings") or [],
        # The model judged the evidence irrelevant (a grounded refusal).
        "refused": any(item.get("reason") == "evidence_not_relevant" for item in chat.modes),
        "must_mention_coverage": (len(must) - len(missing)) / len(must) if must else None,
        "missing_mentions": missing,
        "latency_ms": done.get("latency_ms"),
        "model": done.get("model"),
        "input_tokens": usage.get("prompt_tokens"),
        "output_tokens": usage.get("completion_tokens"),
        "cost": done.get("cost"),
    }


def grounded_part(answer: str) -> str:
    """The answer without a hybrid answer's labelled general-knowledge section (as the citation
    check splits it: from its heading to the next heading of its level)."""
    return split_general_section(answer)[0].rstrip()


def evidence_text(sources: list[dict[str, Any]]) -> str:
    return "\n\n".join(
        f"[{item.get('number')}] {item.get('document_number') or item.get('title')} {item.get('location') or ''}\n"
        f"{item.get('text') or item.get('excerpt') or ''}"
        for item in sources
    )


async def judge_answer(
    client: OpenRouterClient, model: str, question: str, sources: list[dict[str, Any]], answer: str
) -> dict[str, Any]:
    prompt = f"QUESTION:\n{question}\n\nEVIDENCE:\n{evidence_text(sources)}\n\nANSWER:\n{grounded_part(answer)}"
    judged = await client.complete_chat(
        [ChatMessage(role="system", content=JUDGE_PROMPT), ChatMessage(role="user", content=prompt)],
        model=model,
        temperature=0.0,
        max_tokens=400,
        response_format={"type": "json_object"},
    )
    try:
        verdict = json.loads(re.sub(r"^```(?:json)?|```$", "", judged.content.strip()))
        return {
            "faithfulness": float(verdict.get("faithfulness")),
            "relevance": float(verdict.get("relevance")),
            "unsupported_claims": verdict.get("unsupported_claims", []),
        }
    except (ValueError, TypeError, json.JSONDecodeError):
        return {"judge_error": judged.content[:300]}


async def answer_case(
    case: dict[str, Any],
    rag: RagService,
    database: Database,
    *,
    requested: str | None,
    client: OpenRouterClient,
    judge_model: str | None,
    keep_conversation: bool,
) -> dict[str, Any]:
    """Ask the question through the chat pipeline (routing, planner, answer modes, citation
    checks) and score the answer; the eval conversation is deleted afterwards."""
    chat = ChatTranscript()
    try:
        async for event in rag.stream(ChatInput(message=case["question"], domain=requested), user_id=None):
            chat.add(event.event, event.data)
    except Exception as exc:  # an answer error; the case's retrieval scores stand
        chat.error = {"message": f"{type(exc).__name__}: {exc}"}
    finally:
        if chat.conversation_id and not keep_conversation:
            async with database.session() as session:
                await session.execute(delete(Conversation).where(Conversation.id == uuid.UUID(chat.conversation_id)))
                await session.commit()
    data = score_answer(case, chat)
    if judge_model and data.get("generated") and chat.sources and data["answer_mode"] != "general":
        data.update(await judge_answer(client, judge_model, case["question"], chat.sources, data["answer"]))
    return data


# -- retrieval -------------------------------------------------------------------------------


def _accepted(function: Callable[..., Any], **kwargs: Any) -> dict[str, Any]:
    """The keyword arguments ``function`` accepts (the retrieval API grows by package)."""
    parameters = inspect.signature(function).parameters
    if any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return kwargs
    return {key: value for key, value in kwargs.items() if key in parameters}


async def retrieve_case(
    service: RetrievalService,
    case: dict[str, Any],
    *,
    requested: str | None,
    planner: str,
    probe: PlannerProbe | None,
    legacy: bool,
) -> tuple[RetrievalResult, Any]:
    retrieve_question = None if legacy else getattr(service, "retrieve_question", None)
    if retrieve_question is None:
        domain = requested or DEFAULT_DOMAIN
        analysis = analyze_query(case["question"], domain=domain)
        return await service.retrieve(analysis, filters=RetrievalFilters(domain=domain)), analysis
    kwargs = _accepted(
        retrieve_question,
        requested_domain=requested,
        planner_mode=PLANNER_MODES[planner],
        planner_complete=probe,
    )
    result = await retrieve_question(case["question"], **kwargs)
    return result, result.analysis


# -- routing only (no database) --------------------------------------------------------------


def route_offline(cases: list[dict[str, Any]], *, margin: int) -> list[dict[str, Any]]:
    """The domain each question's words decide (DOMAIN_HINTS, DOMAIN_ROUTING_MARGIN); a tie is
    searched in every contending domain at run time and the better result kept."""
    rows = []
    for case in cases:
        scores = domain_scores(case["question"])
        decided, contenders = rank_domains(scores, margin=margin)
        wanted = expected_domain(case)
        rows.append(
            {
                "id": case["id"],
                "split": case_split(case),
                "requested": requested_domain(case, "case"),
                "expected_domain": wanted,
                "scores": scores,
                "decided": decided,
                "contenders": contenders,
                "ok": None if wanted is None or decided is None else decided == wanted,
                "tie_includes_expected": decided is None and wanted in contenders,
            }
        )
    return rows


def routing_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    known = [row for row in rows if row["expected_domain"]]
    correct = sum(1 for row in known if row["ok"])
    ties = [row for row in known if row["decided"] is None]
    tie_ok = sum(1 for row in ties if row["tie_includes_expected"])
    return {
        "cases": len(rows),
        "with_expected_domain": len(known),
        "decided_correct": correct,
        "decided_wrong": sum(1 for row in known if row["ok"] is False),
        "ties": len(ties),
        "ties_including_expected": tie_ok,
        # Ties counted as wrong / as right (dual retrieval still has to pick the better result).
        "accuracy_lower": round(correct / len(known), 4) if known else None,
        "accuracy_upper": round((correct + tie_ok) / len(known), 4) if known else None,
        "no_expectation_decided": sum(1 for row in rows if not row["expected_domain"] and row["decided"]),
    }


def print_routing(rows: list[dict[str, Any]], summary: dict[str, Any]) -> None:
    for row in rows:
        scores = " ".join(f"{domain}={score}" for domain, score in row["scores"].items())
        verdict = row["decided"] or "tie:" + "+".join(row["contenders"])
        flag = "OK " if row["ok"] or row["tie_includes_expected"] else ("-- " if not row["expected_domain"] else "!! ")
        asked = f" (asked in {row['requested']})" if row["requested"] else ""
        print(f"{flag}{row['id']:22} expected={str(row['expected_domain']):8} {scores:18} -> {verdict}{asked}")
    print("\nROUTING (domain words only; ties go to dual retrieval)")
    for key, value in summary.items():
        print(f"  {key:30} {value}")


# -- output ----------------------------------------------------------------------------------


def case_line(outcome: CaseResult, k: int) -> str:
    reasons = failures(outcome)
    route = f"{outcome.domain_used or outcome.domain}/{outcome.domain_reason or '-'}"
    parts = f" parts={sum(outcome.part_hits)}/{len(outcome.part_hits)}" if outcome.part_hits else ""
    mode = f" answer={outcome.answer.get('answer_mode')}" if outcome.answer else ""
    return (
        f"{'!! ' if reasons else 'OK '}{outcome.id:22} {route:20} sufficient={str(outcome.is_sufficient):5} "
        f"hit@{k}={outcome.hit_at_k}{parts} rr={outcome.reciprocal_rank}{mode} top={outcome.top_keys[:3]}"
        + (" NO-VECTOR-SEARCH" if outcome.vector_unavailable else "")
        + (f" ERROR {outcome.error}" if outcome.error else "")
    )


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool) or isinstance(value, int):
        return str(int(value))
    return f"{value:.1f}" if abs(value) >= 10 else f"{value:.3f}"


def summary_table(summary: dict[str, Any], baseline: dict[str, Any] | None = None) -> list[str]:
    """The numeric metrics as rows; columns: all cases, each split, the delta to a baseline."""
    columns = [("all", summary), *summary.get("by_split", {}).items()]
    header = f"  {'metric':30}" + "".join(f"{name:>10}" for name, _ in columns)
    lines = [header + (f"{'vs base':>10}" if baseline is not None else "")]
    for key, value in summary.items():
        if isinstance(value, dict):
            continue
        values = [data.get(key) for _, data in columns]
        base = baseline.get(key) if baseline is not None else None
        if all(item is None for item in values) and base is None:
            continue
        row = f"  {key:30}" + "".join(f"{_fmt(item):>10}" for item in values)
        if baseline is not None:
            delta = "" if value is None or base is None else f"{value - base:+.3f}"
            row += f"{delta:>10}"
        lines.append(row)
    return lines


def print_failures(results: list[CaseResult], cases: dict[str, dict[str, Any]], k: int) -> None:
    failed = [(result, failures(result)) for result in results]
    failed = [(result, reasons) for result, reasons in failed if reasons]
    print(f"\nFAILURES ({len(failed)} of {len(results)})")
    for result, reasons in failed:
        route = f"{result.domain_used or result.domain}/{result.domain_reason or '-'}"
        print(f"  {result.id} [{result.split}] {route}: {'; '.join(reasons)}")
        groups = cases[result.id]["expected"].get("groups") or []
        missed = [group for group, hit in zip(groups, result.part_hits, strict=False) if not hit]
        if result.expected_keys:
            print(f"      expected: {', '.join(result.expected_keys)}")
        if missed:
            print(f"      parts missed: {' | '.join(', '.join(group) for group in missed)}")
        print(f"      got top {k}: {', '.join(key or '?' for key in result.top_keys) or '-'}")
        if result.routing.get("scores"):
            print(f"      domain words: {result.routing['scores']}")
        if result.gaps:
            print(f"      gaps: {result.gaps}")


def load_baseline(path: Path, ids: set[str]) -> dict[str, Any] | None:
    """An earlier report's summary, re-aggregated over the cases of this run."""
    report = json.loads(path.read_text(encoding="utf-8"))
    cases = [CaseResult.from_dict(item) for item in report.get("cases", []) if item.get("id") in ids]
    if not cases:
        print(f"Baseline {path} has none of these cases: no deltas.")
        return None
    return aggregate(cases)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--mode", choices=["retrieval", "full"], default="retrieval")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--category")
    parser.add_argument("--ids", help="Comma-separated case ids")
    parser.add_argument("--split", choices=["dev", "holdout", "all"], default="all")
    parser.add_argument("--domain", choices=["case", AUTO, "tax", "finance"], default="case")
    parser.add_argument("--planner", choices=list(PLANNER_MODES), default="heuristic")
    parser.add_argument("--legacy", action="store_true", help="Score retrieve() in the case's domain (no routing)")
    parser.add_argument("--routing-only", action="store_true", help="Domain words only: no database, no search")
    parser.add_argument("--baseline", type=Path, help="An earlier report: print the deltas")
    parser.add_argument("--judge-model")
    parser.add_argument("--keep-conversations", action="store_true", help="Keep the --mode full chats")
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    ids = [item.strip() for item in args.ids.split(",") if item.strip()] if args.ids else None
    cases = load_cases(args.dataset, args.category, split=args.split, ids=ids)
    if not cases:
        raise SystemExit("No case matches the dataset/category/split/ids given.")
    if args.routing_only:
        rows = route_offline(cases, margin=get_settings().domain_routing_margin)
        summary = routing_summary(rows)
        print_routing(rows, summary)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps({"summary": summary, "cases": rows}, indent=2), encoding="utf-8")
        return

    settings = get_settings().model_copy(update={"query_planner_mode": PLANNER_MODES[args.planner]})
    database = get_database()
    client = OpenRouterClient(settings, database=database)
    embedder = create_embedder(settings)
    service = RetrievalService(
        settings=settings, database=database, embedder=embedder, reranker=create_reranker(settings, client)
    )
    if (args.mode == "full" or args.planner in LLM_PLANNERS) and not (await client.catalog()).endpoints:
        raise SystemExit("--mode full and --planner llm/auto need an LLM API key: add one in Settings.")
    rag = RagService(
        settings=settings, database=database, retrieval=service, llm=client, memory=ConversationMemory(settings, client)
    )
    probe = PlannerProbe.for_chat(rag, args.planner) if args.planner in LLM_PLANNERS else None
    ensure_loaded = getattr(embedder, "ensure_loaded", None)
    if ensure_loaded is not None:
        # A local model loads (or downloads) first; meanwhile queries would give up after
        # EMBEDDING_QUERY_MAX_WAIT_SECONDS and be scored on keyword search only.
        try:
            await asyncio.to_thread(ensure_loaded)
        except EmbeddingError as exc:
            raise SystemExit(f"The embedding model could not be loaded: {exc.message}") from exc

    results: list[CaseResult] = []
    for case in cases:
        requested = requested_domain(case, args.domain)
        run = probe.reset() if probe is not None else PlannerRun(args.planner)
        started = time.perf_counter()
        try:
            retrieved, analysis = await retrieve_case(
                service, case, requested=requested, planner=args.planner, probe=probe, legacy=args.legacy
            )
            latency = round((time.perf_counter() - started) * 1000, 1)
            outcome = score_retrieval(case, retrieved, analysis, args.k, latency, planner=run)
            if args.mode == "full":
                outcome.answer = await answer_case(
                    case, rag, database, requested=requested, client=client, judge_model=args.judge_model,
                    keep_conversation=args.keep_conversations,
                )
        except Exception as exc:  # keep evaluating the rest
            latency = round((time.perf_counter() - started) * 1000, 1)
            outcome = error_result(case, f"{type(exc).__name__}: {exc}", latency)
        results.append(outcome)
        print(case_line(outcome, args.k))

    summary = aggregate(results)
    baseline = load_baseline(args.baseline, {result.id for result in results}) if args.baseline else None
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": str(args.dataset),
        "mode": args.mode,
        "k": args.k,
        "domain": args.domain,
        "planner": args.planner,
        "split": args.split,
        "legacy": args.legacy,
        "embedding_model": embedder.model_key,
        "reranker": service.reranker.name,
        "llm_model": await client.default_model() if args.mode == "full" else None,
        "summary": summary,
        "baseline": {"path": str(args.baseline), "summary": baseline} if baseline else None,
        "cases": [result.__dict__ for result in results],
    }
    output = args.output or REPORTS / f"eval-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    print_failures(results, {case["id"]: case for case in cases}, args.k)
    print(f"\nSUMMARY  k={args.k} domain={args.domain} planner={args.planner} split={args.split}"
          + (" legacy" if args.legacy else ""))
    print("\n".join(summary_table(summary, baseline)))
    if summary.get("answer_mode_counts"):
        print(f"  answer modes: {summary['answer_mode_counts']}")
    print("  by category:")
    for category, values in summary["by_category"].items():
        print(f"    {category:24} " + "  ".join(f"{key}={_fmt(value)}" for key, value in values.items()))
    print(f"\nReport written to {output}")
    await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
