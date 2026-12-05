"""Conversation and message persistence (scoped to the owning user)."""

import uuid
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import messages as messages_text
from backend.core.errors import NotFoundError
from backend.db.models import Conversation, Message, utcnow


def conversation_title(message: str) -> str:
    normalized = " ".join(message.split())
    return normalized if len(normalized) <= 60 else normalized[:59].rstrip() + "…"


async def get_conversation(
    session: AsyncSession, conversation_id: uuid.UUID, *, user_id: uuid.UUID | None
) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None or conversation.user_id != user_id:
        raise NotFoundError(messages_text.CONVERSATION_NOT_FOUND)
    return conversation


async def list_conversations(
    session: AsyncSession, *, user_id: uuid.UUID | None, limit: int = 100
) -> list[tuple[Conversation, int]]:
    counts = (
        select(Message.conversation_id, func.count(Message.id).label("count"))
        .group_by(Message.conversation_id)
        .subquery()
    )
    statement = (
        select(Conversation, func.coalesce(counts.c.count, 0))
        .outerjoin(counts, counts.c.conversation_id == Conversation.id)
        .where(Conversation.user_id.is_(None) if user_id is None else Conversation.user_id == user_id)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    )
    return [(conversation, int(count)) for conversation, count in (await session.execute(statement)).all()]


async def create_conversation(
    session: AsyncSession, *, user_id: uuid.UUID | None, domain: str, title: str | None = None
) -> Conversation:
    conversation = Conversation(user_id=user_id, domain=domain, title=title or "New chat")
    session.add(conversation)
    await session.flush()
    return conversation


async def messages_for(session: AsyncSession, conversation_id: uuid.UUID) -> list[Message]:
    rows = await session.execute(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
    )
    return list(rows.scalars())


async def add_message(
    session: AsyncSession,
    *,
    conversation: Conversation,
    role: str,
    content: str,
    citations: list[dict[str, Any]] | None = None,
    meta: dict[str, Any] | None = None,
    status: str = "complete",
    model: str | None = None,
    retrieval_log_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
) -> Message:
    message = Message(
        id=message_id or uuid.uuid4(),
        conversation_id=conversation.id,
        role=role,
        content=content,
        citations=citations or [],
        meta=meta or {},
        status=status,
        model=model,
        retrieval_log_id=retrieval_log_id,
        created_at=utcnow(),
    )
    session.add(message)
    conversation.updated_at = utcnow()
    return message


async def delete_last_assistant(session: AsyncSession, conversation_id: uuid.UUID) -> Message | None:
    """For regeneration: drop the latest assistant message; return the user message it answered."""
    messages = await messages_for(session, conversation_id)
    if not messages:
        return None
    last = messages[-1]
    if last.role == "assistant":
        await session.execute(delete(Message).where(Message.id == last.id))
        messages = messages[:-1]
    return next((message for message in reversed(messages) if message.role == "user"), None)
