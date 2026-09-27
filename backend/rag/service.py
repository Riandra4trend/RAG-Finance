"""RAG orchestration for chat.

    conversation + memory → query understanding (→ optional follow-up rewrite)
    → hybrid retrieval → [no evidence: deterministic no-answer, no LLM call]
    → prompt (system rules + evidence) → streamed generation
    → citation validation → persist message + retrieval log

Every step is streamed to the client as a typed event, and every request writes a
``retrieval_logs`` row (query, rewrite, candidates with scores, final context, model,
latency, tokens, cost, citations, warnings) for observability and debugging.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from backend.config.settings import Settings
from backend.core.errors import AppError, NotFoundError
from backend.db.models import Conversation, RetrievalLog, utcnow
from backend.db.session import Database
from backend.domains import DOMAINS, get_domain
from backend.llm.exceptions import LlmError
from backend.llm.openrouter import OpenRouterClient
from backend.models.llm import LlmUsage
from backend.rag import prompts
from backend.rag.citations import candidate_payload, citation_payload, validate_answer
from backend.rag.memory import ConversationMemory
from backend.retrieval.query_understanding import analyze_query, build_retrieval_query
from backend.retrieval.service import RetrievalService
from backend.retrieval.types import RetrievalFilters, RetrievalResult
from backend.services import conversations as conversation_store

logger = logging.getLogger(__name__)


@dataclass
class ChatInput:
    message: str
    domain: str
    conversation_id: uuid.UUID | None = None
    model: str | None = None
    regenerate: bool = False
    sources: list[str] = field(default_factory=list)
    document_types: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)


@dataclass
class ChatEvent:
    event: str
    data: dict[str, Any]


class RagService:
    def __init__(
        self,
        *,
        settings: Settings,
        database: Database,
        retrieval: RetrievalService,
        llm: OpenRouterClient,
        memory: ConversationMemory,
    ) -> None:
        self.settings = settings
        self.database = database
        self.retrieval = retrieval
        self.llm = llm
        self.memory = memory
        self._background: set[asyncio.Task[None]] = set()

    def resolve_model(self, requested: str | None) -> str:
        if requested and requested in self.settings.available_models:
            return requested
        if requested:
            raise AppError(
                f"Model '{requested}' is not enabled.",
                code="model_not_allowed",
                suggested_action="Choose one of the models listed by /api/config.",
            )
        return self.settings.openrouter_model

    async def stream(self, request: ChatInput, *, user_id: uuid.UUID | None) -> AsyncIterator[ChatEvent]:
        started = time.perf_counter()
        stage_ms: dict[str, float] = {}
        if request.domain not in DOMAINS:
            raise AppError(f"Unknown knowledge domain '{request.domain}'.", code="invalid_domain")
        model = self.resolve_model(request.model)
        domain = get_domain(request.domain)

        # -- conversation ------------------------------------------------------------------
        async with self.database.session() as session:
            if request.conversation_id:
                conversation = await conversation_store.get_conversation(
                    session, request.conversation_id, user_id=user_id
                )
            else:
                conversation = await conversation_store.create_conversation(
                    session, user_id=user_id, domain=request.domain,
                    title=conversation_store.conversation_title(request.message),
                )
            conversation.domain = request.domain
            question = request.message.strip()
            if request.regenerate:
                previous_user = await conversation_store.delete_last_assistant(session, conversation.id)
                if previous_user is None:
                    raise NotFoundError("There is no question to regenerate in this conversation.")
                question = previous_user.content
            history_rows = await conversation_store.messages_for(session, conversation.id)
            if not request.regenerate:
                user_message = await conversation_store.add_message(
                    session, conversation=conversation, role="user", content=question
                )
                user_message_id = user_message.id
            else:
                user_message_id = next(
                    (row.id for row in reversed(history_rows) if row.role == "user"), None
                )
                history_rows = [row for row in history_rows if row.id != user_message_id]
            summary = conversation.summary
            conversation_id = conversation.id
            conversation_title = conversation.title
            await session.commit()

        assistant_id = uuid.uuid4()
        log_id = uuid.uuid4()
        yield ChatEvent(
            "conversation",
            {
                "conversation_id": str(conversation_id),
                "title": conversation_title,
                "user_message_id": str(user_message_id) if user_message_id else None,
                "assistant_message_id": str(assistant_id),
                "domain": request.domain,
                "model": model,
            },
        )

        answer_parts: list[str] = []
        usage: LlmUsage | None = None
        retrieval: RetrievalResult | None = None
        analysis = None
        status = "complete"
        try:
            # -- understanding ---------------------------------------------------------------
            yield ChatEvent("status", {"stage": "understanding", "message": "Memahami pertanyaan"})
            mark = time.perf_counter()
            history = self.memory.history_messages(history_rows)
            analysis = analyze_query(question, domain=request.domain, has_history=bool(history))
            mode = self.settings.query_rewrite_mode
            if history and (mode == "always" or (mode == "followup" and analysis.is_followup)):
                rewritten = await self.memory.condense(question, history)
                if rewritten and rewritten != question:
                    rewritten_analysis = analyze_query(rewritten, domain=request.domain, has_history=True)
                    rewritten_analysis.original = question
                    rewritten_analysis.rewritten = True
                    rewritten_analysis.retrieval_query = build_retrieval_query(rewritten_analysis, rewritten)
                    analysis = rewritten_analysis
            stage_ms["understanding_ms"] = _ms(mark)
            yield ChatEvent(
                "analysis",
                {
                    "intent": analysis.intent,
                    "temporal_mode": analysis.temporal_mode,
                    "retrieval_query": analysis.retrieval_query,
                    "rewritten": analysis.rewritten,
                    "regulations": [ref.label for ref in analysis.regulation_refs],
                    "articles": [ref.label for ref in analysis.article_refs],
                    "suggested_domain": analysis.suggested_domain,
                },
            )

            # -- retrieval -------------------------------------------------------------------
            yield ChatEvent("status", {"stage": "retrieving", "message": "Mencari sumber resmi"})
            mark = time.perf_counter()
            retrieval = await self.retrieval.retrieve(
                analysis,
                filters=RetrievalFilters(
                    domain=request.domain,
                    sources=request.sources,
                    document_types=request.document_types,
                    statuses=request.statuses,
                ),
            )
            stage_ms["retrieval_ms"] = _ms(mark)
            evidence_payload = [citation_payload(item, cited=False) for item in retrieval.evidence]
            yield ChatEvent(
                "sources",
                {
                    "sources": evidence_payload,
                    "is_sufficient": retrieval.is_sufficient,
                    "near_misses": [candidate_payload(candidate) for candidate in retrieval.near_misses],
                },
            )

            if not retrieval.is_sufficient:
                suggested = analysis.suggested_domain or next(
                    (match["domain"] for match in retrieval.trace.get("other_domain_matches", [])), None
                )
                text = prompts.no_evidence_answer(
                    domain_label=domain.label,
                    suggested_domain_label=DOMAINS[suggested].label if suggested in DOMAINS else None,
                    has_near_misses=bool(retrieval.near_misses),
                    missing_regulations=retrieval.trace.get("missing_regulations"),
                )
                answer_parts.append(text)
                yield ChatEvent("token", {"text": text})
            else:
                # -- generation --------------------------------------------------------------
                yield ChatEvent("status", {"stage": "generating", "message": "Menyusun jawaban"})
                mark = time.perf_counter()
                messages = prompts.build_answer_messages(
                    question=question,
                    analysis=analysis,
                    evidence=retrieval.evidence,
                    history=history,
                    summary=summary,
                    today=date.today(),
                )
                async for chunk in self.llm.stream_chat(messages, model=model):
                    if chunk.usage:
                        usage = chunk.usage
                    if chunk.content:
                        answer_parts.append(chunk.content)
                        yield ChatEvent("token", {"text": chunk.content})
                stage_ms["generation_ms"] = _ms(mark)

            # -- validation ------------------------------------------------------------------
            yield ChatEvent("status", {"stage": "validating", "message": "Memvalidasi rujukan"})
            raw_answer = "".join(answer_parts).strip()
            evidence = retrieval.evidence
            check = validate_answer(raw_answer, evidence, is_no_answer=not retrieval.is_sufficient)
            cited = set(check.cited_numbers)
            citations = [citation_payload(item, cited=item.number in cited) for item in evidence]
            warnings = list(check.warnings)
            if analysis.suggested_domain and retrieval.is_sufficient:
                warnings.append(
                    f"Pertanyaan ini mungkin lebih sesuai untuk domain {DOMAINS[analysis.suggested_domain].label}."
                )
            cost = self._cost(model, usage)
            latency = _ms(started)
            meta = {
                "domain": request.domain,
                "is_sufficient": retrieval.is_sufficient,
                "warnings": warnings,
                "unverified_references": check.unverified_references,
                "intent": analysis.intent,
                "temporal_mode": analysis.temporal_mode,
                "retrieval_query": analysis.retrieval_query,
                "near_misses": [candidate_payload(candidate) for candidate in retrieval.near_misses],
                "latency_ms": latency,
                "usage": usage.model_dump() if usage else None,
                "cost": cost,
            }
            await self._persist(
                conversation_id=conversation_id,
                assistant_id=assistant_id,
                log_id=log_id,
                user_id=user_id,
                question=question,
                answer=check.answer,
                citations=citations,
                meta=meta,
                status=status,
                model=model if retrieval.is_sufficient else None,
                analysis_dict=analysis.to_dict(),
                retrieval=retrieval,
                usage=usage,
                cost=cost,
                latency=latency,
                stage_ms=stage_ms,
                cited_numbers=check.cited_numbers,
                warnings=warnings,
                error=None,
            )
            yield ChatEvent(
                "done",
                {
                    "conversation_id": str(conversation_id),
                    "message_id": str(assistant_id),
                    "answer": check.answer,
                    "citations": citations,
                    "warnings": warnings,
                    "unverified_references": check.unverified_references,
                    "is_sufficient": retrieval.is_sufficient,
                    "near_misses": meta["near_misses"],
                    "model": model if retrieval.is_sufficient else None,
                    "usage": meta["usage"],
                    "cost": cost,
                    "latency_ms": latency,
                    "retrieval_log_id": str(log_id),
                },
            )
            self._maybe_summarize(conversation_id)
        except asyncio.CancelledError:
            # Client disconnected ("stop generating"): keep what was produced so far.
            partial = "".join(answer_parts).strip()
            task = asyncio.create_task(
                self._persist_failure(
                    conversation_id, assistant_id, log_id, user_id, question, partial,
                    "stopped", "Generation stopped by the user.", request.domain, model, analysis, retrieval,
                    _ms(started),
                )
            )
            self._background.add(task)
            task.add_done_callback(self._background.discard)
            raise
        except Exception as exc:
            logger.exception("rag_request_failed", extra={"conversation_id": str(conversation_id)})
            error = _describe(exc)
            await self._persist_failure(
                conversation_id, assistant_id, log_id, user_id, question, "".join(answer_parts).strip(),
                "error", error["message"], request.domain, model, analysis, retrieval, _ms(started),
            )
            yield ChatEvent("error", error)

    # -- persistence ---------------------------------------------------------------------

    async def _persist(
        self,
        *,
        conversation_id: uuid.UUID,
        assistant_id: uuid.UUID,
        log_id: uuid.UUID,
        user_id: uuid.UUID | None,
        question: str,
        answer: str,
        citations: list[dict[str, Any]],
        meta: dict[str, Any],
        status: str,
        model: str | None,
        analysis_dict: dict[str, Any],
        retrieval: RetrievalResult,
        usage: LlmUsage | None,
        cost: float | None,
        latency: float,
        stage_ms: dict[str, float],
        cited_numbers: list[int],
        warnings: list[str],
        error: str | None,
    ) -> None:
        number_to_chunk = {item.number: str(item.candidate.chunk_id) for item in retrieval.evidence}
        final_context = [
            {
                "number": item.number,
                "chunk_id": str(item.candidate.chunk_id),
                "document": item.candidate.document_number or item.candidate.title,
                "location": item.candidate.location,
                "tokens": item.candidate.token_count,
                "text": item.candidate.text if self.settings.log_retrieval_context else None,
            }
            for item in retrieval.evidence
        ]
        async with self.database.session() as session:
            conversation = await session.get(Conversation, conversation_id)
            assert conversation is not None
            session.add(
                RetrievalLog(
                    id=log_id,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    message_id=assistant_id,
                    domain=meta["domain"],
                    query=question,
                    retrieval_query=meta["retrieval_query"],
                    query_analysis=analysis_dict,
                    candidates=retrieval.trace.get("ranked", []),
                    final_context=final_context,
                    context_tokens=retrieval.context_tokens,
                    model=model,
                    embedding_model=retrieval.trace.get("embedding_model"),
                    reranker=retrieval.trace.get("rerank", {}).get("provider"),
                    latency_ms=latency,
                    stage_latency={**stage_ms, **retrieval.trace.get("timings", {})},
                    input_tokens=usage.prompt_tokens if usage else None,
                    output_tokens=usage.completion_tokens if usage else None,
                    estimated_cost=cost,
                    citation_count=len(cited_numbers),
                    cited_chunk_ids=[number_to_chunk[number] for number in cited_numbers if number in number_to_chunk],
                    warnings=warnings,
                    answer=answer,
                    is_sufficient=retrieval.is_sufficient,
                    status="success" if retrieval.is_sufficient else "no_evidence",
                    error=error,
                    created_at=utcnow(),
                )
            )
            await conversation_store.add_message(
                session,
                conversation=conversation,
                role="assistant",
                content=answer,
                citations=citations,
                meta={**meta, "trace": _compact_trace(retrieval.trace)},
                status=status,
                model=model,
                retrieval_log_id=log_id,
                message_id=assistant_id,
            )
            await session.commit()

    async def _persist_failure(
        self,
        conversation_id: uuid.UUID,
        assistant_id: uuid.UUID,
        log_id: uuid.UUID,
        user_id: uuid.UUID | None,
        question: str,
        partial: str,
        status: str,
        message: str,
        domain: str,
        model: str,
        analysis,  # type: ignore[no-untyped-def]
        retrieval: RetrievalResult | None,
        latency: float,
    ) -> None:
        try:
            async with self.database.session() as session:
                conversation = await session.get(Conversation, conversation_id)
                if conversation is None:
                    return
                session.add(
                    RetrievalLog(
                        id=log_id,
                        user_id=user_id,
                        conversation_id=conversation_id,
                        message_id=assistant_id,
                        domain=domain,
                        query=question,
                        retrieval_query=analysis.retrieval_query if analysis else None,
                        query_analysis=analysis.to_dict() if analysis else {},
                        candidates=retrieval.trace.get("ranked", []) if retrieval else [],
                        final_context=[],
                        model=model,
                        latency_ms=latency,
                        answer=partial or None,
                        is_sufficient=retrieval.is_sufficient if retrieval else None,
                        status="error" if status == "error" else "stopped",
                        error=message,
                        created_at=utcnow(),
                    )
                )
                citations = (
                    [citation_payload(item, cited=False) for item in retrieval.evidence] if retrieval else []
                )
                await conversation_store.add_message(
                    session,
                    conversation=conversation,
                    role="assistant",
                    content=partial,
                    citations=citations,
                    meta={"error": message, "domain": domain},
                    status=status,
                    model=model,
                    retrieval_log_id=log_id,
                    message_id=assistant_id,
                )
                await session.commit()
        except Exception:
            logger.exception("persist_failure_failed", extra={"conversation_id": str(conversation_id)})

    def _maybe_summarize(self, conversation_id: uuid.UUID) -> None:
        async def run() -> None:
            try:
                async with self.database.session() as session:
                    conversation = await session.get(Conversation, conversation_id)
                    if conversation is None:
                        return
                    rows = await conversation_store.messages_for(session, conversation_id)
                    if not self.memory.needs_summary(len(rows), conversation.summarized_message_count):
                        return
                    conversation.summary = await self.memory.summarize(rows, conversation.summary)
                    conversation.summarized_message_count = max(
                        0, len(rows) - self.settings.memory_recent_messages
                    )
                    await session.commit()
            except Exception:
                logger.warning("background_summary_failed", exc_info=True)

        task = asyncio.create_task(run())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    def _cost(self, model: str, usage: LlmUsage | None) -> float | None:
        if usage is None:
            return None
        if usage.cost is not None:
            return round(usage.cost, 6)
        pricing = self.settings.llm_pricing.get(model)
        if not pricing:
            return None
        cost = (usage.prompt_tokens or 0) / 1_000_000 * pricing.get("input", 0.0)
        cost += (usage.completion_tokens or 0) / 1_000_000 * pricing.get("output", 0.0)
        return round(cost, 6)


def _describe(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, AppError):
        return exc.to_payload()
    if isinstance(exc, LlmError):
        return {
            "code": "llm_unavailable",
            "message": str(exc),
            "stage": "generation",
            "suggested_action": "Check OPENROUTER_API_KEY and the selected model, then retry.",
        }
    return {
        "code": "internal_error",
        "message": "The answer could not be generated because of an unexpected error.",
        "stage": "rag",
        "suggested_action": "Retry. If it persists, check the server logs (retrieval log id in the admin view).",
    }


def _compact_trace(trace: dict[str, Any]) -> dict[str, Any]:
    return {
        "timings": trace.get("timings"),
        "keyword_query": trace.get("keyword_query"),
        "rerank": trace.get("rerank"),
        "other_domain_matches": trace.get("other_domain_matches"),
    }


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)
