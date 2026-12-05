"""RAG orchestration for chat.

    conversation + memory → follow-up detection (→ follow-up rewrite)
    → query plan + domain routing + hybrid retrieval → [no evidence: deterministic no-answer, no LLM call]
    → prompt (system rules + evidence) → streamed generation
    → citation validation → persist message + retrieval log

A request without a domain is routed by the retrieval service (``retrieve_question``); a
question in a conversation keeps its conversation's domain unless the user picks one or its
own words point to another domain. The domain used is announced by a ``domain`` event
({requested, used, reason}) and stored on the conversation. With QUERY_PLANNER_MODE auto /
always the retrieval service may make one cheap LLM call to plan the question
(``planner_complete_for``; always for a follow-up in auto); that plan's standalone question
then replaces the separate follow-up rewrite call (``memory.condense``). A planner model that
fails pauses the planner for a while (PLANNER_COOLDOWN_SECONDS).

LLM calls per question: usually two (the planner, when it is called, and the answer). A cited
answer that only refuses although the rules asked for a general-knowledge section gets one
more call (the separate general answer), and a general answer whose stream breaks off is
retried once on the next fallback model: at most four in the rarest case.

Every answer has an answer mode: ``grounded`` (cited from the evidence), ``no_answer``
(the evidence is insufficient, or the model only says it does not answer the question),
``general`` or ``hybrid``. The last two need ``GENERAL_KNOWLEDGE_FALLBACK=true``:

* ``general``: no evidence answers the question, so a general-knowledge answer is labelled
  as unverified by a server notice - one LLM call with a separate prompt (naming related
  indexed regulations, never as evidence), or, with ANSWER_HYBRID_MODE, the cited answer
  itself when it cites nothing and answers in its general-knowledge section;
* ``hybrid`` (ANSWER_HYBRID_MODE): the answer cites the evidence for the parts it supports
  and covers the rest in a final "Pengetahuan umum (belum diverifikasi)" section.

With ANSWER_RELEVANCE_TAG the model first names the evidence that answers the question in a
line the server removes (citations.RelevanceFilter), so general and hybrid answers are
announced before their text. A switch of mode is announced by an ``answer_mode`` event:
the client discards the text streamed so far and the replacement text follows as ``token``
events; ``done.answer_mode`` is the final word.

Every step is streamed to the client as a typed event, and every request writes a
``retrieval_logs`` row (query, rewrite, candidates with scores, final context, model,
latency, tokens, cost, citations, warnings) for observability and debugging.
"""

import asyncio
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from dataclasses import replace as dc_replace
from datetime import date
from typing import Any, Literal

from backend.config.settings import Settings
from backend.core import error_codes as codes
from backend.core import messages as messages_text
from backend.core.error_mapping import MappedError, map_exception, with_request_id
from backend.core.errors import AppError, NotFoundError
from backend.db.models import Conversation, RetrievalLog, utcnow
from backend.db.session import Database
from backend.domains import DOMAINS, get_domain
from backend.ingestion import status as st
from backend.ingestion.legal_metadata import RegulationRef
from backend.llm.connections import ModelOption
from backend.llm.exceptions import LlmError, UnknownModelError
from backend.llm.openrouter import OpenRouterClient
from backend.llm.providers import split_model_id
from backend.logging.context import get_request_id
from backend.logging.redaction import redact_text
from backend.models.llm import ChatMessage, LlmUsage
from backend.rag import prompts
from backend.rag.citations import (
    CitationCheck,
    Relevance,
    RelevanceFilter,
    candidate_payload,
    citation_payload,
    drop_refusal,
    validate_answer,
    validate_general_answer,
)
from backend.rag.memory import ConversationMemory
from backend.retrieval.planner import PlannerComplete, PlannerMode
from backend.retrieval.query_understanding import QueryAnalysis, analyze_query, domain_scores
from backend.retrieval.service import REASON_CONVERSATION, REASON_REQUESTED, RetrievalService, rank_domains
from backend.retrieval.types import Candidate, Evidence, RetrievalFilters, RetrievalResult
from backend.services import conversations as conversation_store

logger = logging.getLogger(__name__)

AnswerMode = Literal["grounded", "hybrid", "general", "no_answer"]
# retrieval_logs.status per answer mode (String(16) column; no migration needed).
LOG_STATUS: dict[str, str] = {
    "grounded": "success", "hybrid": "hybrid", "general": "general", "no_answer": "no_evidence",
}
# answer_mode reasons: why an answer is not (only) grounded.
REASON_INSUFFICIENT = "insufficient_evidence"  # no part of the question passed the evidence gate
REASON_NOT_RELEVANT = "evidence_not_relevant"  # the model found no evidence that answers the question
REASON_PARTIAL = "partial_evidence"  # the evidence answers only part of it (hybrid)
GENERAL_ANSWER_FAILED_WARNING = messages_text.GENERAL_ANSWER_FAILED_WARNING
CHAT_EVENT_ERROR = "error"
CHAT_EVENT_DONE = "done"
# The admin trace (retrieval_logs.error) keeps this much of a failure's own description.
ADMIN_TRACE_CHARS = 2000
# Output budget of the planner call (a JSON plan of at most a few parts).
PLANNER_MAX_TOKENS = 400
# Related regulations named to a general-knowledge answer (prompts.build_general_messages).
MAX_ANCHORS = 8
# Name hints of small, cheap chat models, cheapest first (the planner model when
# QUERY_PLANNER_MODEL is empty); matched against the words of a model name.
_CHEAP_MODEL_HINTS: tuple[tuple[str, ...], ...] = (("lite", "nano"), ("mini", "haiku", "small", "flash"))
_MODEL_NAME_SEPARATORS = re.compile(r"[-/.:_\s]+")
# After the planner model failed (quota, provider error, timeout) or another model answered in its
# place (the router's LLM_FALLBACK_MODELS), questions are planned heuristically for this long:
# the planner never spends the answer models' quota, nor adds its time limit to every question.
PLANNER_COOLDOWN_SECONDS = 300.0


@dataclass
class ChatInput:
    message: str
    # None = automatic (a follow-up keeps its conversation's domain).
    domain: str | None = None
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
    # An ``error`` event's HTTP status (the non-streaming route raises it); never sent to the client.
    status_code: int | None = None


@dataclass
class _Turn:
    """The conversation a question belongs to, opened before anything is streamed."""

    model: str | None
    conversation_id: uuid.UUID
    title: str
    domain: str
    question: str
    user_message_id: uuid.UUID | None
    history_rows: list[Any]
    summary: str | None
    requested_domain: str | None


@dataclass(frozen=True)
class AnswerPolicy:
    """How the answer to one question may be written (the settings, with a configured LLM)."""

    # GENERAL_KNOWLEDGE_FALLBACK: a labelled general answer instead of the no-answer.
    general_fallback: bool
    # + ANSWER_HYBRID_MODE: a cited answer covers the gaps in a labelled general-knowledge section.
    hybrid: bool
    # + ANSWER_RELEVANCE_TAG: the answer starts with a relevance line the server removes.
    relevance_tag: bool
    # ANSWER_PRACTICAL_TEMPLATE and a practical tax question (prompts.is_practical_tax_question).
    practical: bool


@dataclass
class _Generation:
    """What one streamed LLM call reported besides its text."""

    usage: LlmUsage | None = None
    model: str | None = None  # the model that answered, as the provider names it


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
        self._planner_paused_until = 0.0  # planner_paused
        if (settings.answer_hybrid_mode or settings.answer_relevance_tag) and not settings.general_knowledge_fallback:
            # Both only shape answers that may use general knowledge: say once why they do nothing.
            logger.info(
                "answer_policy_grounded_only",
                extra={"detail": "ANSWER_HYBRID_MODE and ANSWER_RELEVANCE_TAG apply only with "
                       "GENERAL_KNOWLEDGE_FALLBACK=true; gaps are answered as 'not in the sources'."},
            )

    async def resolve_model(self, requested: str | None) -> str | None:
        """The qualified id ("gemini:gemini-3.6-flash") of a configured model, or the default."""
        try:
            return await self.llm.resolve_model(requested)
        except UnknownModelError as exc:
            raise AppError(
                messages_text.MODEL_NOT_ENABLED.format(model=requested),
                code=codes.MODEL_NOT_ALLOWED,
                suggested_action=messages_text.MODEL_NOT_ENABLED_ACTION,
            ) from exc

    # -- query planner -----------------------------------------------------------------------

    def planner_complete_for(
        self, mode: PlannerMode, timings: dict[str, float] | None = None
    ) -> PlannerComplete | None:
        """The LLM call the retrieval service may make to plan a question: with QUERY_PLANNER_MODE
        auto / always and a configured LLM, else None (the heuristic plan only; also while the
        planner is paused, ``planner_paused``). ``timings`` receives the call's latency as
        ``planner_ms``."""
        if mode not in ("auto", "always") or not self.llm.is_configured or self.planner_paused():
            return None

        async def complete(messages: list[ChatMessage]) -> str:
            mark = time.perf_counter()
            try:
                return await self.complete_plan(messages)
            finally:
                if timings is not None:
                    timings["planner_ms"] = _ms(mark)

        return complete

    def planner_paused(self) -> bool:
        """Whether the planner model recently failed (PLANNER_COOLDOWN_SECONDS): questions are then
        planned heuristically, and a follow-up is rewritten by the separate rewrite call."""
        return time.monotonic() < self._planner_paused_until

    async def complete_plan(self, messages: list[ChatMessage]) -> str:
        """One planner completion (``PlannerComplete``): QUERY_PLANNER_MODEL, else the cheapest
        configured model, at temperature 0 with a small output budget and JSON only. Raises
        TimeoutError after QUERY_PLANNER_TIMEOUT_SECONDS (the planner then keeps its heuristic plan).

        A failed or timed-out call, or an answer from another model than the planner's (the router
        moved on to LLM_FALLBACK_MODELS, i.e. an answer model, after a 429 or 5xx), pauses the
        planner for PLANNER_COOLDOWN_SECONDS; while paused a call raises LlmError at once."""
        if self.planner_paused():
            raise LlmError(messages_text.LLM_PLANNER_PAUSED)
        model: str | None = None

        async def call() -> str:
            nonlocal model
            model = await self._planner_model()
            response = await self.llm.complete_chat(
                _json_only(messages), model=model, temperature=0.0, max_tokens=PLANNER_MAX_TOKENS
            )
            if model and response.model and await self._answered_by_another_model(model, response.model):
                self._pause_planner(f"answered by {response.model}")
            return response.content

        try:
            return await asyncio.wait_for(call(), timeout=self.settings.query_planner_timeout_seconds)
        except (TimeoutError, LlmError) as exc:
            self._pause_planner(type(exc).__name__)
            raise

    async def _answered_by_another_model(self, model: str, reported: str) -> bool:
        """Whether another configured model than ``model`` answered (the router fell back). A name
        that matches no configured model (a provider's dated version of the planner model) does not
        count."""
        if _same_model(model, reported):
            return False
        try:
            options = await self.llm.model_options()
        except Exception:  # no catalog: cannot tell
            logger.warning("llm_catalog_lookup_failed", exc_info=True)
            return False
        return any(_same_model(option.id, reported) for option in options if option.id != model)

    def _pause_planner(self, reason: str) -> None:
        self._planner_paused_until = time.monotonic() + PLANNER_COOLDOWN_SECONDS
        logger.warning("query_planner_paused", extra={"reason": reason[:200], "seconds": PLANNER_COOLDOWN_SECONDS})

    async def _planner_model(self) -> str | None:
        configured = self.settings.query_planner_model
        if configured:
            try:
                return await self.llm.resolve_model(configured)
            except UnknownModelError:
                logger.warning("query_planner_model_not_enabled", extra={"model": configured})
        return cheapest_model(await self.llm.model_options(), self.settings.llm_pricing)

    async def _fallback_after(self, model: str | None, failed: str | None) -> str | None:
        """The next LLM_FALLBACK_MODELS entry after the model that failed (``failed``: its name as
        the provider reported it; else the requested ``model``), or None."""
        try:
            catalog = await self.llm.catalog()
        except Exception:  # no catalog (a router without one, or its database is down)
            logger.warning("llm_catalog_lookup_failed", exc_info=True)
            return None
        order = list(dict.fromkeys(item for item in (model or catalog.default_model, *catalog.fallback_models) if item))
        position = next(
            (index for index, item in enumerate(order) if failed and _same_model(item, failed)), 0
        )
        return order[position + 1] if position + 1 < len(order) else None

    # -- prompts -------------------------------------------------------------------------------

    def policy(self, analysis: QueryAnalysis) -> AnswerPolicy:
        general_fallback = self.settings.general_knowledge_fallback and self.llm.is_configured
        hybrid = general_fallback and self.settings.answer_hybrid_mode
        return AnswerPolicy(
            general_fallback=general_fallback,
            hybrid=hybrid,
            relevance_tag=hybrid and self.settings.answer_relevance_tag,
            practical=self.settings.answer_practical_template and prompts.is_practical_tax_question(analysis),
        )

    def answer_messages(
        self,
        *,
        question: str,
        analysis: QueryAnalysis,
        retrieval: RetrievalResult,
        history: list[ChatMessage],
        summary: str | None,
        today: date,
    ) -> list[ChatMessage] | None:
        """The messages of the chat's first answer call for this retrieval: a cited answer when the
        evidence supports a part of the question, else a general-knowledge one (None: no LLM call)."""
        policy = self.policy(analysis)
        if _supports_answer(retrieval):
            return self._cited_messages(question, analysis, retrieval, history, summary, today, policy)
        if policy.general_fallback:
            return self._general_messages(question, analysis, retrieval, history, summary, today, policy)
        return None

    def _cited_messages(
        self,
        question: str,
        analysis: QueryAnalysis,
        retrieval: RetrievalResult,
        history: list[ChatMessage],
        summary: str | None,
        today: date,
        policy: AnswerPolicy,
    ) -> list[ChatMessage]:
        return prompts.build_answer_messages(
            question=question,
            analysis=analysis,
            evidence=retrieval.evidence,
            history=history,
            summary=summary,
            today=today,
            general_fallback=policy.general_fallback,
            hybrid=policy.hybrid,
            relevance_tag=policy.relevance_tag,
            practical=policy.practical,
            plan=retrieval.plan,
            gaps=retrieval.gaps,
        )

    def _general_messages(
        self,
        question: str,
        analysis: QueryAnalysis,
        retrieval: RetrievalResult,
        history: list[ChatMessage],
        summary: str | None,
        today: date,
        policy: AnswerPolicy,
    ) -> list[ChatMessage]:
        return prompts.build_general_messages(
            question=question,
            analysis=analysis,
            history=history,
            summary=summary,
            today=today,
            anchors=_anchors(retrieval),
            practical=policy.practical,
            plan=retrieval.plan,
        )

    async def _stream_text(
        self,
        messages: list[ChatMessage],
        model: str | None,
        generation: _Generation,
        tag: RelevanceFilter | None = None,
    ) -> AsyncIterator[tuple[str, bool]]:
        """The answer text as it streams, as (text, settled) pairs: with a relevance ``tag`` filter
        the relevance line is removed, and ``settled`` is true once - on the first pair after the
        line was parsed or the answer started without it (``tag.relevance``)."""
        async for chunk in self.llm.stream_chat(messages, model=model):
            generation.model = chunk.model or generation.model
            if chunk.usage:
                generation.usage = chunk.usage
            if not chunk.content:
                continue
            if tag is None:
                yield chunk.content, False
                continue
            undecided = not tag.decided
            text = tag.feed(chunk.content)
            if text or (undecided and tag.decided):
                yield text, undecided and tag.decided
        if tag is not None:
            undecided = not tag.decided
            text = tag.finish()
            if text or undecided:
                yield text, undecided

    async def _open_turn(self, request: ChatInput, user_id: uuid.UUID | None) -> _Turn:
        if request.domain is not None and request.domain not in DOMAINS:
            raise AppError(messages_text.UNKNOWN_DOMAIN.format(domain=request.domain), code=codes.INVALID_DOMAIN)
        model = await self.resolve_model(request.model)

        # -- conversation ------------------------------------------------------------------
        async with self.database.session() as session:
            if request.conversation_id:
                conversation = await conversation_store.get_conversation(
                    session, request.conversation_id, user_id=user_id
                )
            else:
                # Until retrieval settles the domain, a new chat is filed under the likely one.
                conversation = await conversation_store.create_conversation(
                    session, user_id=user_id,
                    domain=request.domain or _likely_domain(request.message, self.settings.domain_routing_margin),
                    title=conversation_store.conversation_title(request.message),
                )
            if request.domain:
                conversation.domain = request.domain
            question = request.message.strip()
            if request.regenerate:
                previous_user = await conversation_store.delete_last_assistant(session, conversation.id)
                if previous_user is None:
                    raise NotFoundError(messages_text.NO_QUESTION_TO_REGENERATE)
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
            conversation_domain = conversation.domain
            # A question in a conversation stays in its domain unless the user picks one or its own
            # words point to another domain (a new topic in the same chat is routed like a new chat).
            requested_domain = request.domain or _kept_domain(
                question, conversation.domain if history_rows else None, self.settings.domain_routing_margin
            )
            await session.commit()
        return _Turn(
            model=model, conversation_id=conversation_id, title=conversation_title, domain=conversation_domain,
            question=question, user_message_id=user_message_id, history_rows=history_rows, summary=summary,
            requested_domain=requested_domain,
        )

    async def stream(
        self, request: ChatInput, *, user_id: uuid.UUID | None, is_admin: bool = False
    ) -> AsyncIterator[ChatEvent]:
        """The chat events of one question.

        Request errors (AppError: an unknown domain or model, another user's conversation) raise
        before the first event, so a caller can answer them with their HTTP status. Any other
        failure ends the stream with an ``error`` event: a fixed code and message (never the
        exception's or the provider's text; no Settings or API-key hint unless ``is_admin``) and
        the request id. The cause goes to the log and the admin trace (retrieval_logs.error)."""
        started = time.perf_counter()
        stage_ms: dict[str, float] = {}
        try:
            turn = await self._open_turn(request, user_id)
        except AppError:
            raise
        except Exception as exc:  # the database is down, ...: an error event, never a cut-off stream
            logger.exception("rag_request_failed", extra={"stage": "conversation"})
            yield _error_event(map_exception(exc, is_admin=is_admin))
            return
        model, question, conversation_id = turn.model, turn.question, turn.conversation_id
        conversation_title, conversation_domain = turn.title, turn.domain
        user_message_id, history_rows, summary = turn.user_message_id, turn.history_rows, turn.summary
        requested_domain = turn.requested_domain

        assistant_id = uuid.uuid4()
        log_id = uuid.uuid4()
        domain_used = conversation_domain
        yield ChatEvent(
            "conversation",
            {
                "conversation_id": str(conversation_id),
                "title": conversation_title,
                "user_message_id": str(user_message_id) if user_message_id else None,
                "assistant_message_id": str(assistant_id),
                "domain": conversation_domain,
                "model": split_model_id(model)[1] if model else None,
            },
        )

        answer_parts: list[str] = []  # the answer as the client has it (saved when a turn stops or fails)
        usage: LlmUsage | None = None
        answered_by: str | None = None  # the model that answered (LLM_FALLBACK_MODELS)
        retrieval: RetrievalResult | None = None
        analysis = None
        status = "complete"
        answer_mode: AnswerMode = "grounded"
        mode_reason: str | None = None
        try:
            # -- understanding ---------------------------------------------------------------
            yield ChatEvent("status", {"stage": "understanding", "message": messages_text.STATUS_UNDERSTANDING})
            mark = time.perf_counter()
            history = self.memory.history_messages(history_rows)
            planner_mode = self.settings.query_planner_mode
            planner_complete = self.planner_complete_for(planner_mode, stage_ms)
            rewritten: str | None = None
            rewrite_mode = self.settings.query_rewrite_mode
            # Follow-up detection does not depend on the domain (the domain's analysis comes with retrieval).
            followup = bool(history) and analyze_query(question, domain=conversation_domain, has_history=True).is_followup
            if history and (rewrite_mode == "always" or (rewrite_mode == "followup" and followup)):
                # The LLM planner rewrites a follow-up in its own call (QueryPlan.standalone_question), so
                # no separate rewrite call: the deterministic rewrite stands in when the planner fails.
                if planner_complete is not None:
                    condensed = self.memory.fallback_rewrite(question, history)
                else:
                    condensed = await self.memory.condense(question, history)
                if condensed and condensed != question:
                    rewritten = condensed
            stage_ms["understanding_ms"] = _ms(mark)

            # -- query plan + domain routing + retrieval ---------------------------------------
            yield ChatEvent("status", {"stage": "retrieving", "message": messages_text.STATUS_RETRIEVING})
            mark = time.perf_counter()
            retrieval = await self.retrieval.retrieve_question(
                question,
                requested_domain=requested_domain,
                filters=RetrievalFilters(
                    sources=request.sources, document_types=request.document_types, statuses=request.statuses
                ),
                history=history,
                planner_complete=planner_complete,
                planner_mode=planner_mode,
                rewritten_question=rewritten,
            )
            stage_ms["retrieval_ms"] = _ms(mark)
            domain_used = retrieval.domain_used or requested_domain or conversation_domain
            domain_reason = retrieval.domain_reason or REASON_REQUESTED
            if domain_reason == REASON_REQUESTED and request.domain is None:
                domain_reason = REASON_CONVERSATION
            domain = get_domain(domain_used)
            analysis = retrieval.analysis or analyze_query(question, domain=domain_used, has_history=bool(history))
            yield ChatEvent("domain", {"requested": request.domain, "used": domain_used, "reason": domain_reason})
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
            evidence_payload = [citation_payload(item, cited=False) for item in retrieval.evidence]
            yield ChatEvent(
                "sources",
                {
                    "sources": evidence_payload,
                    "is_sufficient": retrieval.is_sufficient,
                    "near_misses": [candidate_payload(candidate) for candidate in retrieval.near_misses],
                },
            )

            suggested = analysis.suggested_domain or next(
                (match["domain"] for match in retrieval.trace.get("other_domain_matches", [])), None
            )
            suggested_label = DOMAINS[suggested].label if suggested in DOMAINS else None
            missing_regulations = retrieval.trace.get("missing_regulations")
            evidence = retrieval.evidence
            policy = self.policy(analysis)
            supported = _supports_answer(retrieval)
            check: CitationCheck | None = None
            notice: str | None = None  # the server's "Jawaban umum" notice of a general answer
            llm_used = False
            extra_warnings: list[str] = []
            today = date.today()

            def general_notice() -> str:
                return prompts.general_answer_notice(
                    domain_label=domain.label,
                    suggested_domain_label=suggested_label,
                    missing_regulations=missing_regulations,
                )

            if supported:
                # -- cited generation: grounded, hybrid, or a general answer on the same stream ----
                yield ChatEvent("status", {"stage": "generating", "message": messages_text.STATUS_GENERATING})
                mark = time.perf_counter()
                messages = self._cited_messages(question, analysis, retrieval, history, summary, today, policy)
                tag = RelevanceFilter() if policy.relevance_tag else None
                generation = _Generation()
                announced: AnswerMode = "grounded"
                model_parts: list[str] = []
                async for text, settled in self._stream_text(messages, model, generation, tag):
                    if settled and tag is not None:
                        # The relevance line announces a general or hybrid answer before its text.
                        announced, mode_reason = _announced_mode(tag.relevance, evidence)
                        if announced != "grounded":
                            answer_mode = announced  # also how a stopped or failed partial answer is saved
                            yield ChatEvent("answer_mode", {"mode": announced, "reason": mode_reason})
                        if announced == "general":
                            notice = general_notice()
                            answer_parts[:] = [notice, "\n\n"]
                            yield ChatEvent("token", {"text": notice + "\n\n"})
                    if text:
                        model_parts.append(text)
                        answer_parts.append(text)
                        yield ChatEvent("token", {"text": text})
                usage, answered_by = generation.usage, generation.model
                stage_ms["generation_ms"] = _ms(mark)
                llm_used = True
                model_text = "".join(model_parts).strip()
                check = validate_answer(model_text, evidence)
                if announced == "general":
                    # The model named no evidence that answers: its text is the general answer.
                    general_check = _as_general(model_text, notice or general_notice())
                    answer_mode = "general" if general_check else "no_answer"
                    check = general_check or check
                else:
                    answer_mode, mode_reason = _answer_mode(check, hybrid=policy.hybrid)
                    if answer_mode == "general":
                        # Nothing cited, the general-knowledge section answers: label it and send it again.
                        notice = general_notice()
                        check = _as_general(model_text, notice) or check
                    if answer_mode == "general" or (answer_mode == "no_answer" and not policy.general_fallback):
                        # The text changes (a notice, or the refusal stays the answer): announce and resend it.
                        yield ChatEvent("answer_mode", {"mode": answer_mode, "reason": mode_reason})
                        answer_parts[:] = [check.answer]
                        yield ChatEvent("token", {"text": check.answer})
            else:
                answer_mode, mode_reason = "no_answer", REASON_INSUFFICIENT

            if answer_mode == "no_answer" and policy.general_fallback:
                # -- general-knowledge answer (GENERAL_KNOWLEDGE_FALLBACK=true) -------------------
                answer_mode = "general"  # also how a stopped or failed partial answer is saved
                yield ChatEvent("answer_mode", {"mode": "general", "reason": mode_reason})
                yield ChatEvent("status", {"stage": "generating", "message": messages_text.STATUS_GENERATING_GENERAL})
                mark = time.perf_counter()
                notice = general_notice()
                messages = self._general_messages(question, analysis, retrieval, history, summary, today, policy)
                generation = _Generation()
                general_parts: list[str] = []
                attempt_model, retried = model, False
                while True:
                    answer_parts[:] = [notice, "\n\n"]
                    yield ChatEvent("token", {"text": notice + "\n\n"})
                    general_parts.clear()
                    try:
                        async for text, _ in self._stream_text(messages, attempt_model, generation):
                            general_parts.append(text)
                            answer_parts.append(text)
                            yield ChatEvent("token", {"text": text})
                        break
                    except LlmError:
                        if not general_parts:
                            logger.warning("general_answer_failed", exc_info=True)
                            break
                        # The stream broke off mid-answer: once more on the next fallback model.
                        fallback = None if retried else await self._fallback_after(attempt_model, generation.model)
                        if fallback is None:
                            raise  # a partly streamed answer fails like any other generation error
                        logger.warning("general_answer_retried", extra={"fallback": fallback}, exc_info=True)
                        attempt_model, retried, generation.model = fallback, True, None
                        # The client discards the broken text; the notice and the new answer follow.
                        yield ChatEvent("answer_mode", {"mode": "general", "reason": mode_reason})
                usage = _add_usage(usage, generation.usage)
                answered_by = generation.model or answered_by
                stage_ms["general_generation_ms"] = _ms(mark)
                general_check = _as_general("".join(general_parts).strip(), notice)
                if general_check is not None:
                    check = general_check
                    llm_used = True
                else:
                    # Degrade to the no-answer: the model's refusal, or the deterministic text below.
                    answer_mode, notice = "no_answer", None
                    extra_warnings.append(GENERAL_ANSWER_FAILED_WARNING)
                    yield ChatEvent("answer_mode", {"mode": "no_answer", "reason": mode_reason})
                    answer_parts.clear()
                    if check is not None and check.answer:
                        answer_parts.append(check.answer)
                        yield ChatEvent("token", {"text": check.answer})

            if answer_mode == "no_answer" and (not supported or check is None or not check.answer):
                # -- deterministic no-answer (no LLM call) --------------------------------------
                text = prompts.no_evidence_answer(
                    domain_label=domain.label,
                    suggested_domain_label=suggested_label,
                    has_near_misses=bool(retrieval.near_misses),
                    missing_regulations=missing_regulations,
                )
                if not policy.general_fallback:
                    yield ChatEvent("answer_mode", {"mode": "no_answer", "reason": mode_reason})
                answer_parts[:] = [text]
                yield ChatEvent("token", {"text": text})
                check = validate_answer(text, [], is_no_answer=True)

            # -- validation ------------------------------------------------------------------
            yield ChatEvent("status", {"stage": "validating", "message": messages_text.STATUS_VALIDATING})
            assert check is not None
            near_misses = list(retrieval.near_misses)
            citations: list[dict[str, Any]] = []
            if answer_mode == "general":
                near_misses = _closest_sources(retrieval)
            else:
                cited = set(check.cited_numbers)
                citations = [citation_payload(item, cited=item.number in cited) for item in evidence]
            warnings = list(check.warnings) + extra_warnings
            # Only a domain kept as asked can be the wrong one: a routed question already went where its words point.
            kept_as_asked = domain_reason in (REASON_REQUESTED, REASON_CONVERSATION)
            if kept_as_asked and analysis.suggested_domain and retrieval.is_sufficient and answer_mode != "general":
                other_domain_label = DOMAINS[analysis.suggested_domain].label
                warnings.append(messages_text.OTHER_DOMAIN_WARNING.format(domain=other_domain_label))
            # The model name as the provider knows it ("gemini-3.6-flash"), also the LLM_PRICING key.
            model_used = split_model_id(answered_by or model)[1] if llm_used and (answered_by or model) else None
            cost = self._cost(model_used, usage) if model_used else None
            latency = _ms(started)
            meta = {
                "domain": domain_used,
                "domain_reason": domain_reason,
                "is_sufficient": retrieval.is_sufficient,
                "answer_mode": answer_mode,
                "answer_mode_reason": mode_reason,
                # The notice at the start of a general answer (conversation memory leaves it out).
                "notice": notice if answer_mode == "general" else None,
                "part_coverage": retrieval.part_coverage,
                "gaps": retrieval.gaps,
                "warnings": warnings,
                "unverified_references": check.unverified_references,
                "intent": analysis.intent,
                "temporal_mode": analysis.temporal_mode,
                "retrieval_query": analysis.retrieval_query,
                "near_misses": [candidate_payload(candidate) for candidate in near_misses],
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
                model=model_used,
                analysis_dict=analysis.to_dict(),
                retrieval=retrieval,
                usage=usage,
                cost=cost,
                latency=latency,
                stage_ms=stage_ms,
                cited_numbers=check.cited_numbers,
                warnings=warnings,
                error=None,
                answer_mode=answer_mode,
            )
            yield ChatEvent(
                CHAT_EVENT_DONE,
                {
                    "conversation_id": str(conversation_id),
                    "message_id": str(assistant_id),
                    "domain": domain_used,
                    "answer": check.answer,
                    "answer_mode": answer_mode,
                    "citations": citations,
                    "warnings": warnings,
                    "unverified_references": check.unverified_references,
                    "is_sufficient": retrieval.is_sufficient,
                    "near_misses": meta["near_misses"],
                    "model": model_used,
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
                    "stopped", messages_text.GENERATION_STOPPED, domain_used, model, analysis, retrieval,
                    _ms(started), answer_mode,
                )
            )
            self._background.add(task)
            task.add_done_callback(self._background.discard)
            raise
        except Exception as exc:
            mapped = map_exception(exc, is_admin=is_admin)
            logger.exception(
                "rag_request_failed",
                extra={"conversation_id": str(conversation_id), "code": mapped.code, "detail": _provider_detail(exc)},
            )
            await self._persist_failure(
                conversation_id, assistant_id, log_id, user_id, question, "".join(answer_parts).strip(),
                "error", mapped.message, domain_used, model, analysis, retrieval, _ms(started), answer_mode,
                detail=_admin_detail(exc),
            )
            yield _error_event(mapped)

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
        answer_mode: AnswerMode = "grounded",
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
                # older / current wording of amended articles (retrieval/amendments.py)
                "amendments": item.amendments,
            }
            for item in retrieval.evidence
        ]
        async with self.database.session() as session:
            conversation = await session.get(Conversation, conversation_id)
            assert conversation is not None
            conversation.domain = meta["domain"]  # the domain answered from; follow-ups stay there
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
                    status=LOG_STATUS[answer_mode],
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
        model: str | None,
        analysis: QueryAnalysis | None,
        retrieval: RetrievalResult | None,
        latency: float,
        answer_mode: AnswerMode = "grounded",
        *,
        detail: str | None = None,
    ) -> None:
        """Save a stopped or failed turn: ``message`` is what the user sees again with the message,
        ``detail`` (default ``message``) what the admin trace keeps."""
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
                        error=detail or message,
                        created_at=utcnow(),
                    )
                )
                meta: dict[str, Any] = {"error": message, "domain": domain, "answer_mode": answer_mode}
                citations: list[dict[str, Any]] = []
                if retrieval is not None and answer_mode == "general":  # cites nothing, as when completed
                    meta["near_misses"] = [candidate_payload(candidate) for candidate in _closest_sources(retrieval)]
                elif retrieval is not None:
                    citations = [citation_payload(item, cited=False) for item in retrieval.evidence]
                await conversation_store.add_message(
                    session,
                    conversation=conversation,
                    role="assistant",
                    content=partial,
                    citations=citations,
                    meta=meta,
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


def _closest_sources(retrieval: RetrievalResult) -> list[Any]:
    """Sources shown with a general answer: the evidence the model judged irrelevant, else the near misses."""
    if retrieval.is_sufficient:
        return sorted((item.candidate for item in retrieval.evidence), key=lambda c: c.score, reverse=True)[:3]
    return list(retrieval.near_misses)


def quota_free_mode(mode: PlannerMode) -> PlannerMode:
    """The planner mode without LLM planner calls (resource search, and debugging unless asked):
    auto / always plan heuristically, off and heuristic stay."""
    return "heuristic" if mode in ("auto", "always") else mode


def _supports_answer(retrieval: RetrievalResult) -> bool:
    """The evidence passed the gate for at least one part of the question (a cited answer is possible)."""
    return retrieval.is_sufficient and (not retrieval.part_coverage or any(retrieval.part_coverage.values()))


def _announced_mode(relevance: Relevance | None, evidence: list[Evidence]) -> tuple[AnswerMode, str | None]:
    """The mode a relevance line announces: general when it names no evidence number that exists,
    hybrid when it also names gaps, else grounded (also without a line)."""
    if relevance is None:
        return "grounded", None
    numbers = {item.number for item in evidence}
    if not any(number in numbers for number in relevance.evidence):
        return "general", REASON_NOT_RELEVANT
    if relevance.gaps:
        return "hybrid", REASON_PARTIAL
    return "grounded", None


def _answer_mode(check: CitationCheck, *, hybrid: bool) -> tuple[AnswerMode, str | None]:
    """The mode of a finished cited answer (``hybrid``: ANSWER_HYBRID_MODE is on): general when it
    cites nothing but answers in its general-knowledge section; no-answer when it only refuses;
    hybrid when it cites evidence and covers a gap (in that section, or a refusal next to its
    citations); else grounded."""
    has_section = bool(check.general_section.partition("\n")[2].strip())  # more than the heading
    if hybrid and not check.cited_numbers and has_section:
        return "general", REASON_NOT_RELEVANT
    if check.is_refusal:
        return "no_answer", REASON_NOT_RELEVANT
    if hybrid and check.cited_numbers and (has_section or check.mentions_refusal):
        return "hybrid", REASON_PARTIAL
    return "grounded", None


def _as_general(text: str, notice: str) -> CitationCheck | None:
    """A general-knowledge answer from the model's text (without a refusal sentence, which the
    notice replaces), behind the notice; None when no answer is left."""
    general = validate_general_answer(drop_refusal(text))
    if not general.answer.strip():
        return None
    return dc_replace(general, answer=f"{notice}\n\n{general.answer}")


def _anchors(retrieval: RetrievalResult) -> list[str]:
    """Regulations a general-knowledge answer may name (titles only, never evidence): those the
    query plan expects that the index holds in the domain searched, then the closest sources
    found; one line per regulation. A planned regulation the index does not hold (a guess of the
    LLM planner, or a glossary entry) is left out: the prompt presents anchors as indexed."""
    titles = {
        candidate.regulation_key: _title_line(candidate)
        for candidate in reversed([*retrieval.candidates, *retrieval.near_misses])
        if candidate.regulation_key
    }
    found = {key for entry in retrieval.trace.get("parts") or [] for key in (entry.get("planned") or {}).get("found", [])}
    lines: dict[str, str] = {}
    for part in retrieval.plan.parts if retrieval.plan else []:
        for key, article in part.regulations:
            if key not in titles and key not in found:
                continue
            label = titles.get(key) or _key_label(key)
            lines.setdefault(key, f"{label}, {article}" if article else label)
    for candidate in [*_closest_sources(retrieval), *retrieval.near_misses]:
        lines.setdefault(candidate.regulation_key or str(candidate.document_id), _title_line(candidate))
    return list(lines.values())[:MAX_ANCHORS]


def _title_line(candidate: Candidate) -> str:
    number, title = candidate.document_number, candidate.title
    line = f"{number}, {title}" if number and number not in title else title
    return f"{line} ({st.label(candidate.status)})" if candidate.is_historical else line


def _key_label(key: str) -> str:
    """ "UU:36:2008" → "UU 36 Tahun 2008" (a regulation key as legal_metadata builds it)."""
    doc_type, _, rest = key.partition(":")
    number, _, year = rest.rpartition(":")
    if not number:
        return key
    return RegulationRef(doc_type, number, int(year) if year.isdigit() else None).label


def cheapest_model(options: Sequence[ModelOption], pricing: dict[str, dict[str, float]]) -> str | None:
    """The qualified id of the cheapest-looking configured chat model: a "lite"/"nano" model, then a
    "mini"/"haiku"/"small"/"flash" one, then any; within a tier the lowest known LLM_PRICING price,
    then the catalog order. Hints are whole words of the name ("gpt-5-mini", not the "mini" in
    "gemini-3.6-pro")."""

    def rank(indexed: tuple[int, ModelOption]) -> tuple[int, float, int]:
        index, option = indexed
        words = set(_MODEL_NAME_SEPARATORS.split(option.model.lower()))
        tier = next(
            (level for level, hints in enumerate(_CHEAP_MODEL_HINTS) if words & set(hints)),
            len(_CHEAP_MODEL_HINTS),
        )
        price = pricing.get(option.model) or pricing.get(option.id)
        cost = price.get("input", 0.0) + price.get("output", 0.0) if price else float("inf")
        return tier, cost, index

    return min(enumerate(options), key=rank)[1].id if options else None


def _same_model(model_id: str, reported: str) -> bool:
    """Whether a qualified model id ("gemini:gemini-3.6-flash") is the model a provider reported
    ("gemini-3.6-flash", "models/gemini-3.6-flash", "deepseek/deepseek-v4-flash")."""
    name = split_model_id(model_id)[1]
    return reported in (model_id, name) or reported.rsplit("/", 1)[-1] == name.rsplit("/", 1)[-1]


def _json_only(messages: list[ChatMessage]) -> list[ChatMessage]:
    """The planner messages with the JSON-only instruction added to their system message."""
    if messages and messages[0].role == "system":
        first = ChatMessage(role="system", content=f"{messages[0].content}\n\n{prompts.PLANNER_JSON_ONLY}")
        return [first, *messages[1:]]
    return [ChatMessage(role="system", content=prompts.PLANNER_JSON_ONLY), *messages]


def _add_usage(first: LlmUsage | None, second: LlmUsage | None) -> LlmUsage | None:
    """Usage of two LLM calls in one request (grounded refusal + general answer)."""
    if first is None or second is None:
        return first or second

    def total(a: float | None, b: float | None) -> Any:
        return None if a is None and b is None else (a or 0) + (b or 0)

    return LlmUsage(
        prompt_tokens=total(first.prompt_tokens, second.prompt_tokens),
        completion_tokens=total(first.completion_tokens, second.completion_tokens),
        total_tokens=total(first.total_tokens, second.total_tokens),
        cost=total(first.cost, second.cost),
    )


def _error_event(mapped: MappedError) -> ChatEvent:
    payload = with_request_id(mapped.payload, get_request_id())
    return ChatEvent(CHAT_EVENT_ERROR, payload, status_code=mapped.status_code)


def _provider_detail(exc: BaseException) -> str | None:
    """What an LLM provider or the transport said (LlmError.detail), for the log line."""
    detail = getattr(exc, "detail", None)
    return str(detail)[:ADMIN_TRACE_CHARS] if detail else None


def _admin_detail(exc: BaseException) -> str:
    """A failure as the admin trace keeps it: the exception and what the provider said, redacted."""
    detail = _provider_detail(exc)
    text = f"{type(exc).__name__}: {exc}" + (f" | {detail}" if detail else "")
    return redact_text(text)[:ADMIN_TRACE_CHARS]


def _likely_domain(question: str, margin: int) -> str:
    """The domain a new conversation is filed under before retrieval settles it."""
    return rank_domains(domain_scores(question), margin=margin)[1][0]


def _kept_domain(question: str, conversation_domain: str | None, margin: int) -> str | None:
    """The conversation's domain for a question asked without one (retrieval then honours it like a
    requested one), or None when the question's own words decide another domain: it is routed
    by them. A follow-up ("bagaimana dengan sanksinya?") has no such words and stays."""
    if conversation_domain not in DOMAINS:
        return None
    decided = rank_domains(domain_scores(question), margin=margin)[0]
    return conversation_domain if decided in (None, conversation_domain) else None


def _compact_trace(trace: dict[str, Any]) -> dict[str, Any]:
    return {
        "timings": trace.get("timings"),
        "keyword_query": trace.get("keyword_query"),
        "rerank": trace.get("rerank"),
        "domain": trace.get("domain"),
        "other_domain_matches": trace.get("other_domain_matches"),
        "plan": _compact_plan(trace.get("plan")),
        "part_coverage": trace.get("part_coverage"),
        "amendments": [
            {key: entry[key] for key in ("regulation_key", "article", "trigger", "amending_key", "relation")}
            for entry in trace.get("amendments") or []
        ],
    }


def _compact_plan(plan: dict[str, Any] | None) -> dict[str, Any] | None:
    """The query plan as kept with a message: its source, parts and clarifying questions."""
    if not plan:
        return None
    return {
        "source": plan.get("source"),
        "fallback_reason": plan.get("fallback_reason"),
        "parts": [
            {"id": part.get("id"), "question": part.get("question"), "regulations": part.get("regulations")}
            for part in plan.get("parts") or []
        ],
        "clarify": plan.get("clarify") or [],
    }


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)
