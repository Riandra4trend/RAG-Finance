import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DebugView } from "@/components/observability/debug-view";
import { ApiError } from "@/lib/api/client";
import { debugRetrieve, getConfig, listSources } from "@/lib/api/endpoints";
import { renderWithProviders } from "@/test/render";
import type { AppConfig, DebugRetrieveResponse, SourceInfo } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  debugRetrieve: vi.fn(),
  getConfig: vi.fn(),
  listSources: vi.fn(),
}));

const CONFIG: AppConfig = {
  app_name: "RAG Finance",
  version: "0.1.0",
  environment: "test",
  auth_enabled: false,
  domains: [
    { key: "finance", label: "Finance / Keuangan", short_label: "Keuangan", description: "", suggested_questions: [] },
    { key: "tax", label: "Tax / Perpajakan", short_label: "Perpajakan", description: "", suggested_questions: [] },
  ],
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

function source(key: string, name: string, domain: string): SourceInfo {
  return {
    key,
    name,
    issuer: null,
    domain,
    source_type: "official_regulator",
    authority_score: 1,
    base_url: null,
    description: null,
    enabled: true,
    crawl_status: "completed",
    last_crawled_at: null,
    last_success_at: null,
    last_error: null,
    last_discovered_count: null,
    chunk_count: 1200,
  };
}

const RESULT: DebugRetrieveResponse = {
  trace: {
    analysis: {
      original: "tarif pph 21",
      domain: "tax",
      intent: "rate",
      intents: ["rate"],
      temporal_mode: "current",
      reference_year: null,
      wants_latest: false,
      regulation_refs: [],
      article_refs: [],
      institutions: [],
      document_types: [],
      tax_types: ["PPh"],
      topics: ["pph 21"],
      keywords: ["tarif"],
      expansions: [],
      is_followup: false,
      suggested_domain: null,
      retrieval_query: "tarif pph 21",
      rewritten: false,
      extra: {},
    },
    filters: { domain: "tax", sources: ["djp_peraturan"], document_types: [], statuses: [] },
    keyword_queries: [{ tier: "all", tsquery: "'tarif' & 'pph'" }],
    embedding_model: "gemini-embedding-2",
    timings: { embed_query_ms: 1150, total_ms: 1400, vector_unavailable: 1 },
    vector_candidates: [],
    keyword_candidates: [],
    ranked: [],
    rerank: { provider: "none", applied: false },
    removed: [],
    selected: [],
    other_domain_matches: [],
    missing_regulations: ["UU 7 Tahun 2021"],
    is_sufficient: false,
  },
  evidence: [],
  prompt: null,
  is_sufficient: false,
};

describe("DebugView", () => {
  beforeEach(() => {
    vi.mocked(debugRetrieve).mockReset();
    vi.mocked(getConfig).mockResolvedValue(CONFIG);
    vi.mocked(listSources).mockResolvedValue([
      source("bi_jdih", "Bank Indonesia JDIH", "finance"),
      source("djp_peraturan", "DJP Peraturan", "tax"),
    ]);
  });

  it("spends no embedding quota until the query is submitted", async () => {
    const user = userEvent.setup();
    vi.mocked(debugRetrieve).mockResolvedValue(RESULT);
    renderWithProviders(<DebugView />);

    const run = screen.getByRole("button", { name: "Run retrieval" });
    expect(run).toBeDisabled();
    await user.type(screen.getByLabelText("Question"), "tarif pph 21");
    await screen.findByRole("option", { name: "Tax / Perpajakan" });
    await user.selectOptions(screen.getByLabelText("Domain"), "tax");
    expect(debugRetrieve).not.toHaveBeenCalled();

    // Only the chosen domain's sources are offered; no reranker is configured.
    expect(await screen.findByRole("checkbox", { name: "DJP Peraturan" })).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: "Bank Indonesia JDIH" })).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Use reranker" })).toBeDisabled();

    await user.click(screen.getByRole("checkbox", { name: "DJP Peraturan" }));
    await user.click(run);

    expect(debugRetrieve).toHaveBeenCalledTimes(1);
    expect(vi.mocked(debugRetrieve).mock.calls[0][0]).toEqual({
      query: "tarif pph 21",
      domain: "tax",
      sources: ["djp_peraturan"],
      use_reranker: false,
      include_prompt: false,
    });

    expect(await screen.findByText("Insufficient evidence.")).toBeInTheDocument();
    expect(screen.getByText(/labelled general-knowledge answer/)).toBeInTheDocument();
    expect(screen.getByText("Named but not indexed in this domain: UU 7 Tahun 2021")).toBeInTheDocument();
    expect(screen.getByText(/vector search was skipped/)).toBeInTheDocument();
    expect(screen.getByText("'tarif' & 'pph'")).toBeInTheDocument();
  });

  it("predicts the deterministic no-answer when the fallback is on but no LLM is configured", async () => {
    const user = userEvent.setup();
    vi.mocked(getConfig).mockResolvedValue({ ...CONFIG, llm_configured: false });
    vi.mocked(debugRetrieve).mockResolvedValue(RESULT);
    renderWithProviders(<DebugView />);

    await user.type(screen.getByLabelText("Question"), "tarif pph 21");
    await user.click(screen.getByRole("button", { name: "Run retrieval" }));

    expect(await screen.findByText("Insufficient evidence.")).toBeInTheDocument();
    expect(screen.getByText(/no sufficient legal basis was found/)).toBeInTheDocument();
    expect(screen.queryByText(/labelled general-knowledge answer/)).not.toBeInTheDocument();
  });

  it("does not retry a failed run on its own", async () => {
    const user = userEvent.setup();
    vi.mocked(debugRetrieve).mockRejectedValue(
      new ApiError({ code: "embedding_failed", message: "Embedding quota exhausted.", status: 422, stage: "embed" }),
    );
    renderWithProviders(<DebugView />);

    await user.type(screen.getByLabelText("Question"), "tarif pph 21");
    await user.click(screen.getByRole("button", { name: "Run retrieval" }));

    expect(await screen.findByText("Embedding quota exhausted.")).toBeInTheDocument();
    expect(debugRetrieve).toHaveBeenCalledTimes(1);
  });
});
