"""Conversation memory with bounded token use.

The model never receives the whole conversation. It gets:

    rolling summary of older turns + the most recent turns + current question + evidence

Old turns are summarised (LLM, or an extractive fallback) once the unsummarised part
grows beyond ``MEMORY_SUMMARIZE_AFTER_MESSAGES``. Citation markers are stripped from
earlier answers because their numbers referred to earlier evidence, earlier no-answer
turns are replaced by a neutral placeholder, and the server's "Jawaban umum" notice is
removed from earlier general and hybrid answers (a model that sees it copies it).
"""

import logging
import re

from backend.config.settings import Settings
from backend.db.models import Message
from backend.ingestion.text import truncate_to_tokens
from backend.llm.openrouter import OpenRouterClient
from backend.models.llm import ChatMessage
from backend.rag.prompts import CONDENSE_PROMPT, NO_EVIDENCE_ANSWER, SUMMARY_PROMPT

logger = logging.getLogger(__name__)
_MARKER = re.compile(r"\s?\[\d{1,3}(?:\s*[,;–-]\s*\d{1,3})*\]")
# The notice blockquote a general answer starts with (prompts.general_answer_notice).
_LEADING_NOTICE = re.compile(r"\A(?:[ \t]*>[^\n]*(?:\n|\Z))+\s*")
# Replaces no-answer turns in the prompt history: repeating the refusal text primes the
# model to refuse the next question too.
NO_ANSWER_PLACEHOLDER = "(Pertanyaan sebelumnya belum terjawab: sumber resmi yang terindeks tidak memadai.)"


class ConversationMemory:
    def __init__(self, settings: Settings, client: OpenRouterClient) -> None:
        self.settings = settings
        self.client = client

    def history_messages(self, messages: list[Message]) -> list[ChatMessage]:
        usable = [message for message in messages if message.status == "complete" and message.content]
        recent = usable[-self.settings.memory_recent_messages :]
        history: list[ChatMessage] = []
        for message in recent:
            content = message.content
            if message.role == "assistant":
                # The text prefix only identifies older messages saved without an answer_mode:
                # a grounded answer may open with that sentence and then cite what the sources cover.
                meta = message.meta or {}
                mode = meta.get("answer_mode")
                no_answer = mode == "no_answer" or (mode is None and content.startswith(NO_EVIDENCE_ANSWER))
                if mode in ("general", "hybrid"):
                    content = _without_notice(content, meta.get("notice"), blockquote=mode == "general")
                content = NO_ANSWER_PLACEHOLDER if no_answer else _MARKER.sub("", content)
            history.append(
                ChatMessage(
                    role="assistant" if message.role == "assistant" else "user",
                    content=truncate_to_tokens(content, self.settings.memory_max_message_tokens),
                )
            )
        return history

    def needs_summary(self, message_count: int, summarized_count: int) -> bool:
        if self.settings.memory_summary_mode == "off":
            return False
        unsummarized = message_count - summarized_count - self.settings.memory_recent_messages
        return unsummarized >= self.settings.memory_summarize_after_messages

    async def summarize(self, messages: list[Message], previous_summary: str | None) -> str:
        older = messages[: max(0, len(messages) - self.settings.memory_recent_messages)]
        if not older:
            return previous_summary or ""
        if self.settings.memory_summary_mode == "llm" and self.client.is_configured:
            transcript = "\n".join(
                f"{message.role.upper()}: {truncate_to_tokens(_MARKER.sub('', message.content), 300)}"
                for message in older
            )
            prompt = (f"Previous summary:\n{previous_summary}\n\n" if previous_summary else "") + transcript
            try:
                response = await self.client.complete_chat(
                    [ChatMessage(role="system", content=SUMMARY_PROMPT), ChatMessage(role="user", content=prompt)],
                    max_tokens=300,
                    temperature=0.0,
                )
                return response.content.strip()
            except Exception:
                logger.warning("conversation_summary_failed", exc_info=True)
        questions = [message.content for message in older if message.role == "user"][-8:]
        return "Topik sebelumnya: " + " | ".join(truncate_to_tokens(question, 40) for question in questions)

    async def condense(self, question: str, history: list[ChatMessage]) -> str | None:
        """Standalone retrieval query for a context-dependent follow-up question."""
        if not history:
            return None
        if self.client.is_configured:
            transcript = "\n".join(f"{message.role}: {truncate_to_tokens(message.content, 200)}" for message in history[-4:])
            try:
                response = await self.client.complete_chat(
                    [
                        ChatMessage(role="system", content=CONDENSE_PROMPT),
                        ChatMessage(role="user", content=f"Conversation:\n{transcript}\n\nLatest message: {question}"),
                    ],
                    max_tokens=120,
                    temperature=0.0,
                )
                rewritten = response.content.strip().strip('"')
                if 3 <= len(rewritten) <= 500:
                    return rewritten
            except Exception:
                logger.warning("query_condense_failed", exc_info=True)
        return self.fallback_rewrite(question, history)

    def fallback_rewrite(self, question: str, history: list[ChatMessage]) -> str | None:
        """Deterministic follow-up rewrite (no LLM): the question with the previous user question as
        context. Used when the LLM rewrite fails, and while the query planner rewrites instead."""
        previous = next((message.content for message in reversed(history) if message.role == "user"), None)
        return f"{question} (konteks: {truncate_to_tokens(previous, 60)})" if previous else None


def _without_notice(content: str, notice: object, *, blockquote: bool) -> str:
    """An answer without the server's notice at its start: the notice stored with the message, or
    (``blockquote``: a general answer saved before the notice was stored) its leading blockquote."""
    if isinstance(notice, str) and notice and content.startswith(notice):
        return content[len(notice) :].lstrip()
    return _LEADING_NOTICE.sub("", content, count=1) if blockquote else content
