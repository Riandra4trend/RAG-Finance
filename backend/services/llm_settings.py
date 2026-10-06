"""Settings > LLM providers & API keys: stored keys, model discovery and model preferences."""

import uuid
from typing import Any
from urllib.parse import urlparse

from backend.core.container import Container
from backend.core.errors import AppError, NotFoundError
from backend.db.models import LlmConnection, utcnow
from backend.llm.connections import (
    DEFAULT_MODEL_SETTING,
    FALLBACK_MODELS_SETTING,
    connection_rows,
    write_setting,
)
from backend.llm.crypto import decrypt_key, encrypt_key, key_cipher, key_hint
from backend.llm.discovery import discover_models
from backend.llm.providers import PROVIDERS
from backend.schemas.api import DiscoverRequest, LlmConnectionCreate, LlmConnectionUpdate, LlmPreferencesIn


def _provider(key: str) -> None:
    if key not in PROVIDERS:
        raise AppError(f"Unknown LLM provider '{key}'.", code="unknown_provider", status_code=422)


def _base_url(provider: str, base_url: str | None) -> str | None:
    value = (base_url or "").strip().rstrip("/") or None
    if value is None:
        if PROVIDERS[provider].base_url_required:
            raise AppError("Enter the base URL of this OpenAI-compatible API.", code="base_url_required", status_code=422)
        return None
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AppError("The base URL must start with http:// or https://.", code="invalid_base_url", status_code=422)
    return value


def _cipher(container: Container):  # noqa: ANN202
    cipher = key_cipher(container.settings)
    if cipher is None:
        raise AppError(
            "API keys cannot be stored because SECRET_KEY is not set.",
            code="key_storage_unavailable",
            status_code=409,
            suggested_action="Set SECRET_KEY in .env (python -c \"import secrets; print(secrets.token_urlsafe(48))\") "
            "and restart the backend.",
        )
    return cipher


def _connection_id(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise NotFoundError("LLM connection not found.") from exc


def connection_view(row: LlmConnection, *, decryptable: bool) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "source": "db",
        "read_only": False,
        "provider": row.provider,
        "label": row.label,
        "base_url": row.base_url,
        "key_hint": row.key_hint,
        "models": list(row.models or []),
        "enabled": row.enabled,
        "priority": row.priority,
        "status": row.status if decryptable else "undecryptable",
        "status_message": row.status_message
        if decryptable
        else "This key can no longer be decrypted (SECRET_KEY changed): enter it again.",
        "last_checked_at": row.last_checked_at,
    }


async def settings_view(container: Container) -> dict[str, Any]:
    cipher = key_cipher(container.settings)
    connections = [
        connection_view(row, decryptable=decrypt_key(cipher, row.api_key_encrypted) is not None)
        for row in await connection_rows(container.database)
    ]
    catalog = await container.llm.catalog()
    return {
        "providers": [
            {
                "key": spec.key,
                "label": spec.label,
                "protocol": spec.protocol,
                "default_base_url": spec.default_base_url,
                "base_url_required": spec.base_url_required,
                "base_url_editable": spec.base_url_editable or spec.base_url_required,
                "recommended_models": list(spec.recommended_models),
                "key_url": spec.key_url,
            }
            for spec in PROVIDERS.values()
        ],
        "connections": connections,
        "default_model": catalog.default_model,
        "fallback_models": catalog.fallback_models,
        "model_options": catalog.options,
        "can_store_keys": cipher is not None,
    }


async def create_connection(container: Container, body: LlmConnectionCreate) -> dict[str, Any]:
    _provider(body.provider)
    cipher = _cipher(container)
    api_key = body.api_key.strip()
    if not api_key:
        raise AppError("Enter an API key.", code="api_key_required", status_code=422)
    row = LlmConnection(
        provider=body.provider,
        label=(body.label or "").strip() or None,
        base_url=_base_url(body.provider, body.base_url),
        api_key_encrypted=encrypt_key(cipher, api_key),
        key_hint=key_hint(api_key),
        models=body.models,
        enabled=body.enabled,
        priority=body.priority,
        status="unverified",
    )
    async with container.database.session() as session:
        session.add(row)
        await session.commit()
        await session.refresh(row)
    container.llm.invalidate()
    return connection_view(row, decryptable=True)


async def update_connection(container: Container, connection_id: str, body: LlmConnectionUpdate) -> dict[str, Any]:
    row_id = _connection_id(connection_id)
    fields = body.model_fields_set
    async with container.database.session() as session:
        row = await session.get(LlmConnection, row_id)
        if row is None:
            raise NotFoundError("LLM connection not found.")
        if "label" in fields:
            row.label = (body.label or "").strip() or None
        if "base_url" in fields:
            row.base_url = _base_url(row.provider, body.base_url)
        if "models" in fields and body.models is not None:
            row.models = body.models
        if "enabled" in fields and body.enabled is not None:
            row.enabled = body.enabled
        if "priority" in fields and body.priority is not None:
            row.priority = body.priority
        api_key = (body.api_key or "").strip()
        if api_key:
            row.api_key_encrypted = encrypt_key(_cipher(container), api_key)
            row.key_hint = key_hint(api_key)
            row.status, row.status_message, row.last_checked_at = "unverified", None, None
        await session.commit()
        await session.refresh(row)
    container.llm.invalidate()
    cipher = key_cipher(container.settings)
    return connection_view(row, decryptable=decrypt_key(cipher, row.api_key_encrypted) is not None)


async def delete_connection(container: Container, connection_id: str) -> None:
    row_id = _connection_id(connection_id)
    async with container.database.session() as session:
        row = await session.get(LlmConnection, row_id)
        if row is None:
            raise NotFoundError("LLM connection not found.")
        await session.delete(row)
        await session.commit()
    container.llm.invalidate()


async def discover(container: Container, body: DiscoverRequest) -> dict[str, Any]:
    _provider(body.provider)
    api_key = (body.api_key or "").strip() or None
    base_url = body.base_url
    row: LlmConnection | None = None
    if body.connection_id:
        async with container.database.session() as session:
            row = await session.get(LlmConnection, _connection_id(body.connection_id))
        if row is None:
            raise NotFoundError("LLM connection not found.")
        if api_key is None:
            api_key = decrypt_key(key_cipher(container.settings), row.api_key_encrypted)
            if api_key is None:
                return {"ok": False, "status": "undecryptable", "models": [],
                        "error": "The stored key can no longer be decrypted: enter it again."}
        base_url = base_url if "base_url" in body.model_fields_set else row.base_url
    result = await discover_models(body.provider, api_key, _base_url(body.provider, base_url))
    if row is not None and result.status != "unverified":
        async with container.database.session() as session:
            stored = await session.get(LlmConnection, row.id)
            if stored is not None:
                stored.status, stored.status_message, stored.last_checked_at = result.status, result.error, utcnow()
                await session.commit()
    return {
        "ok": result.ok,
        "status": result.status,
        "error": result.error,
        "models": [{"id": model, "recommended": model in result.recommended} for model in result.models],
    }


async def set_preferences(container: Container, body: LlmPreferencesIn) -> dict[str, Any]:
    catalog = await container.llm.catalog()
    unknown = [model for model in [body.default_model, *body.fallback_models] if model and model not in catalog.endpoints]
    if unknown:
        raise AppError(
            f"These models are not available: {', '.join(unknown)}.",
            code="model_not_available",
            status_code=422,
            suggested_action="Pick models of a provider that has an API key with those models enabled.",
        )
    await write_setting(container.database, DEFAULT_MODEL_SETTING, body.default_model)
    await write_setting(container.database, FALLBACK_MODELS_SETTING, list(dict.fromkeys(body.fallback_models)))
    container.llm.invalidate()
    return await settings_view(container)
