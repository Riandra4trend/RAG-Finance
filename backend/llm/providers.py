"""LLM providers that can be configured in Settings (or through .env).

Every provider except Anthropic is reached through an OpenAI-compatible chat-completions
endpoint; Anthropic uses its own Messages API (backend/llm/anthropic_chat.py). A chat model is
addressed by a qualified id "<provider>:<model>" (split on the first colon only: OpenRouter
model names contain colons themselves).
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

Protocol = Literal["openai", "anthropic"]

# Model names that are not chat models (embeddings, speech, images, moderation...).
_NOT_CHAT = re.compile(
    r"embed|embedding|tts|whisper|transcri|audio|realtime|speech|image|imagen|dall-e|vision-preview|"
    r"moderation|rerank|veo|lyria|guard|aqa|live|search-preview|computer-use|babbage|davinci",
    re.IGNORECASE,
)


def _chat_only(model: str) -> bool:
    return not _NOT_CHAT.search(model)


def _openai_chat(model: str) -> bool:
    return bool(re.match(r"(gpt-|o\d|chatgpt-)", model)) and _chat_only(model) and "instruct" not in model


def _gemini_chat(model: str) -> bool:
    return model.startswith("gemini") and _chat_only(model)


@dataclass(frozen=True)
class ProviderSpec:
    key: str
    label: str
    protocol: Protocol
    default_base_url: str | None
    recommended_models: tuple[str, ...] = ()
    key_url: str | None = None
    base_url_editable: bool = False
    # Keeps the chat models of a provider's model listing.
    model_filter: Callable[[str], bool] = field(default=_chat_only)
    # Request quirks (OpenAI protocol).
    send_temperature: bool = True
    stream_usage: bool = True  # stream_options.include_usage
    max_tokens_field: str = "max_tokens"
    thinking_headroom: bool = False  # reasoning tokens count toward the output limit

    @property
    def base_url_required(self) -> bool:
        return self.default_base_url is None


PROVIDERS: dict[str, ProviderSpec] = {
    spec.key: spec
    for spec in (
        ProviderSpec(
            key="openai", label="OpenAI", protocol="openai", default_base_url="https://api.openai.com/v1",
            recommended_models=("gpt-5", "gpt-5-mini", "gpt-5-nano", "gpt-4.1", "gpt-4.1-mini"),
            key_url="https://platform.openai.com/api-keys", base_url_editable=True, model_filter=_openai_chat,
            # Reasoning models accept only the default temperature and count reasoning tokens
            # toward max_completion_tokens.
            send_temperature=False, max_tokens_field="max_completion_tokens", thinking_headroom=True,
        ),
        ProviderSpec(
            key="anthropic", label="Anthropic (Claude)", protocol="anthropic",
            default_base_url="https://api.anthropic.com",
            recommended_models=("claude-opus-5", "claude-sonnet-5", "claude-haiku-4-5"),
            key_url="https://platform.claude.com/settings/keys",
            model_filter=lambda model: model.startswith("claude"),
            send_temperature=False, stream_usage=False, thinking_headroom=True,
        ),
        ProviderSpec(
            key="gemini", label="Google Gemini", protocol="openai",
            default_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            recommended_models=(
                "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite",
                "gemini-3.1-flash-lite",
            ),
            key_url="https://aistudio.google.com/apikey", model_filter=_gemini_chat,
            send_temperature=False, thinking_headroom=True,
        ),
        ProviderSpec(
            key="deepseek", label="DeepSeek", protocol="openai", default_base_url="https://api.deepseek.com",
            recommended_models=("deepseek-chat", "deepseek-reasoner"),
            key_url="https://platform.deepseek.com/api_keys",
        ),
        ProviderSpec(
            key="qwen", label="Qwen (Alibaba Cloud)", protocol="openai",
            default_base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            recommended_models=("qwen-max", "qwen-plus", "qwen-turbo", "qwen3-max"),
            key_url="https://www.alibabacloud.com/help/en/model-studio/get-api-key", base_url_editable=True,
        ),
        ProviderSpec(
            key="openrouter", label="OpenRouter", protocol="openai", default_base_url="https://openrouter.ai/api/v1",
            recommended_models=("deepseek/deepseek-v4-flash", "anthropic/claude-sonnet-5", "openai/gpt-5-mini"),
            key_url="https://openrouter.ai/settings/keys", stream_usage=False,
        ),
        ProviderSpec(
            key="mistral", label="Mistral AI", protocol="openai", default_base_url="https://api.mistral.ai/v1",
            recommended_models=("mistral-large-latest", "mistral-medium-latest", "mistral-small-latest"),
            key_url="https://console.mistral.ai/api-keys", stream_usage=False,
        ),
        ProviderSpec(
            key="xai", label="xAI (Grok)", protocol="openai", default_base_url="https://api.x.ai/v1",
            recommended_models=("grok-4", "grok-4-fast"), key_url="https://console.x.ai",
        ),
        ProviderSpec(
            key="groq", label="Groq", protocol="openai", default_base_url="https://api.groq.com/openai/v1",
            recommended_models=("llama-3.3-70b-versatile", "openai/gpt-oss-120b"),
            key_url="https://console.groq.com/keys", stream_usage=False,
        ),
        ProviderSpec(
            key="custom", label="Custom (OpenAI-compatible)", protocol="openai", default_base_url=None,
            base_url_editable=True, stream_usage=False,
        ),
    )
}


def provider_spec(key: str) -> ProviderSpec:
    try:
        return PROVIDERS[key]
    except KeyError as exc:
        raise ValueError(f"Unknown LLM provider '{key}'.") from exc


def qualify(provider: str, model: str) -> str:
    return f"{provider}:{model}"


def split_model_id(model_id: str) -> tuple[str | None, str]:
    """("gemini", "gemini-3.6-flash") for "gemini:gemini-3.6-flash"; (None, name) for a bare name."""
    provider, sep, model = model_id.partition(":")
    if sep and provider in PROVIDERS and model:
        return provider, model
    return None, model_id


def recommended_first(models: list[str], spec: ProviderSpec) -> list[str]:
    """Chat models of a listing: the recommended ones in their order, then the rest sorted."""
    chat = sorted({model for model in models if spec.model_filter(model)})
    preferred = [model for model in spec.recommended_models if model in chat]
    return preferred + [model for model in chat if model not in preferred]
