"""The chat models the app can use: the API keys added in Settings (never keys from .env).

A ``Catalog`` maps every qualified model id ("gemini:gemini-3.6-flash") to the endpoints that
serve it - one per API key, in priority order - so a request can move to another key of the
same provider when one runs out of quota, and to the fallback models after that.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select, update

from backend.config.settings import Settings
from backend.db.models import AppSetting, LlmConnection, utcnow
from backend.db.session import Database
from backend.llm.crypto import decrypt_key, key_cipher
from backend.llm.providers import PROVIDERS, qualify, split_model_id

DEFAULT_MODEL_SETTING = "llm.default_model"
FALLBACK_MODELS_SETTING = "llm.fallback_models"


@dataclass(frozen=True)
class Endpoint:
    """One way to reach a provider: an API key and a base URL."""

    provider: str
    base_url: str
    api_key: str = field(repr=False)
    connection_id: str  # the llm_connections id
    label: str


@dataclass(frozen=True)
class ModelOption:
    id: str
    model: str
    provider: str
    provider_label: str


@dataclass
class Catalog:
    options: list[ModelOption] = field(default_factory=list)
    endpoints: dict[str, list[Endpoint]] = field(default_factory=dict)
    default_model: str | None = None
    fallback_models: list[str] = field(default_factory=list)

    def add(self, endpoint: Endpoint, models: list[str]) -> None:
        label = PROVIDERS[endpoint.provider].label
        for model in models:
            model_id = qualify(endpoint.provider, model)
            if model_id not in self.endpoints:
                self.endpoints[model_id] = []
                self.options.append(ModelOption(model_id, model, endpoint.provider, label))
            self.endpoints[model_id].append(endpoint)

    def resolve(self, model: str | None) -> str | None:
        """The qualified id of ``model`` (qualified, or a bare name of any configured provider)."""
        if not model:
            return self.default_model
        if model in self.endpoints:
            return model
        provider, name = split_model_id(model)
        if provider is None:
            default_provider = split_model_id(self.default_model)[0] if self.default_model else None
            matches = [option.id for option in self.options if option.model == name]
            preferred = [match for match in matches if split_model_id(match)[0] == default_provider]
            return (preferred or matches or [None])[0]
        return None

    def chain(self, model_id: str) -> list[tuple[Endpoint, str]]:
        """(endpoint, model name) attempts: every key of the model, then of each fallback model."""
        attempts: list[tuple[Endpoint, str]] = []
        for candidate in dict.fromkeys([model_id, *self.fallback_models]):
            name = split_model_id(candidate)[1]
            attempts.extend((endpoint, name) for endpoint in self.endpoints.get(candidate, []))
        return attempts


def endpoint_for(row: LlmConnection, api_key: str) -> Endpoint:
    spec = PROVIDERS[row.provider]
    return Endpoint(
        provider=row.provider,
        base_url=(row.base_url or spec.default_base_url or "").rstrip("/"),
        api_key=api_key,
        connection_id=str(row.id),
        label=row.label or spec.label,
    )


async def connection_rows(database: Database) -> list[LlmConnection]:
    async with database.session() as session:
        statement = select(LlmConnection).order_by(
            LlmConnection.provider, LlmConnection.priority, LlmConnection.created_at
        )
        return list((await session.execute(statement)).scalars())


async def read_setting(database: Database, key: str) -> object | None:
    async with database.session() as session:
        row = await session.get(AppSetting, key)
        return row.value.get("value") if row is not None else None


async def write_setting(database: Database, key: str, value: object) -> None:
    async with database.session() as session:
        row = await session.get(AppSetting, key)
        if row is None:
            session.add(AppSetting(key=key, value={"value": value}))
        else:
            row.value = {"value": value}
        await session.commit()


async def build_catalog(settings: Settings, database: Database | None) -> Catalog:
    catalog = Catalog()
    default_pref: object | None = None
    fallback_pref: object | None = None
    if database is not None:
        cipher = key_cipher(settings)
        for row in await connection_rows(database):
            if not row.enabled or not row.models or row.provider not in PROVIDERS:
                continue
            api_key = decrypt_key(cipher, row.api_key_encrypted)
            if api_key:
                catalog.add(endpoint_for(row, api_key), [str(model) for model in row.models])
        default_pref = await read_setting(database, DEFAULT_MODEL_SETTING)
        fallback_pref = await read_setting(database, FALLBACK_MODELS_SETTING)

    for candidate in (default_pref, catalog.options[0].id if catalog.options else None):
        if isinstance(candidate, str) and candidate in catalog.endpoints:
            catalog.default_model = candidate
            break
    fallbacks = [str(model) for model in fallback_pref] if isinstance(fallback_pref, list) else []
    catalog.fallback_models = [model for model in dict.fromkeys(fallbacks) if model in catalog.endpoints]
    return catalog


async def record_status(
    database: Database, connection_id: str, status: str, message: str | None, *, checked_at: datetime | None = None
) -> None:
    """Remember what a key last did (ok / invalid_key / quota / error) for the Settings page."""
    async with database.session() as session:
        await session.execute(
            update(LlmConnection)
            .where(LlmConnection.id == uuid.UUID(connection_id))
            .values(status=status, status_message=message, last_checked_at=checked_at or utcnow())
        )
        await session.commit()
