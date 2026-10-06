import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef, type ComponentProps } from "react";
import { describe, expect, it, vi } from "vitest";

import { Composer } from "@/components/chat/composer";
import { renderWithProviders } from "@/test/render";
import type { ModelOption } from "@/types/api";

const OPTIONS: ModelOption[] = [
  { id: "gemini:gemini-3.6-flash", model: "gemini-3.6-flash", provider: "gemini", provider_label: "Google Gemini" },
  { id: "gemini:gemini-3.6-pro", model: "gemini-3.6-pro", provider: "gemini", provider_label: "Google Gemini" },
  {
    id: "openrouter:deepseek/deepseek-v4-flash:free",
    model: "deepseek/deepseek-v4-flash:free",
    provider: "openrouter",
    provider_label: "OpenRouter",
  },
];

function renderComposer(props: Partial<ComponentProps<typeof Composer>> = {}) {
  const onModelChange = vi.fn();
  renderWithProviders(
    <Composer
      value=""
      onChange={vi.fn()}
      onSubmit={vi.fn()}
      onStop={vi.fn()}
      isStreaming={false}
      textareaRef={createRef<HTMLTextAreaElement>()}
      domains={[]}
      domain="tax"
      onDomainChange={vi.fn()}
      modelOptions={OPTIONS}
      model="gemini:gemini-3.6-flash"
      onModelChange={onModelChange}
      canConfigureModels
      {...props}
    />,
  );
  return { onModelChange };
}

describe("Composer model selector", () => {
  it("lists only the configured models, grouped by provider, and sends the qualified id", async () => {
    const user = userEvent.setup();
    const { onModelChange } = renderComposer();

    const select = screen.getByRole("combobox", { name: "Model" });
    expect(select).toHaveValue("gemini:gemini-3.6-flash");
    const groups = within(select).getAllByRole("group");
    expect(groups.map((group) => group.getAttribute("label"))).toEqual(["Google Gemini", "OpenRouter"]);
    expect(within(groups[0]).getAllByRole("option").map((item) => item.textContent)).toEqual([
      "gemini-3.6-flash",
      "gemini-3.6-pro",
    ]);
    expect(within(select).queryByRole("option", { name: /gpt|claude/ })).not.toBeInTheDocument();

    await user.selectOptions(select, "deepseek/deepseek-v4-flash:free");
    expect(onModelChange).toHaveBeenCalledWith("openrouter:deepseek/deepseek-v4-flash:free");
  });

  it("links administrators to the settings page when no model is configured", () => {
    renderComposer({ modelOptions: [], model: null });
    expect(screen.queryByRole("combobox", { name: "Model" })).not.toBeInTheDocument();
    expect(screen.getByText(/No chat model configured/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add an API key" })).toHaveAttribute("href", "/settings");
  });

  it("asks other users to contact an administrator", () => {
    renderComposer({ modelOptions: [], model: null, canConfigureModels: false });
    expect(screen.getByText(/Ask an administrator to add an API key/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Add an API key" })).not.toBeInTheDocument();
  });

  it("shows neither a menu nor a hint while the config loads", () => {
    renderComposer({ modelOptions: null, model: null });
    expect(screen.queryByRole("combobox", { name: "Model" })).not.toBeInTheDocument();
    expect(screen.queryByText(/No chat model configured/)).not.toBeInTheDocument();
  });

  it("needs no menu for a single model", () => {
    renderComposer({ modelOptions: OPTIONS.slice(0, 1) });
    expect(screen.queryByRole("combobox", { name: "Model" })).not.toBeInTheDocument();
    expect(screen.queryByText(/No chat model configured/)).not.toBeInTheDocument();
  });
});
