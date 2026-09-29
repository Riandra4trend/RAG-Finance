import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LogDetailView } from "@/components/observability/log-detail-view";
import { ApiError } from "@/lib/api/client";
import { getConfig, getLog, getMe } from "@/lib/api/endpoints";
import { renderWithProviders } from "@/test/render";
import type { AppConfig, LogDetail } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  getConfig: vi.fn(),
  getLog: vi.fn(),
  getMe: vi.fn(),
}));

const ADMIN_ID = "7d1f9c1e-0000-4000-8000-000000000001";

function logEntry(overrides: Partial<LogDetail> = {}): LogDetail {
  return {
    id: "log-1",
    created_at: "2026-09-27T08:00:00Z",
    domain: "tax",
    query: "Berapa tarif PPh 21 karyawan tetap?",
    status: "general",
    is_sufficient: false,
    citation_count: 0,
    latency_ms: 4200,
    model: "gemini-2.5-flash",
    estimated_cost: 0.0012,
    warnings: [],
    user_id: ADMIN_ID,
    conversation_id: "conv-1",
    message_id: "msg-1",
    retrieval_query: "tarif pph pasal 21 pegawai tetap",
    query_analysis: {},
    candidates: [],
    final_context: [],
    context_tokens: 0,
    embedding_model: "gemini-embedding-2",
    reranker: "none",
    stage_latency: { understanding_ms: 3, retrieval_ms: 1300, general_generation_ms: 2800 },
    input_tokens: 900,
    output_tokens: 400,
    cited_chunk_ids: [],
    answer: "> **Jawaban umum — belum diverifikasi dengan dokumen resmi yang terindeks.**\n\n<b>Tarif</b> mengikuti Pasal 17.",
    error: null,
    ...overrides,
  };
}

describe("LogDetailView", () => {
  beforeEach(() => {
    vi.mocked(getLog).mockReset();
    vi.mocked(getConfig).mockResolvedValue({
      domains: [{ key: "tax", label: "Tax / Perpajakan", short_label: "Perpajakan", description: "", suggested_questions: [] }],
    } as unknown as AppConfig);
    vi.mocked(getMe).mockResolvedValue({ id: ADMIN_ID, email: "admin@example.com", role: "admin" });
  });

  it("shows the trace of a general answer, with the conversation link for its owner", async () => {
    vi.mocked(getLog).mockResolvedValue(logEntry());
    renderWithProviders(<LogDetailView id="log-1" />);

    expect(await screen.findByRole("heading", { name: "Retrieval trace" })).toBeInTheDocument();
    expect(screen.getByText("General answer")).toBeInTheDocument();
    expect(screen.getByText(/labelled general-knowledge answer without citations/)).toBeInTheDocument();
    expect(screen.getByText("Rewritten")).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Open conversation" })).toHaveAttribute("href", "/c/conv-1");
    // Answer HTML is never rendered as markup.
    expect(document.querySelector(".prose-answer")).toHaveTextContent("Jawaban umum — belum diverifikasi");
    expect(document.querySelector(".prose-answer b")).toBeNull();
  });

  it("hides the conversation link for another user's question", async () => {
    vi.mocked(getLog).mockResolvedValue(logEntry({ user_id: "someone-else" }));
    renderWithProviders(<LogDetailView id="log-1" />);

    expect(await screen.findByRole("heading", { name: "Retrieval trace" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open conversation" })).not.toBeInTheDocument();
  });

  it("maps cited chunks to the numbered context", async () => {
    vi.mocked(getLog).mockResolvedValue(
      logEntry({
        status: "success",
        is_sufficient: true,
        citation_count: 1,
        final_context: [
          { number: 1, chunk_id: "c1", document: "UU 7 Tahun 2021", location: "Pasal 7", tokens: 320, text: null },
          { number: 2, chunk_id: "c2", document: "PMK 168 Tahun 2023", location: "Pasal 5", tokens: 210, text: null },
        ],
        cited_chunk_ids: ["c2"],
        context_tokens: 530,
      }),
    );
    renderWithProviders(<LogDetailView id="log-1" />);

    const citations = (await screen.findByRole("heading", { name: "Citations" })).closest("section");
    expect(citations).toHaveTextContent("[2] PMK 168 Tahun 2023 · Pasal 5");
    expect(citations).not.toHaveTextContent("UU 7 Tahun 2021");
    expect(screen.getByText("Context text is not logged (LOG_RETRIEVAL_CONTEXT is off).")).toBeInTheDocument();
    expect(screen.getByText("530 tokens of evidence sent to the model.")).toBeInTheDocument();
  });

  it("shows which amended articles were pulled into the context", async () => {
    const note = { article: "Pasal 17", regulation: "UU 36 Tahun 2008", amended_by: "UU 7 Tahun 2021" };
    vi.mocked(getLog).mockResolvedValue(
      logEntry({
        status: "success",
        is_sufficient: true,
        final_context: [
          {
            number: 1, chunk_id: "c1", document: "UU 36 Tahun 2008", location: "Pasal 17 ayat (1)", tokens: 377,
            text: null, amendments: [{ role: "superseded", numbers: [2], ...note }],
          },
          {
            number: 3, chunk_id: "c3", document: "UU 36 Tahun 2008", location: "Pasal 17 ayat (5)", tokens: 179,
            text: null, amendments: [{ role: "superseded", numbers: [], asked: "UU 36 Tahun 2008", ...note }],
          },
          {
            number: 2, chunk_id: "c2", document: "UU 7 Tahun 2021", location: "Pasal 17 ayat (1)", tokens: 193,
            text: null, amendments: [{ role: "amending", numbers: [1], ...note }],
          },
        ],
        context_tokens: 570,
      }),
    );
    renderWithProviders(<LogDetailView id="log-1" />);

    expect(await screen.findByText("Old wording: Pasal 17 amended by UU 7 Tahun 2021; latest amended wording [2]"))
      .toBeInTheDocument();
    expect(screen.getByText("Amended wording of Pasal 17 UU 36 Tahun 2008 (UU 7 Tahun 2021); replaces [1]"))
      .toBeInTheDocument();
    expect(
      screen.getByText(
        "Old wording: Pasal 17 amended by UU 7 Tahun 2021; amended wording not in the evidence (the question names UU 36 Tahun 2008)",
      ),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Amended")).toHaveLength(2);
    expect(screen.getByText("Amendment")).toBeInTheDocument();
  });

  it("shows a not-found state for an unknown log id", async () => {
    vi.mocked(getLog).mockRejectedValue(new ApiError({ code: "not_found", message: "Log entry not found.", status: 404 }));
    renderWithProviders(<LogDetailView id="missing" />);

    expect(await screen.findByText("Log entry not found")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "All logs" })).toHaveAttribute("href", "/admin/logs");
  });
});
