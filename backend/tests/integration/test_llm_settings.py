from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import select

from backend.db.models import LlmConnection
from backend.llm.crypto import decrypt_key, key_cipher
from backend.llm.discovery import DiscoveryResult
from backend.llm.openrouter import OpenRouterClient
from backend.services import llm_settings
from backend.tests.conftest import make_settings
from backend.tests.integration.test_api import USER_EMAIL, USER_PASSWORD, Api, _build_api

pytestmark = pytest.mark.integration


@pytest.fixture
async def api(tmp_path, database) -> AsyncIterator[Api]:  # noqa: ANN001
    router = OpenRouterClient(make_settings(tmp_path, gemini_api_key="ignored"), database=database)  # .env keys are not used
    async for value in _build_api(tmp_path, database, router):
        yield value


@pytest.fixture
async def admin(api: Api) -> AsyncIterator[httpx.AsyncClient]:
    async with api.client() as client:
        await api.login(client)
        yield client


async def test_keys_are_stored_encrypted_and_enable_their_models(api: Api, admin: httpx.AsyncClient) -> None:
    empty = (await admin.get("/api/settings/llm")).json()
    assert empty["connections"] == [] and empty["model_options"] == [] and empty["can_store_keys"] is True
    assert {"openai", "anthropic", "gemini", "deepseek", "qwen", "openrouter", "custom"} <= {
        provider["key"] for provider in empty["providers"]
    }
    config = (await admin.get("/api/config")).json()
    assert config["llm_configured"] is False and config["model_options"] == [] and config["default_model"] is None

    created = await admin.post("/api/settings/llm/connections", json={
        "provider": "openai", "api_key": "sk-test-secret-1234", "label": "Kantor", "models": ["gpt-5-mini", "gpt-5"],
    })
    assert created.status_code == 201, created.text
    connection = created.json()
    assert connection["key_hint"] == "…1234" and "sk-test" not in created.text
    assert connection["status"] == "unverified" and connection["source"] == "db"
    async with api.container.database.session() as session:
        row = (await session.execute(select(LlmConnection))).scalar_one()
    assert "sk-test" not in row.api_key_encrypted
    assert decrypt_key(key_cipher(api.container.settings), row.api_key_encrypted) == "sk-test-secret-1234"

    config = (await admin.get("/api/config")).json()
    assert config["models"] == ["openai:gpt-5-mini", "openai:gpt-5"] and config["default_model"] == "openai:gpt-5-mini"
    assert config["model_options"][0] == {
        "id": "openai:gpt-5-mini", "model": "gpt-5-mini", "provider": "openai", "provider_label": "OpenAI",
    }

    # Editing without a key keeps the stored one; disabling hides the models from the picker.
    updated = await admin.patch(f"/api/settings/llm/connections/{connection['id']}", json={"models": ["gpt-5"], "api_key": ""})
    assert updated.status_code == 200 and updated.json()["models"] == ["gpt-5"] and updated.json()["key_hint"] == "…1234"
    await admin.patch(f"/api/settings/llm/connections/{connection['id']}", json={"enabled": False})
    assert (await admin.get("/api/config")).json()["model_options"] == []

    assert (await admin.delete(f"/api/settings/llm/connections/{connection['id']}")).status_code == 204
    assert (await admin.get("/api/settings/llm")).json()["connections"] == []


async def test_discovery_preferences_and_validation(
    api: Api, admin: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple] = []

    async def fake_discover(provider, api_key, base_url, **kwargs):  # noqa: ANN001, ANN003, ANN202
        calls.append((provider, api_key, base_url))
        if api_key == "bad":
            return DiscoveryResult(False, "invalid_key", "The provider rejected this API key.")
        return DiscoveryResult(True, "ok", None, ["deepseek-chat", "deepseek-reasoner"], frozenset({"deepseek-chat"}))

    monkeypatch.setattr(llm_settings, "discover_models", fake_discover)
    found = (await admin.post("/api/settings/llm/discover", json={"provider": "deepseek", "api_key": "good"})).json()
    assert found["ok"] and found["models"] == [
        {"id": "deepseek-chat", "recommended": True}, {"id": "deepseek-reasoner", "recommended": False},
    ]
    rejected = (await admin.post("/api/settings/llm/discover", json={"provider": "deepseek", "api_key": "bad"})).json()
    assert rejected == {"ok": False, "status": "invalid_key", "error": "The provider rejected this API key.", "models": []}

    first = (await admin.post("/api/settings/llm/connections", json={
        "provider": "deepseek", "api_key": "good-key-0001", "models": ["deepseek-chat"],
    })).json()
    await admin.post("/api/settings/llm/connections", json={
        "provider": "custom", "api_key": "local-key-0002", "base_url": "http://ollama.local:11434/v1/",
        "models": ["llama3.1"],
    })
    # Discovery of a saved connection uses its stored key and records the result.
    checked = (await admin.post("/api/settings/llm/discover", json={"provider": "deepseek", "connection_id": first["id"]})).json()
    assert checked["ok"] and calls[-1] == ("deepseek", "good-key-0001", None)
    listed = {row["provider"]: row for row in (await admin.get("/api/settings/llm")).json()["connections"]}
    assert listed["deepseek"]["status"] == "ok" and listed["custom"]["base_url"] == "http://ollama.local:11434/v1"

    preferences = await admin.put("/api/settings/llm/preferences", json={
        "default_model": "custom:llama3.1", "fallback_models": ["deepseek:deepseek-chat"],
    })
    assert preferences.status_code == 200
    assert preferences.json()["default_model"] == "custom:llama3.1"
    assert preferences.json()["fallback_models"] == ["deepseek:deepseek-chat"]
    assert (await admin.get("/api/config")).json()["default_model"] == "custom:llama3.1"
    unknown = await admin.put("/api/settings/llm/preferences", json={"default_model": "openai:gpt-5", "fallback_models": []})
    assert unknown.status_code == 422 and unknown.json()["error"]["code"] == "model_not_available"

    for body, code in (
        ({"provider": "nope", "api_key": "k"}, "unknown_provider"),
        ({"provider": "custom", "api_key": "k"}, "base_url_required"),
        ({"provider": "custom", "api_key": "k", "base_url": "file:///etc/passwd"}, "invalid_base_url"),
    ):
        response = await admin.post("/api/settings/llm/connections", json=body)
        assert response.status_code == 422 and response.json()["error"]["code"] == code
    assert (await admin.patch("/api/settings/llm/connections/env", json={"label": "x"})).status_code == 404


async def test_settings_are_admin_only(api: Api) -> None:
    async with api.client() as client:
        assert (await client.get("/api/settings/llm")).status_code == 401
        await api.login(client, USER_EMAIL, USER_PASSWORD)
        assert (await client.get("/api/settings/llm")).status_code == 403
        denied = await client.post("/api/settings/llm/connections", json={"provider": "openai", "api_key": "k"})
        assert denied.status_code == 403
