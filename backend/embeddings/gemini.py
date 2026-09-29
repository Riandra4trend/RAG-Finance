"""Google Gemini embeddings through the native ``batchEmbedContents`` API.

Gemini's OpenAI-compatible layer embeds one text per call and has no way to request a
dimension, so the native API is used: up to 100 texts per request, vectors truncated to
``EMBEDDING_DIMENSION`` (Matryoshka), and queries embedded differently from documents
with the formats Google recommends (a task type for ``gemini-embedding-001``, a task
prompt for later models).

Quotas count every *text* of a batch as one request. Requests are paced by a shared
``EmbeddingRateLimiter``; an HTTP 429 pauses every worker for Google's ``retryDelay``
(with jitter) and is retried for up to ``max_rate_limit_wait_seconds``. A per-day quota
stops document embedding with ``EmbeddingQuotaExhausted`` until the reset at midnight
Pacific (or sleeps until then with ``daily_quota_action="wait"``). Queries never wait
longer than ``query_max_wait_seconds``.
"""

import asyncio
import json
import logging
import math
import random
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import httpx

from backend.embeddings.base import Embedder, EmbeddingError, EmbeddingQuotaExhausted
from backend.embeddings.rate_limit import EmbeddingRateLimiter, next_daily_reset
from backend.ingestion.text import estimate_tokens

logger = logging.getLogger(__name__)

GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta"
MAX_BATCH_SIZE = 100
TRANSIENT_ATTEMPTS = 6
_RETRY_DELAY = re.compile(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"')
_RETRY_IN = re.compile(r"retry in (\d+(?:\.\d+)?)s", re.IGNORECASE)
_TRANSIENT_STATUSES = {408, 500, 502, 503, 504}


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class GeminiError:
    """A Gemini error response, parsed without truncation (the quota id comes last)."""

    status_code: int
    status: str | None
    message: str
    quota_ids: tuple[str, ...] = ()
    quota_metrics: tuple[str, ...] = ()
    quota_values: tuple[str, ...] = ()
    retry_after: float | None = None
    raw: object = None

    @property
    def is_daily_quota(self) -> bool:
        return any("PerDay" in quota_id for quota_id in self.quota_ids)

    def describe(self) -> str:
        parts: list[str] = []
        if self.status_code:
            parts.append(" ".join(filter(None, [f"HTTP {self.status_code}", self.status])))
        for quota_id, metric, value in zip(self.quota_ids, self.quota_metrics, self.quota_values):
            about = ", ".join(filter(None, [metric, f"limit {value}" if value else ""]))
            parts.append(f"quota {quota_id or 'unknown'}" + (f" ({about})" if about else ""))
        if self.retry_after is not None:
            parts.append(f"retry in {self.retry_after:g}s")
        if self.message:
            parts.append(self.message)
        return " | ".join(parts)

    def details(self) -> dict[str, Any]:
        return {
            "provider": "gemini",
            "status_code": self.status_code,
            "status": self.status,
            "quota_ids": list(self.quota_ids),
            "quota_metrics": list(self.quota_metrics),
            "quota_values": list(self.quota_values),
            "retry_after_seconds": self.retry_after,
            "provider_error": self.raw,
        }


def parse_gemini_error(status_code: int, body: str) -> GeminiError:
    """Read ``QuotaFailure`` violations and ``RetryInfo`` from a Gemini error body."""
    try:
        raw: object = json.loads(body)
    except ValueError:
        raw = body
    payload = raw[0] if isinstance(raw, list) and raw else raw  # Gemini sometimes wraps it in a list
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        error = {}
    quota_ids: list[str] = []
    quota_metrics: list[str] = []
    quota_values: list[str] = []
    retry_after: float | None = None
    for detail in error.get("details") or []:
        if not isinstance(detail, dict):
            continue
        kind = str(detail.get("@type") or "")
        if kind.endswith("QuotaFailure"):
            for violation in detail.get("violations") or []:
                if isinstance(violation, dict):
                    quota_ids.append(str(violation.get("quotaId") or ""))
                    quota_metrics.append(str(violation.get("quotaMetric") or ""))
                    quota_values.append(str(violation.get("quotaValue") or ""))
        elif kind.endswith("RetryInfo"):
            match = re.fullmatch(r"(\d+(?:\.\d+)?)s", str(detail.get("retryDelay") or ""))
            if match:
                retry_after = float(match.group(1))
    if retry_after is None and (match := _RETRY_DELAY.search(body) or _RETRY_IN.search(body)):
        retry_after = float(match.group(1))
    status = error.get("status")
    return GeminiError(
        status_code=status_code,
        status=str(status) if status else None,
        message=str(error.get("message") or body.strip()),
        quota_ids=tuple(quota_ids),
        quota_metrics=tuple(quota_metrics),
        quota_values=tuple(quota_values),
        retry_after=retry_after,
        raw=raw,
    )


class GeminiEmbedder(Embedder):
    provider = "gemini"

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        dimension: int,
        batch_size: int = 32,
        timeout_seconds: float = 60.0,
        base_url: str = GEMINI_API_URL,
        limiter: EmbeddingRateLimiter | None = None,
        max_rate_limit_wait_seconds: float = 900.0,
        daily_quota_action: Literal["stop", "wait"] = "stop",
        query_max_wait_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model.removeprefix("models/")
        self.dimension = dimension
        self.batch_size = max(1, min(batch_size, MAX_BATCH_SIZE))
        self.timeout_seconds = timeout_seconds
        self.base_url = base_url.rstrip("/")
        self.limiter = limiter
        self.max_rate_limit_wait_seconds = max_rate_limit_wait_seconds
        self.daily_quota_action = daily_quota_action
        self.query_max_wait_seconds = query_max_wait_seconds
        self._transport = transport
        self.uses_task_type = self.model == "gemini-embedding-001"
        if not self.uses_task_type:
            self.query_prefix = "task: search result | query: "
            self.document_prefix = "title: none | text: "

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors = await self._embed_task(
            [f"{self.document_prefix}{text}" for text in texts], "RETRIEVAL_DOCUMENT", interactive=False
        )
        self._validate(vectors, len(texts))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        vectors = await self._embed_task([f"{self.query_prefix}{text}"], "RETRIEVAL_QUERY", interactive=True)
        self._validate(vectors, 1)
        return vectors[0]

    def document_batches(self, texts: list[str]) -> list[list[str]]:
        batches: list[list[str]] = []
        start = 0
        for planned in self._plan_batches([f"{self.document_prefix}{text}" for text in texts]):
            batches.append(texts[start : start + len(planned)])
            start += len(planned)
        return batches

    def unavailable_until(self) -> datetime | None:
        limiter = self.limiter
        if limiter is not None and self.daily_quota_action == "stop" and limiter.is_blocked(_now()):
            return limiter.blocked_until
        return None

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        return await self._embed_task(texts, "RETRIEVAL_DOCUMENT", interactive=False)

    def _plan_batches(self, texts: list[str]) -> list[list[str]]:
        """Greedy split so that no single request exceeds what the quota accepts per minute."""
        limiter = self.limiter
        max_texts = self.batch_size
        max_tokens = math.inf
        if limiter is not None:
            max_texts = min(max_texts, limiter.requests_per_minute or max_texts)
            max_tokens = limiter.tokens_per_minute or math.inf
        batches: list[list[str]] = []
        batch: list[str] = []
        tokens = 0
        for text in texts:
            cost = estimate_tokens(text)
            if batch and (len(batch) >= max_texts or tokens + cost > max_tokens):
                batches.append(batch)
                batch, tokens = [], 0
            batch.append(text)
            tokens += cost
        if batch:
            batches.append(batch)
        return batches

    async def _embed_task(self, texts: list[str], task_type: str, *, interactive: bool) -> list[list[float]]:
        if not self.api_key:
            raise EmbeddingError(
                "No API key configured for the 'gemini' embedding provider.",
                suggested_action="Set GEMINI_API_KEY (or EMBEDDING_API_KEY).",
            )
        limiter = self.limiter
        if limiter is not None and limiter.is_blocked(_now()):
            assert limiter.blocked_until is not None
            if interactive or self.daily_quota_action == "stop":  # fail fast, no API call
                reset = limiter.blocked_until
                raise EmbeddingQuotaExhausted(
                    f"The Gemini embedding quota is exhausted until {reset:%Y-%m-%d %H:%M} UTC; no request was sent.",
                    details={"provider": "gemini", "retry_at": reset.isoformat()},
                    suggested_action=_quota_action(reset),
                )
            await self._sleep_until(limiter.blocked_until + timedelta(seconds=60))
        vectors: list[list[float]] = []
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout_seconds), transport=self._transport
        ) as client:
            for batch in self._plan_batches(texts):
                vectors.extend(await self._embed_batch(client, batch, task_type, interactive=interactive))
        return vectors

    async def _embed_batch(
        self, client: httpx.AsyncClient, batch: list[str], task_type: str, *, interactive: bool
    ) -> list[list[float]]:
        request: dict[str, object] = {"model": f"models/{self.model}", "outputDimensionality": self.dimension}
        if self.uses_task_type:
            request["taskType"] = task_type
        payload = {"requests": [{**request, "content": {"parts": [{"text": text}]}} for text in batch]}
        headers = {"x-goog-api-key": str(self.api_key)}
        url = f"{self.base_url}/models/{self.model}:batchEmbedContents"
        tokens = sum(estimate_tokens(text) for text in batch)
        limiter = self.limiter
        # Documents may wait max_rate_limit_wait_seconds on HTTP 429 (queueing in the limiter
        # does not count); a query waits at most query_max_wait_seconds in total.
        budget = self.query_max_wait_seconds if interactive else self.max_rate_limit_wait_seconds
        waited = 0.0
        transient = 0
        attempt = 0
        while True:
            attempt += 1
            if limiter is not None:
                if interactive:
                    remaining = limiter.cooldown_remaining()
                    if waited + remaining > budget:
                        raise EmbeddingQuotaExhausted(
                            f"The Gemini embedding quota is cooling down after HTTP 429 ({remaining:.0f}s left).",
                            details={"provider": "gemini", "retry_at": None, "cooldown_seconds": remaining},
                        )
                    if remaining > 0:
                        await asyncio.sleep(remaining)
                        waited += remaining
                    limiter.record(texts=len(batch), tokens=tokens)
                else:
                    await limiter.acquire(texts=len(batch), tokens=tokens)
            try:
                response = await client.post(url, json=payload, headers=headers)
            except httpx.HTTPError as exc:
                error = GeminiError(status_code=0, status=None, message=f"{type(exc).__name__}: {exc}")
            else:
                if response.status_code == 200:
                    return self._parse(response.json(), len(batch))
                if response.status_code in {401, 403} or "API_KEY_INVALID" in response.text:
                    raise EmbeddingError(
                        f"Gemini rejected the API key (HTTP {response.status_code}).",
                        suggested_action="Check GEMINI_API_KEY and that the Generative Language API is enabled.",
                    )
                error = parse_gemini_error(response.status_code, response.text)
                if response.status_code == 429:
                    if error.is_daily_quota:
                        reset = next_daily_reset(_now())
                        if limiter is not None:
                            limiter.block_until(reset)
                        if self.daily_quota_action == "wait" and not interactive:
                            logger.warning(
                                "gemini_daily_quota_wait",
                                extra={"quota_ids": list(error.quota_ids), "retry_at": reset.isoformat()},
                            )
                            await self._sleep_until(reset + timedelta(seconds=60))
                            continue
                        raise EmbeddingQuotaExhausted(
                            f"Gemini daily embedding quota exhausted (resets {reset:%Y-%m-%d %H:%M} UTC, "
                            f"midnight Pacific): {error.describe()}",
                            details={**error.details(), "retry_at": reset.isoformat()},
                            suggested_action=_quota_action(reset),
                        )
                    # Per-minute (or unidentified) quota: pause every worker, with jitter so
                    # they do not all retry in the same second.
                    wait = (error.retry_after if error.retry_after is not None else 60.0) + 1.0
                    wait += random.uniform(0, 2)
                    if limiter is not None:
                        limiter.cool_down(wait)
                    if waited + wait > budget:
                        if interactive:
                            message = f"Gemini asked to retry the query embedding in {wait:.0f}s (HTTP 429)"
                        else:
                            message = f"Gemini kept returning HTTP 429 for {waited:.0f}s"
                            if limiter is not None:  # stop the other workers too; the job ends cleanly
                                limiter.block_until(_now() + timedelta(seconds=self.max_rate_limit_wait_seconds))
                        raise EmbeddingQuotaExhausted(
                            f"{message}: {error.describe()}",
                            details={**error.details(), "retry_at": None},
                            suggested_action=(
                                "The Gemini embedding quota is exhausted. Documents stay pending: run Update "
                                "Vector DB later, lower EMBEDDING_REQUESTS_PER_MINUTE / "
                                "EMBEDDING_TOKENS_PER_MINUTE, or enable billing."
                            ),
                        )
                    logger.warning(
                        "gemini_embedding_retry",
                        extra={"attempt": attempt, "status_code": 429, "quota_ids": list(error.quota_ids),
                               "retry_after": error.retry_after, "waited": round(waited, 1)},
                    )
                    if limiter is None:
                        await asyncio.sleep(wait)
                    if limiter is None or not interactive:  # a query counts the cool-down when it sleeps it
                        waited += wait
                    continue
                if response.status_code not in _TRANSIENT_STATUSES:
                    raise EmbeddingError(
                        f"Gemini embedding request failed: {error.describe()}", details=error.details()
                    )
            # Network error, timeout or server error: short exponential back-off.
            transient += 1
            delay = min(20.0, 2**transient + random.uniform(0, 1))
            if transient >= TRANSIENT_ATTEMPTS or (interactive and waited + delay > budget):
                raise EmbeddingError(f"Gemini embedding request failed: {error.describe()}", details=error.details())
            logger.warning(
                "gemini_embedding_retry",
                extra={"attempt": attempt, "status_code": error.status_code, "quota_ids": list(error.quota_ids),
                       "retry_after": error.retry_after, "waited": round(waited, 1)},
            )
            await asyncio.sleep(delay)
            if interactive:
                waited += delay

    @staticmethod
    async def _sleep_until(when: datetime) -> None:
        # Short slices keep the wait responsive to clock changes (e.g. a suspended laptop).
        while (remaining := (when - _now()).total_seconds()) > 0:
            await asyncio.sleep(min(300.0, remaining))

    @staticmethod
    def _parse(payload: dict, expected: int) -> list[list[float]]:
        embeddings = payload.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != expected:
            raise EmbeddingError("Gemini response did not contain the expected 'embeddings' array.")
        vectors = []
        for item in embeddings:
            vector = list(map(float, item["values"]))
            # Truncated gemini-embedding-001 vectors are not normalised by the API.
            norm = math.sqrt(sum(value * value for value in vector)) or 1.0
            vectors.append([value / norm for value in vector])
        return vectors


def _quota_action(reset: datetime) -> str:
    return (
        f"The Gemini daily embedding quota resets at {reset:%Y-%m-%d %H:%M} UTC (midnight Pacific). Documents "
        "stay pending: run Update Vector DB after that time (or the CLI with --wait-for-quota), or enable billing."
    )
