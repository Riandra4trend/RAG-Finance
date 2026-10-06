from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from backend.api.dependencies import get_container
from backend.auth.dependencies import CurrentUser, get_current_user
from backend.core.container import Container
from backend.core.errors import AppError
from backend.domains import DOMAINS
from backend.rag.service import ChatInput
from backend.schemas.api import ChatRequest, ChatResponse
from backend.security.rate_limit import rate_limiter
from backend.utils.sse import format_sse

router = APIRouter(prefix="/chat", tags=["chat"])


async def _prepare(body: ChatRequest, request: Request, user: CurrentUser, container: Container) -> ChatInput:
    if not body.message and not body.regenerate:
        raise AppError("Please enter a question.", code="empty_message", status_code=422)
    if body.domain is not None and body.domain not in DOMAINS:  # None: the server picks the domain
        raise AppError(f"Unknown knowledge domain '{body.domain}'.", code="invalid_domain", status_code=422)
    await container.rag.resolve_model(body.model)
    identity = str(user.id) if user.id else (request.client.host if request.client else "anonymous")
    rate_limiter.check(f"chat:{identity}", limit=container.settings.rate_limit_chat_per_minute)
    return ChatInput(
        message=body.message,
        domain=body.domain,
        conversation_id=body.conversation_id,
        model=body.model,
        regenerate=body.regenerate,
        sources=body.sources,
        document_types=body.document_types,
        statuses=body.statuses,
    )


@router.post("/stream")
async def chat_stream(
    body: ChatRequest,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> StreamingResponse:
    """Server-Sent Events: conversation, status, domain, analysis, sources, [answer_mode], token*, done | error.

    ``domain`` ({requested, used, reason}) names the domain searched: the one requested, or
    without a request the one the question's words point to (a follow-up keeps its
    conversation's domain); ``reason`` is one of retrieval.service.DOMAIN_REASONS.

    ``answer_mode`` ({mode: hybrid | general | no_answer, reason: insufficient_evidence |
    evidence_not_relevant | partial_evidence}) tells the client to discard the text streamed so
    far; the text of that mode follows. A hybrid answer may be announced only by ``done``
    (``done.answer_mode`` is always the final mode, ``done.answer`` the final text).
    """
    chat_input = await _prepare(body, request, user, container)

    async def events() -> AsyncIterator[str]:
        try:
            async for event in container.rag.stream(chat_input, user_id=user.id):
                yield format_sse(event=event.event, data=event.data)
        except AppError as exc:
            yield format_sse(event="error", data=exc.to_payload())

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@router.post("", response_model=ChatResponse)
async def chat(
    body: ChatRequest,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    container: Container = Depends(get_container),
) -> ChatResponse:
    """Non-streaming variant (same pipeline, returns the final validated answer)."""
    chat_input = await _prepare(body, request, user, container)
    async for event in container.rag.stream(chat_input, user_id=user.id):
        if event.event == "error":
            raise AppError(
                event.data.get("message", "The answer could not be generated."),
                code=event.data.get("code", "rag_failed"),
                status_code=502,
                stage=event.data.get("stage"),
                suggested_action=event.data.get("suggested_action"),
            )
        if event.event == "done":
            return ChatResponse(**event.data)
    raise AppError("The answer stream ended unexpectedly.", code="rag_incomplete", status_code=502)
