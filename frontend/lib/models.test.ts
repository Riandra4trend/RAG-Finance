import { describe, expect, it } from "vitest";

import { groupModelOptions, resolveChatModel, splitModelId } from "@/lib/models";
import type { ModelOption } from "@/types/api";

function option(provider: string, providerLabel: string, model: string): ModelOption {
  return { id: `${provider}:${model}`, model, provider, provider_label: providerLabel };
}

const OPTIONS = [
  option("gemini", "Google Gemini", "gemini-3.6-flash"),
  option("openai", "OpenAI", "gpt-5-mini"),
  option("gemini", "Google Gemini", "gemini-3.6-pro"),
  option("openrouter", "OpenRouter", "deepseek/deepseek-v4-flash:free"),
];

describe("groupModelOptions", () => {
  it("groups by provider in the order providers first appear", () => {
    const groups = groupModelOptions(OPTIONS);
    expect(groups.map((group) => group.label)).toEqual(["Google Gemini", "OpenAI", "OpenRouter"]);
    expect(groups[0].options.map((item) => item.model)).toEqual(["gemini-3.6-flash", "gemini-3.6-pro"]);
    expect(groups[2].options[0].id).toBe("openrouter:deepseek/deepseek-v4-flash:free");
  });

  it("returns no groups without options", () => {
    expect(groupModelOptions([])).toEqual([]);
  });
});

describe("splitModelId", () => {
  it("splits on the first colon only", () => {
    expect(splitModelId("openrouter:deepseek/deepseek-v4-flash:free")).toEqual({
      provider: "openrouter",
      model: "deepseek/deepseek-v4-flash:free",
    });
  });

  it("keeps an unqualified name from older conversations", () => {
    expect(splitModelId("gemini-2.5-flash")).toEqual({ provider: null, model: "gemini-2.5-flash" });
  });
});

describe("resolveChatModel", () => {
  const config = { model_options: OPTIONS, default_model: "gemini:gemini-3.6-flash" };

  it("keeps a choice that is still offered", () => {
    expect(resolveChatModel("openai:gpt-5-mini", config)).toBe("openai:gpt-5-mini");
  });

  it("falls back to the default model when the choice is gone", () => {
    expect(resolveChatModel("anthropic:claude-sonnet-5", config)).toBe("gemini:gemini-3.6-flash");
    expect(resolveChatModel(null, config)).toBe("gemini:gemini-3.6-flash");
  });

  it("uses the first option when the default is not offered, and nothing without options", () => {
    expect(resolveChatModel(null, { model_options: OPTIONS, default_model: "anthropic:claude-sonnet-5" })).toBe(
      "gemini:gemini-3.6-flash",
    );
    expect(resolveChatModel("gemini:gemini-3.6-flash", { model_options: [], default_model: null })).toBeNull();
    expect(resolveChatModel(null, undefined)).toBeNull();
  });
});
