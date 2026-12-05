import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

# An SSE comment line: clients ignore it, proxies see bytes (Cloudflare closes a response that
# sends nothing for 100 s with HTTP 524).
SSE_KEEP_ALIVE = ": keep-alive\n\n"
_END_OF_STREAM = object()


def format_sse(
    *,
    event: str,
    data: dict[str, Any],
    event_id: str | None = None,
) -> str:
    lines: list[str] = []
    if event_id:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    payload = json.dumps(data, ensure_ascii=False, default=str)
    for line in payload.splitlines() or ["{}"]:
        lines.append(f"data: {line}")
    lines.append("")
    return "\n".join(lines) + "\n"


async def with_keep_alive(source: AsyncIterator[str], interval_seconds: float) -> AsyncIterator[str]:
    """``source`` with ``SSE_KEEP_ALIVE`` after every ``interval_seconds`` of silence.

    ``source`` runs in its own task (it inherits the request's context, so its log lines keep the
    request id) and is cancelled when the client goes away, as it would be without this wrapper.
    """
    queue: asyncio.Queue[object] = asyncio.Queue()

    async def produce() -> None:
        try:
            async for item in source:
                queue.put_nowait(item)
        finally:
            queue.put_nowait(_END_OF_STREAM)

    producer = asyncio.create_task(produce())
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                yield SSE_KEEP_ALIVE
                continue
            if item is _END_OF_STREAM:
                break
            yield str(item)
        await producer
    finally:
        producer.cancel()
