import logging
import time
from collections.abc import AsyncIterator
from http import HTTPStatus

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from backend.api.dependencies import get_container
from backend.auth.dependencies import CurrentUser, get_current_user
from backend.core import error_codes as codes
from backend.core import messages
from backend.core.container import Container
from backend.core.error_mapping import map_exception, with_request_id
from backend.core.errors import AppError
from backend.domains import DOMAINS
from backend.logging.context import get_request_id
from backend.rag.service import CHAT_EVENT_DONE, CHAT_EVENT_ERROR, ChatInput
from backend.schemas.api import ChatRequest, ChatResponse
from backend.security.rate_limit import rate_limiter
from backend.utils.sse import format_sse, with_keep_alive

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])

SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no"}
# A model that stalls before its first token, then a fallback, can be silent for over a minute.
SSE_KEEP_ALIVE_SECONDS = 15.0
STREAM_COMPLETED = "completed"
STREAM_FAILED = "failed"
STREAM_CANCELLED = "cancelled"


async def _prepare(body: ChatRequest, request: Request, user: CurrentUser, container: Container) -> ChatInput:
    if not body.message and not body.regenerate:
        raise AppError(messages.EMPTY_MESSAGE, code=codes.EMPTY_MESSAGE, status_code=HTTPStatus.UNPROCESSABLE_ENTITY)
    if body.domain is not None and body.domain not in DOMAINS:  # None: the server picks the domain
        raise AppError(
            messages.UNKNOWN_DOMAIN.format(domain=body.domain),
            code=codes.INVALID_DOMAIN,
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
        )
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

    ``error`` ({code, message, stage?, suggested_action?, request_id}) ends the stream; it never
    carries an exception's or a provider's own text. A ``: keep-alive`` comment line follows every
    SSE_KEEP_ALIVE_SECONDS of silence.
    """
    chat_input = await _prepare(body, request, user, container)

    async def events() -> AsyncIterator[str]:
        started = time.perf_counter()
        status, error_code, answer_mode = STREAM_CANCELLED, None, None
        try:
            async for event in container.rag.stream(chat_input, user_id=user.id, is_admin=user.is_admin):
                if event.event == CHAT_EVENT_ERROR:
                    error_code = event.data.get("code")
                elif event.event == CHAT_EVENT_DONE:
                    answer_mode = event.data.get("answer_mode")
                yield format_sse(event=event.event, data=event.data)
            status = STREAM_FAILED if error_code else STREAM_COMPLETED
        except Exception as exc:  # the response has started: an error event, never a cut-off stream
            mapped = map_exception(exc, is_admin=user.is_admin)
            status, error_code = STREAM_FAILED, mapped.code
            if mapped.expected:
                logger.warning("chat_stream_rejected", extra={"code": mapped.code})
            else:
                logger.exception("chat_stream_failed", extra={"code": mapped.code})
            yield format_sse(event=CHAT_EVENT_ERROR, data=with_request_id(mapped.payload, get_request_id()))
        finally:
            logger.info(
                "chat_stream_completed",
                extra={
                    "status": status,
                    "error_code": error_code,
                    "answer_mode": answer_mode,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )

    return StreamingResponse(
        with_keep_alive(events(), SSE_KEEP_ALIVE_SECONDS), media_type="text/event-stream", headers=SSE_HEADERS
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
    async for event in container.rag.stream(chat_input, user_id=user.id, is_admin=user.is_admin):
        if event.event == CHAT_EVENT_ERROR:
            raise AppError(
                event.data.get("message") or messages.ANSWER_FAILED,
                code=event.data.get("code") or codes.INTERNAL_ERROR,
                status_code=event.status_code or HTTPStatus.BAD_GATEWAY,
                stage=event.data.get("stage"),
                suggested_action=event.data.get("suggested_action"),
            )
        if event.event == CHAT_EVENT_DONE:
            return ChatResponse(**event.data)
    raise AppError(messages.ANSWER_STREAM_ENDED, code=codes.RAG_INCOMPLETE, status_code=HTTPStatus.BAD_GATEWAY)
