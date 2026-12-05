"""Checks an API key and lists the chat models a provider offers ("Test & load models")."""

import logging
from dataclasses import dataclass, field

import anthropic
import httpx

from backend.core import messages
from backend.llm import anthropic_chat
from backend.llm.providers import provider_spec, recommended_first

logger = logging.getLogger(__name__)

DISCOVERY_TIMEOUT_SECONDS = 20.0
# What the provider answered is logged up to this length, never returned to the browser.
DETAIL_LOG_CHARS = 500


@dataclass
class DiscoveryResult:
    ok: bool
    status: str  # ok | invalid_key | quota | error | unverified
    error: str | None = None
    models: list[str] = field(default_factory=list)
    recommended: frozenset[str] = frozenset()


def _failure(status: int | None, detail: str) -> DiscoveryResult:
    if status in {401, 403}:
        return DiscoveryResult(False, "invalid_key", messages.DISCOVERY_KEY_REJECTED)
    if status == 429:
        return DiscoveryResult(False, "quota", messages.DISCOVERY_QUOTA)
    if status == 404:
        return DiscoveryResult(False, "unverified", messages.DISCOVERY_UNVERIFIED)
    logger.warning("llm_discovery_failed", extra={"status_code": status, "detail": detail[:DETAIL_LOG_CHARS]})
    return DiscoveryResult(False, "error", messages.DISCOVERY_HTTP_ERROR.format(status=status))


async def discover_models(
    provider: str, api_key: str | None, base_url: str | None, *, transport: httpx.AsyncBaseTransport | None = None
) -> DiscoveryResult:
    spec = provider_spec(provider)
    base = (base_url or spec.default_base_url or "").rstrip("/")
    if not api_key:
        return DiscoveryResult(False, "invalid_key", messages.API_KEY_REQUIRED)
    if not base:
        return DiscoveryResult(False, "error", messages.BASE_URL_REQUIRED)
    try:
        if spec.protocol == "anthropic":
            client = anthropic_chat.client_for(
                api_key, base_url, read_timeout=DISCOVERY_TIMEOUT_SECONDS, request_timeout=DISCOVERY_TIMEOUT_SECONDS
            )
            names = await anthropic_chat.list_models(client)
        else:
            async with httpx.AsyncClient(timeout=DISCOVERY_TIMEOUT_SECONDS, transport=transport) as client:
                response = await client.get(f"{base}/models", headers={"Authorization": f"Bearer {api_key}"})
            if response.status_code == 400 and "API_KEY_INVALID" in response.text:
                return _failure(401, "")
            if response.status_code >= 400:
                return _failure(response.status_code, response.text)
            payload = response.json()
            items = (payload.get("data") or payload.get("models") or []) if isinstance(payload, dict) else []
            names = [
                str(item.get("id") or item.get("name") or "").removeprefix("models/")
                for item in items
                if isinstance(item, dict)
            ]
    except anthropic.APIStatusError as exc:
        return _failure(exc.status_code, str(exc))
    except (anthropic.APIError, httpx.HTTPError, ValueError) as exc:
        logger.warning(
            "llm_discovery_failed",
            extra={"provider": provider, "error": type(exc).__name__, "detail": str(exc)[:DETAIL_LOG_CHARS]},
        )
        return DiscoveryResult(
            False, "error", messages.LLM_UNREACHABLE.format(provider=spec.label, error_type=type(exc).__name__)
        )
    names = [name for name in names if name]
    models = recommended_first(names, spec) or sorted(set(names))
    return DiscoveryResult(True, "ok", None, models, frozenset(spec.recommended_models))
