import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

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
  models: ["gemini-2.5-flash"],
  default_model: "gemini-2.5-flash",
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
});
