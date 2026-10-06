import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { queryKeys } from "@/hooks/use-api";
import { getConfig, streamChat } from "@/lib/api/endpoints";
import { ChatProvider, useChat } from "@/providers/chat-provider";
import { setMockLocation } from "@/test/navigation";
import { renderWithProviders } from "@/test/render";
import type { AppConfig, ChatStreamEvent, Citation } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  getConfig: vi.fn(),
  streamChat: vi.fn(),
}));

const CONFIG: AppConfig = {
  app_name: "RAG Finance",
  version: "0.1.0",
  environment: "test",
  auth_enabled: false,
  domains: [{ key: "tax", label: "Tax / Perpajakan", short_label: "Perpajakan", description: "", suggested_questions: [] }],
  models: ["gemini:gemini-2.5-flash"],
  model_options: [
    { id: "gemini:gemini-2.5-flash", model: "gemini-2.5-flash", provider: "gemini", provider_label: "Google Gemini" },
  ],
  default_model: "gemini:gemini-2.5-flash",
  llm_configured: true,
  general_knowledge_fallback: true,
  embedding_model: "gemini-embedding-2",
  reranker: "none",
  ocr_available: false,
  max_upload_mb: 50,
  allowed_upload_extensions: [".pdf"],
};

function citation(number: number, score: number): Citation {
  return {
    number,
    chunk_id: `chunk-${number}`,
    document_id: `doc-${number}`,
    title: "Pajak Penghasilan",
    document_number: `UU ${number} Tahun 2008`,
    document_type: "UU",
    regulation_key: null,
    issuer: null,
    source: "djp",
    source_name: "DJP",
    source_type: "official_regulator",
    status: "active",
    status_label: "Berlaku",
    status_basis: null,
    is_historical: false,
    effective_date: null,
    enactment_date: null,
    location: null,
    parent_context: null,
    hierarchy: null,
    article: null,
    paragraph: null,
    chunk_type: null,
    page_start: null,
    page_end: null,
    url: null,
    document_url: null,
    file_url: null,
    open_url: null,
    excerpt: "",
    text: "",
    relations: [],
    score,
    cited: false,
  };
}

function Probe() {
  const { turn, send } = useChat();
  return (
    <>
      <button type="button" onClick={() => send("Gaji saya 200 juta, berapa PPh 21?", null)}>
        Send
      </button>
      {turn && (
        <output data-testid="turn" data-status={turn.status}>
          {JSON.stringify({
            mode: turn.answerMode,
            sources: turn.sources.map((item) => item.number),
            nearMisses: turn.nearMisses.map((item) => item.number),
          })}
        </output>
      )}
    </>
  );
}

beforeEach(() => {
  setMockLocation("/c/conv-1");
  vi.mocked(getConfig).mockResolvedValue(CONFIG);
});

describe("ChatProvider", () => {
  it("shows the refused evidence of a general answer as closest sources, even when the stream fails", async () => {
    const events: ChatStreamEvent[] = [
      {
        event: "sources",
        data: {
          sources: [citation(1, 0.2), citation(2, 0.9), citation(3, 0.5), citation(4, 0.7)],
          is_sufficient: true,
          near_misses: [],
        },
      },
      { event: "token", data: { text: "Saya belum menemukan dasar hukum yang cukup" } },
      { event: "answer_mode", data: { mode: "general", reason: "evidence_not_relevant" } },
      { event: "token", data: { text: "Jawaban umum — belum diverifikasi" } },
    ];
    vi.mocked(streamChat).mockImplementation(async function* () {
      yield* events; // ends without `done`: the general answer failed partway
    });
    renderWithProviders(
      <ChatProvider>
        <Probe />
      </ChatProvider>,
    );

    await userEvent.click(await screen.findByRole("button", { name: "Send" }));

    const turn = await screen.findByTestId("turn");
    await vi.waitFor(() => expect(turn).toHaveAttribute("data-status", "error"));
    expect(JSON.parse(turn.textContent ?? "")).toEqual({ mode: "general", sources: [], nearMisses: [2, 4, 3] });
  });

  it("sends the chosen model while it is offered, then falls back to the default model", async () => {
    const openai = { id: "openai:gpt-5-mini", model: "gpt-5-mini", provider: "openai", provider_label: "OpenAI" };
    vi.mocked(getConfig).mockResolvedValue({
      ...CONFIG,
      models: [...CONFIG.models, openai.id],
      model_options: [...CONFIG.model_options, openai],
    });
    vi.mocked(streamChat).mockImplementation(async function* () {
      yield { event: "error", data: { code: "llm_unavailable", message: "No model" } } as ChatStreamEvent;
    });
    function ModelProbe() {
      const { model, setModel, send, isStreaming } = useChat();
      return (
        <>
          <output data-testid="model">{model ?? "none"}</output>
          <button type="button" onClick={() => setModel("openai:gpt-5-mini")}>
            Use OpenAI
          </button>
          <button type="button" disabled={isStreaming} onClick={() => send("Tarif PPh 21?", null)}>
            Send
          </button>
        </>
      );
    }
    const { client } = renderWithProviders(
      <ChatProvider>
        <ModelProbe />
      </ChatProvider>,
    );

    expect(await screen.findByText("gemini:gemini-2.5-flash")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Use OpenAI" }));
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(1));
    expect(vi.mocked(streamChat).mock.calls[0][0]).toMatchObject({ model: "openai:gpt-5-mini" });

    // The OpenAI key was removed in the settings: its models leave the config.
    client.setQueryData(queryKeys.config, CONFIG);
    expect(await screen.findByText("gemini:gemini-2.5-flash")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Send" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(2));
    expect(vi.mocked(streamChat).mock.calls[1][0]).toMatchObject({ model: "gemini:gemini-2.5-flash" });
  });

  it("asks without a domain by default and shows the domain the server searched", async () => {
    vi.mocked(streamChat).mockImplementation(async function* () {
      yield {
        event: "conversation",
        data: {
          conversation_id: "conv-1",
          title: "Vendor",
          user_message_id: null, // not stored: a retry sends the question again
          assistant_message_id: "a1",
          domain: "finance", // provisional
          model: null,
        },
      } as ChatStreamEvent;
      yield { event: "domain", data: { requested: null, used: "tax", reason: "hints" } } as ChatStreamEvent;
      yield { event: "answer_mode", data: { mode: "hybrid", reason: "partial_evidence" } } as ChatStreamEvent;
      yield { event: "token", data: { text: "PPh 23 [1]." } } as ChatStreamEvent;
    });
    function DomainProbe() {
      const { domain, setDomain, send, turn, isStreaming, retry } = useChat();
      return (
        <>
          <output data-testid="choice">{domain ?? "auto"}</output>
          <button type="button" onClick={() => setDomain("tax")}>
            Pick tax
          </button>
          <button type="button" disabled={isStreaming} onClick={() => send("Bayar jasa vendor, ada pajaknya?", null)}>
            Send
          </button>
          <button type="button" disabled={isStreaming} onClick={retry}>
            Retry
          </button>
          {turn ? (
            <output data-testid="turn" data-status={turn.status}>
              {JSON.stringify({ domain: turn.domain, reason: turn.domainReason, mode: turn.answerMode, text: turn.answer })}
            </output>
          ) : null}
        </>
      );
    }
    setMockLocation("/");
    renderWithProviders(
      <ChatProvider>
        <DomainProbe />
      </ChatProvider>,
    );

    expect(screen.getByTestId("choice")).toHaveTextContent("auto"); // "Otomatis" is the default
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(1));
    expect(vi.mocked(streamChat).mock.calls[0][0]).not.toHaveProperty("domain");
    const turn = await screen.findByTestId("turn");
    await vi.waitFor(() => expect(turn).toHaveAttribute("data-status", "error")); // the mock ends without `done`
    expect(JSON.parse(turn.textContent ?? "")).toEqual({
      domain: "tax",
      reason: "hints",
      mode: "hybrid",
      text: "PPh 23 [1].",
    });

    // A retry repeats the automatic request; a chosen domain is sent.
    await userEvent.click(screen.getByRole("button", { name: "Pick tax" }));
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(2));
    expect(vi.mocked(streamChat).mock.calls[1][0]).not.toHaveProperty("domain");
    await waitFor(() => expect(screen.getByRole("button", { name: "Send" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(3));
    expect(vi.mocked(streamChat).mock.calls[2][0]).toMatchObject({ domain: "tax" });
  });
});
