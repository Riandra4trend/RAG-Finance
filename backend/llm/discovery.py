"""Checks an API key and lists the chat models a provider offers ("Test & load models")."""

import logging
from dataclasses import dataclass, field

import anthropic
import httpx

from backend.llm import anthropic_chat
from backend.llm.providers import provider_spec, recommended_first

logger = logging.getLogger(__name__)

DISCOVERY_TIMEOUT_SECONDS = 20.0


@dataclass
class DiscoveryResult:
    ok: bool
    status: str  # ok | invalid_key | quota | error | unverified
    error: str | None = None
    models: list[str] = field(default_factory=list)
    recommended: frozenset[str] = frozenset()


def _failure(status: int | None, detail: str) -> DiscoveryResult:
    if status in {401, 403}:
        return DiscoveryResult(False, "invalid_key", "The provider rejected this API key.")
    if status == 429:
        return DiscoveryResult(False, "quota", "The provider reports that this key is out of quota or rate limited.")
    if status == 404:
        return DiscoveryResult(
            False, "unverified", "This API does not list its models: type the model ids you want to use."
        )
    return DiscoveryResult(False, "error", detail)


async def discover_models(
    provider: str, api_key: str | None, base_url: str | None, *, transport: httpx.AsyncBaseTransport | None = None
) -> DiscoveryResult:
    spec = provider_spec(provider)
    base = (base_url or spec.default_base_url or "").rstrip("/")
    if not api_key:
        return DiscoveryResult(False, "invalid_key", "Enter an API key.")
    if not base:
        return DiscoveryResult(False, "error", "Enter the base URL of this OpenAI-compatible API.")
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
                return _failure(response.status_code, f"HTTP {response.status_code}: {response.text[:200]}")
            payload = response.json()
            items = (payload.get("data") or payload.get("models") or []) if isinstance(payload, dict) else []
            names = [
                str(item.get("id") or item.get("name") or "").removeprefix("models/")
                for item in items
                if isinstance(item, dict)
            ]
    except anthropic.APIStatusError as exc:
        return _failure(exc.status_code, str(exc)[:200])
    except (anthropic.APIError, httpx.HTTPError, ValueError) as exc:
        logger.info("llm_discovery_failed", extra={"provider": provider, "error": type(exc).__name__})
        return DiscoveryResult(False, "error", f"Could not reach {spec.label}: {type(exc).__name__}")
    names = [name for name in names if name]
    models = recommended_first(names, spec) or sorted(set(names))
    return DiscoveryResult(True, "ok", None, models, frozenset(spec.recommended_models))
