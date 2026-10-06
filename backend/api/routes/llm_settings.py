"""Settings > LLM providers & API keys (admin only). API keys are write-only."""

from fastapi import APIRouter, Depends, Response

from backend.api.dependencies import get_container
from backend.auth.dependencies import CurrentUser, require_admin
from backend.core.container import Container
from backend.schemas.api import (
    DiscoverRequest,
    DiscoverResultOut,
    LlmConnectionCreate,
    LlmConnectionOut,
    LlmConnectionUpdate,
    LlmPreferencesIn,
    LlmSettingsOut,
)
from backend.services import llm_settings

router = APIRouter(prefix="/settings/llm", tags=["settings"])


@router.get("", response_model=LlmSettingsOut)
async def get_llm_settings(
    _user: CurrentUser = Depends(require_admin), container: Container = Depends(get_container)
) -> LlmSettingsOut:
    return LlmSettingsOut.model_validate(await llm_settings.settings_view(container))


@router.post("/connections", response_model=LlmConnectionOut, status_code=201)
async def create_connection(
    body: LlmConnectionCreate,
    _user: CurrentUser = Depends(require_admin),
    container: Container = Depends(get_container),
) -> LlmConnectionOut:
    return LlmConnectionOut.model_validate(await llm_settings.create_connection(container, body))


@router.patch("/connections/{connection_id}", response_model=LlmConnectionOut)
async def update_connection(
    connection_id: str,
    body: LlmConnectionUpdate,
    _user: CurrentUser = Depends(require_admin),
    container: Container = Depends(get_container),
) -> LlmConnectionOut:
    return LlmConnectionOut.model_validate(await llm_settings.update_connection(container, connection_id, body))


@router.delete("/connections/{connection_id}", status_code=204)
async def delete_connection(
    connection_id: str,
    _user: CurrentUser = Depends(require_admin),
    container: Container = Depends(get_container),
) -> Response:
    await llm_settings.delete_connection(container, connection_id)
    return Response(status_code=204)


@router.post("/discover", response_model=DiscoverResultOut)
async def discover_models(
    body: DiscoverRequest,
    _user: CurrentUser = Depends(require_admin),
    container: Container = Depends(get_container),
) -> DiscoverResultOut:
    return DiscoverResultOut.model_validate(await llm_settings.discover(container, body))


@router.put("/preferences", response_model=LlmSettingsOut)
async def set_preferences(
    body: LlmPreferencesIn,
    _user: CurrentUser = Depends(require_admin),
    container: Container = Depends(get_container),
) -> LlmSettingsOut:
    return LlmSettingsOut.model_validate(await llm_settings.set_preferences(container, body))
