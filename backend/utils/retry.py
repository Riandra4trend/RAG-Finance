import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


async def retry_async(
    operation: Callable[[], Awaitable[T]],
    *,
    attempts: int = 3,
    base_delay_seconds: float = 0.5,
    operation_name: str = "operation",
    non_retryable_exceptions: tuple[type[BaseException], ...] = (),
) -> T:
    last_error: BaseException | None = None

    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except non_retryable_exceptions:
            raise
        except Exception as exc:
            last_error = exc
            if attempt >= attempts:
                break

            delay = base_delay_seconds * (2 ** (attempt - 1))
            logger.warning(
                "retrying_operation",
                extra={
                    "operation": operation_name,
                    "attempt": attempt,
                    "attempts": attempts,
                    "delay_seconds": delay,
                    "error": str(exc),
                },
            )
            await asyncio.sleep(delay)

    if last_error is None:
        raise RuntimeError(f"{operation_name} failed without an exception")
    raise last_error
