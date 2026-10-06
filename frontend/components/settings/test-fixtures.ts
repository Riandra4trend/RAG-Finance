import type { LlmConnection, LlmSettings, ModelOption, ProviderInfo } from "@/types/api";

/** Test data for the settings components (imported by *.test.tsx only). */

export const PROVIDERS: ProviderInfo[] = [
  {
    key: "openai",
    label: "OpenAI",
    protocol: "openai",
    default_base_url: "https://api.openai.com/v1",
    base_url_required: false,
    base_url_editable: true,
    recommended_models: ["gpt-5-mini"],
    key_url: "https://platform.openai.com/api-keys",
  },
  {
    key: "anthropic",
    label: "Anthropic (Claude)",
    protocol: "anthropic",
    default_base_url: "https://api.anthropic.com",
    base_url_required: false,
    base_url_editable: false,
    recommended_models: ["claude-sonnet-5"],
    key_url: "https://console.anthropic.com/settings/keys",
  },
  {
    key: "gemini",
    label: "Google Gemini",
    protocol: "openai",
    default_base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
    base_url_required: false,
    base_url_editable: false,
    recommended_models: ["gemini-3.6-flash"],
    key_url: "https://aistudio.google.com/apikey",
  },
  {
    key: "custom",
    label: "Custom (OpenAI-compatible)",
    protocol: "openai",
    default_base_url: null,
    base_url_required: true,
    base_url_editable: true,
    recommended_models: [],
    key_url: null,
  },
];

export function makeConnection(overrides: Partial<LlmConnection> = {}): LlmConnection {
  return {
    id: "conn-1",
    source: "db",
    read_only: false,
    provider: "anthropic",
    label: "Team key",
    base_url: null,
    key_hint: "…a1B2",
    models: ["claude-sonnet-5"],
    enabled: true,
    priority: 0,
    status: "ok",
    status_message: null,
    last_checked_at: "2026-09-28T10:00:00Z",
    ...overrides,
  };
}

export function modelOption(provider: string, model: string): ModelOption {
  const label = PROVIDERS.find((item) => item.key === provider)?.label ?? provider;
  return { id: `${provider}:${model}`, model, provider, provider_label: label };
}

export function makeSettings(overrides: Partial<LlmSettings> = {}): LlmSettings {
  return {
    providers: PROVIDERS,
    connections: [],
    default_model: null,
    fallback_models: [],
    model_options: [],
    can_store_keys: true,
    ...overrides,
  };
}
