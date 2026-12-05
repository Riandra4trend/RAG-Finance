import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LlmSettingsView } from "@/components/settings/llm-settings-view";
import { makeConnection, makeSettings, modelOption } from "@/components/settings/test-fixtures";
import {
  createLlmConnection,
  deleteLlmConnection,
  discoverLlmModels,
  getConfig,
  getLlmSettings,
  updateLlmConnection,
  updateLlmPreferences,
} from "@/lib/api/endpoints";
import { ApiError } from "@/lib/api/client";
import { SETTINGS_MESSAGE } from "@/lib/messages/settings";
import { renderWithProviders } from "@/test/render";
import type { LlmConnection, LlmSettings } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  createLlmConnection: vi.fn(),
  deleteLlmConnection: vi.fn(),
  discoverLlmModels: vi.fn(),
  getConfig: vi.fn(),
  getLlmSettings: vi.fn(),
  updateLlmConnection: vi.fn(),
  updateLlmPreferences: vi.fn(),
}));

/** The server state behind the mocked endpoints. */
let server: LlmSettings;

function serve(settings: LlmSettings) {
  server = settings;
  vi.mocked(getLlmSettings).mockImplementation(async () => server);
}

async function findRow(name: string | RegExp) {
  return screen.findByRole("region", { name });
}

describe("LlmSettingsView", () => {
  beforeEach(() => {
    vi.mocked(getConfig).mockReset();
    vi.mocked(createLlmConnection).mockReset();
    vi.mocked(updateLlmConnection).mockReset();
    vi.mocked(deleteLlmConnection).mockReset();
    vi.mocked(discoverLlmModels).mockReset();
    vi.mocked(updateLlmPreferences).mockReset();
  });

  it("adds a provider: tests the key, preselects the recommended models and saves the row", async () => {
    const user = userEvent.setup();
    serve(makeSettings());
    vi.mocked(discoverLlmModels).mockResolvedValue({
      ok: true,
      status: "ok",
      error: null,
      models: [
        { id: "gpt-5-mini", recommended: true },
        { id: "gpt-5", recommended: false },
      ],
    });
    vi.mocked(createLlmConnection).mockImplementation(async (body) => {
      const created: LlmConnection = makeConnection({
        id: "conn-new",
        provider: body.provider,
        label: body.label ?? null,
        key_hint: "…test",
        models: body.models,
        status: "ok",
        last_checked_at: null,
      });
      server = { ...server, connections: [created], model_options: [modelOption("openai", "gpt-5-mini")] };
      return created;
    });
    renderWithProviders(<LlmSettingsView />);

    expect(await screen.findByText("No LLM provider configured")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add provider" }));

    const row = await findRow("New OpenAI key");
    expect(within(row).getByRole("combobox", { name: "Provider" })).toHaveValue("openai");
    expect(within(row).getByRole("link", { name: /Get an API key/ })).toHaveAttribute(
      "href",
      "https://platform.openai.com/api-keys",
    );
    // Base URL is editable for OpenAI (a proxy), with the default as placeholder.
    expect(within(row).getByLabelText(/Base URL/)).toHaveAttribute("placeholder", "https://api.openai.com/v1");

    // Testing needs a key.
    await user.click(within(row).getByRole("button", { name: "Test & load models" }));
    expect(within(row).getByText("Enter the API key.")).toBeInTheDocument();
    expect(discoverLlmModels).not.toHaveBeenCalled();

    const keyInput = within(row).getByLabelText("API key");
    expect(keyInput).toHaveAttribute("type", "password");
    await user.type(keyInput, "sk-test");
    await user.click(within(row).getByRole("button", { name: "Show API key" }));
    expect(keyInput).toHaveAttribute("type", "text");

    await user.click(within(row).getByRole("button", { name: "Test & load models" }));
    expect(discoverLlmModels).toHaveBeenCalledWith({
      provider: "openai",
      api_key: "sk-test",
      base_url: null,
      connection_id: null,
    });
    expect(await within(row).findByRole("checkbox", { name: "gpt-5-mini Recommended" })).toBeChecked();
    expect(within(row).getByRole("checkbox", { name: "gpt-5" })).not.toBeChecked();
    expect(within(row).getByText("Working")).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Remove gpt-5-mini" })).toBeInTheDocument();

    // A model the provider did not list can be typed in.
    await user.type(within(row).getByRole("textbox", { name: "Add a model id manually" }), "o5-preview{Enter}");
    await user.click(within(row).getByRole("checkbox", { name: "gpt-5" }));

    await user.click(within(row).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(createLlmConnection).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createLlmConnection).mock.calls[0][0]).toEqual({
      provider: "openai",
      api_key: "sk-test",
      label: null,
      base_url: null,
      models: ["gpt-5-mini", "o5-preview", "gpt-5"],
      enabled: true,
      priority: 0,
    });

    // The saved row stays in place (with the models it listed) and now shows the saved key.
    const saved = await findRow("OpenAI");
    expect(within(saved).queryByText("Not saved")).not.toBeInTheDocument();
    expect(within(saved).getByLabelText("API key")).toHaveValue("");
    expect(within(saved).getByLabelText("API key")).toHaveAttribute("placeholder", "Saved key ••••test");
    expect(within(saved).getByRole("checkbox", { name: "gpt-5" })).toBeChecked();
    expect(within(saved).getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("updates a saved key without sending the key unless a new one is typed", async () => {
    const user = userEvent.setup();
    const connection = makeConnection();
    serve(makeSettings({ connections: [connection], model_options: [modelOption("anthropic", "claude-sonnet-5")] }));
    vi.mocked(updateLlmConnection).mockImplementation(async (_, body) => {
      const updated = { ...server.connections[0], ...body };
      server = { ...server, connections: [updated] };
      return updated;
    });
    renderWithProviders(<LlmSettingsView />);

    const row = await findRow("Anthropic (Claude) · Team key");
    const keyInput = within(row).getByLabelText("API key");
    expect(keyInput).toHaveValue("");
    expect(keyInput).toHaveAttribute("placeholder", "Saved key ••••a1B2");
    // Anthropic has a fixed base URL.
    expect(within(row).queryByLabelText(/Base URL/)).not.toBeInTheDocument();
    expect(within(row).getByRole("combobox", { name: "Provider" })).toBeDisabled();
    expect(within(row).getByRole("button", { name: "Save" })).toBeDisabled();

    await user.click(within(row).getByRole("checkbox", { name: "Enabled" }));
    await user.clear(within(row).getByLabelText("Priority"));
    await user.type(within(row).getByLabelText("Priority"), "2");
    await user.click(within(row).getByRole("button", { name: "Save" }));

    await waitFor(() => expect(updateLlmConnection).toHaveBeenCalledTimes(1));
    const [id, body] = vi.mocked(updateLlmConnection).mock.calls[0];
    expect(id).toBe("conn-1");
    expect(body).toEqual({ label: "Team key", models: ["claude-sonnet-5"], enabled: false, priority: 2 });
    expect(body).not.toHaveProperty("api_key");

    await user.type(keyInput, "sk-ant-new");
    await user.click(within(row).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(updateLlmConnection).toHaveBeenCalledTimes(2));
    expect(vi.mocked(updateLlmConnection).mock.calls[1][1]).toMatchObject({ api_key: "sk-ant-new" });
  });

  it("tests a saved key with the stored key and shows why it failed", async () => {
    const user = userEvent.setup();
    serve(makeSettings({ connections: [makeConnection({ status: "unverified", last_checked_at: null })] }));
    vi.mocked(discoverLlmModels).mockResolvedValue({
      ok: false,
      status: "quota",
      error: "You exceeded your current quota.",
      models: [],
    });
    renderWithProviders(<LlmSettingsView />);

    const row = await findRow("Anthropic (Claude) · Team key");
    expect(within(row).getByText("Not verified")).toBeInTheDocument();
    await user.click(within(row).getByRole("button", { name: "Test & load models" }));

    expect(discoverLlmModels).toHaveBeenCalledWith({
      provider: "anthropic",
      api_key: null,
      base_url: null,
      connection_id: "conn-1",
    });
    expect(await within(row).findByText("Quota exceeded")).toBeInTheDocument();
    expect(within(row).getByText("You exceeded your current quota.")).toBeInTheDocument();
    // The selection is unchanged by a failed test.
    expect(within(row).getByRole("button", { name: "Remove claude-sonnet-5" })).toBeInTheDocument();
  });

  it("suggests the next provider without a key and disables saving without SECRET_KEY", async () => {
    const user = userEvent.setup();
    serve(
      makeSettings({
        can_store_keys: false,
        connections: [makeConnection({ id: "conn-openai", provider: "openai", label: null, models: ["gpt-5-mini"] })],
      }),
    );
    renderWithProviders(<LlmSettingsView />);

    expect(await screen.findByText(SETTINGS_MESSAGE.KEY_STORAGE_UNAVAILABLE_TITLE)).toBeInTheDocument();
    expect(screen.queryByText(/SECRET_KEY/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add provider" }));
    const row = await findRow("New Anthropic (Claude) key");
    const save = within(row).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    expect(save).toHaveAccessibleDescription(SETTINGS_MESSAGE.SAVE_BLOCKED);

    await user.click(within(row).getByRole("button", { name: "Discard" }));
    expect(screen.queryByRole("region", { name: "New Anthropic (Claude) key" })).not.toBeInTheDocument();
  });

  it("reloads the list when a saved key no longer exists on the server", async () => {
    const user = userEvent.setup();
    serve(makeSettings({ connections: [makeConnection()] }));
    vi.mocked(updateLlmConnection).mockImplementation(async () => {
      // Removed on the server after the page loaded; another key replaced it.
      server = { ...server, connections: [makeConnection({ id: "conn-2", label: "New key" })] };
      throw new ApiError({ code: "not_found", message: "LLM connection not found.", status: 404 });
    });
    renderWithProviders(<LlmSettingsView />);

    const row = await findRow("Anthropic (Claude) · Team key");
    await user.click(within(row).getByRole("checkbox", { name: "Enabled" }));
    await user.click(within(row).getByRole("button", { name: "Save" }));

    expect(await findRow("Anthropic (Claude) · New key")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Anthropic (Claude) · Team key" })).not.toBeInTheDocument();
  });

  it("deletes a key after confirmation", async () => {
    const user = userEvent.setup();
    serve(makeSettings({ connections: [makeConnection()] }));
    vi.mocked(deleteLlmConnection).mockImplementation(async () => {
      server = { ...server, connections: [] };
    });
    renderWithProviders(<LlmSettingsView />);

    const row = await findRow("Anthropic (Claude) · Team key");
    await user.click(within(row).getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete this API key?" });
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(deleteLlmConnection).toHaveBeenCalledWith("conn-1"));
    expect(await screen.findByText("No LLM provider configured")).toBeInTheDocument();
  });

  it("saves the default model and the ordered fallbacks", async () => {
    const user = userEvent.setup();
    const options = [
      modelOption("gemini", "gemini-3.6-flash"),
      modelOption("gemini", "gemini-3.6-pro"),
      modelOption("openai", "gpt-5-mini"),
    ];
    serve(makeSettings({ connections: [makeConnection({ provider: "gemini" })], model_options: options }));
    vi.mocked(updateLlmPreferences).mockImplementation(async (body) => ({ ...server, ...body }));
    renderWithProviders(<LlmSettingsView />);

    const defaultSelect = await screen.findByLabelText("Default chat model");
    expect(within(defaultSelect).getAllByRole("group").map((group) => group.getAttribute("label"))).toEqual([
      "Google Gemini",
      "OpenAI",
    ]);
    const save = screen.getByRole("button", { name: "Save preferences" });
    expect(save).toBeDisabled();

    await user.selectOptions(defaultSelect, "gemini:gemini-3.6-flash");
    const add = screen.getByRole("combobox", { name: "Add a fallback model" });
    await user.selectOptions(add, "openai:gpt-5-mini");
    await user.selectOptions(add, "gemini:gemini-3.6-pro");
    await user.selectOptions(add, "gemini:gemini-3.6-flash");
    await user.click(screen.getByRole("button", { name: "Move gemini-3.6-pro (Google Gemini) up" }));
    await user.click(screen.getByRole("button", { name: "Remove gemini-3.6-flash (Google Gemini)" }));
    await user.click(save);

    await waitFor(() => expect(updateLlmPreferences).toHaveBeenCalledTimes(1));
    expect(vi.mocked(updateLlmPreferences).mock.calls[0][0]).toEqual({
      default_model: "gemini:gemini-3.6-flash",
      fallback_models: ["gemini:gemini-3.6-pro", "openai:gpt-5-mini"],
    });
  });
});
