import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy import delete

from backend.api.dependencies import get_container
from backend.auth.dependencies import CurrentUser, get_current_user
from backend.core import error_codes as codes
from backend.core import messages as messages_text
from backend.core.container import Container
from backend.core.errors import AppError, NotFoundError
from backend.db.models import Conversation, Message, utcnow
from backend.domains import DOMAINS
from backend.schemas.api import (
    ConversationCreate,
    ConversationOut,
    ConversationSummaryOut,
    ConversationUpdate,
    FeedbackRequest,
    MessageOut,
)
from backend.services import conversations as store

router = APIRouter(tags=["conversations"])


def _summary(conversation: Conversation, count: int) -> ConversationSummaryOut:
    return ConversationSummaryOut(
        id=conversation.id,
        title=conversation.title,
        domain=conversation.domain,
        message_count=count,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
    )


@router.get("/conversations", response_model=list[ConversationSummaryOut])
async def list_conversations(
    user: CurrentUser = Depends(get_current_user), container: Container = Depends(get_container)
) -> list[ConversationSummaryOut]:
    async with container.database.session() as session:
        rows = await store.list_conversations(session, user_id=user.id)
    return [_summary(conversation, count) for conversation, count in rows]


@router.post("/conversations", response_model=ConversationSummaryOut, status_code=201)
async def create_conversation(
    body: ConversationCreate,
    user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> ConversationSummaryOut:
    if body.domain not in DOMAINS:
        raise AppError(
            messages_text.UNKNOWN_DOMAIN.format(domain=body.domain), code=codes.INVALID_DOMAIN, status_code=422
        )
    async with container.database.session() as session:
        conversation = await store.create_conversation(
            session, user_id=user.id, domain=body.domain, title=body.title
        )
        await session.commit()
    return _summary(conversation, 0)


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
async def get_conversation(
    conversation_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> ConversationOut:
    async with container.database.session() as session:
        conversation = await store.get_conversation(session, conversation_id, user_id=user.id)
        messages = await store.messages_for(session, conversation_id)
    return ConversationOut(
        id=conversation.id,
        title=conversation.title,
        domain=conversation.domain,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        messages=[MessageOut.model_validate(message) for message in messages],
    )


@router.patch("/conversations/{conversation_id}", response_model=ConversationSummaryOut)
async def update_conversation(
    conversation_id: uuid.UUID,
    body: ConversationUpdate,
    user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> ConversationSummaryOut:
    async with container.database.session() as session:
        conversation = await store.get_conversation(session, conversation_id, user_id=user.id)
        if body.title is not None:
            conversation.title = body.title.strip()
        if body.domain is not None:
            if body.domain not in DOMAINS:
                raise AppError(
                    messages_text.UNKNOWN_DOMAIN.format(domain=body.domain), code=codes.INVALID_DOMAIN, status_code=422
                )
            conversation.domain = body.domain
        conversation.updated_at = utcnow()
        count = len(await store.messages_for(session, conversation_id))
        await session.commit()
    return _summary(conversation, count)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> Response:
    async with container.database.session() as session:
        conversation = await store.get_conversation(session, conversation_id, user_id=user.id)
        await session.execute(delete(Conversation).where(Conversation.id == conversation.id))
        await session.commit()
    return Response(status_code=204)


@router.post("/messages/{message_id}/feedback", response_model=MessageOut)
async def message_feedback(
    message_id: uuid.UUID,
    body: FeedbackRequest,
    user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> MessageOut:
    async with container.database.session() as session:
        message = await session.get(Message, message_id)
        if message is None or message.role != "assistant":
            raise NotFoundError(messages_text.MESSAGE_NOT_FOUND)
        await store.get_conversation(session, message.conversation_id, user_id=user.id)
        message.feedback_rating = body.rating
        message.feedback_comment = body.comment
        message.feedback_at = utcnow()
        await session.commit()
        return MessageOut.model_validate(message)
