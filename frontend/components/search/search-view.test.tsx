import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SearchView } from "@/components/search/search-view";
import { ApiError } from "@/lib/api/client";
import { getConfig, getFacets, searchResources } from "@/lib/api/endpoints";
import { navigation, setMockLocation } from "@/test/navigation";
import { renderWithProviders } from "@/test/render";
import type { AppConfig, QueryAnalysisTrace, ResourceFacets, SearchResponse } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  getConfig: vi.fn(),
  getFacets: vi.fn(),
  searchResources: vi.fn(),
}));

const DOC_ID = "5a0c4d0e-2f4b-4c8e-9a51-8d3f0b6e7a12";

const config: AppConfig = {
  app_name: "RAG Finance",
  version: "test",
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
  general_knowledge_fallback: false,
  embedding_model: "gemini-embedding-2",
  reranker: "none",
  ocr_available: false,
  max_upload_mb: 50,
  allowed_upload_extensions: [".pdf"],
};

const facets: ResourceFacets = {
  sources: [{ value: "djp", label: "DJP", count: 17 }],
  domains: [],
  document_types: [{ value: "PMK", label: "PMK", count: 9 }],
  statuses: [
    { value: "active", label: "Berlaku", count: 15 },
    { value: "revoked", label: "Dicabut", count: 2 },
  ],
  crawl_statuses: [],
  years: [],
};

const analysis: QueryAnalysisTrace = {
  original: "pph",
  domain: "tax",
  intent: "explanation",
  intents: ["explanation"],
  temporal_mode: "current",
  reference_year: null,
  wants_latest: false,
  regulation_refs: [],
  article_refs: [],
  institutions: [],
  document_types: [],
  tax_types: ["pph"],
  topics: ["pajak penghasilan"],
  keywords: ["pph"],
  expansions: [],
  is_followup: false,
  suggested_domain: null,
  retrieval_query: "pph pajak penghasilan",
  rewritten: true,
  extra: {},
};

const response: SearchResponse = {
  query: "pph",
  domain: "tax",
  analysis,
  results: [
    {
      document_id: DOC_ID,
      title: "Tarif Pemotongan Pajak Penghasilan Pasal 21",
      document_number: "PP 58 Tahun 2023",
      document_type: "PP",
      source: "djp",
      source_name: "DJP",
      issuer: "Pemerintah",
      status: "active",
      status_label: "Berlaku",
      effective_date: "2024-01-01",
      enactment_date: "2023-12-27",
      url: "https://peraturan.pajak.go.id/pp-58-2023",
      document_url: "https://peraturan.pajak.go.id/pp-58-2023.pdf",
      score: 0.82,
      hits: [
        {
          chunk_id: "chunk-1",
          location: "Pasal 2 ayat (1)",
          page_start: 3,
          page_end: 3,
          snippet: "Tarif efektif bulanan dikategorikan berdasarkan status PTKP.",
          score: 0.82,
          open_url: "https://peraturan.pajak.go.id/pp-58-2023.pdf#page=3",
        },
        {
          chunk_id: "chunk-2",
          location: "Pasal 3",
          page_start: 4,
          page_end: 5,
          snippet: "Tarif efektif harian dikenakan atas penghasilan harian.",
          score: 0.61,
          open_url: null,
        },
      ],
    },
  ],
  total_candidates: 42,
  took_ms: 812.4,
};

describe("SearchView", () => {
  beforeEach(() => {
    vi.mocked(getConfig).mockReset();
    vi.mocked(getConfig).mockResolvedValue(config);
    vi.mocked(getFacets).mockReset();
    vi.mocked(getFacets).mockResolvedValue(facets);
    vi.mocked(searchResources).mockReset();
    vi.mocked(searchResources).mockResolvedValue(response);
  });

  it("does not search until a query is submitted", async () => {
    setMockLocation("/search", "");
    renderWithProviders(<SearchView />);

    expect(screen.getByText("Search official regulations")).toBeInTheDocument();
    await userEvent.type(screen.getByRole("searchbox"), "  pph 21 ");
    await waitFor(() => expect(getFacets).toHaveBeenCalledWith("finance", expect.anything()));
    expect(searchResources).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(navigation.router.replace).toHaveBeenCalledWith("/search?q=pph+21&domain=finance", { scroll: false });
  });

  it("runs the search held in the URL and groups passages by document", async () => {
    setMockLocation("/search", "q=pph&domain=tax");
    renderWithProviders(<SearchView />);

    const title = await screen.findByRole("link", { name: response.results[0].title });
    expect(title).toHaveAttribute("href", `/resources/${DOC_ID}`);
    expect(searchResources).toHaveBeenCalledTimes(1);
    expect(searchResources).toHaveBeenCalledWith(
      { q: "pph", domain: "tax", source: undefined, document_type: undefined, status: undefined, limit: 20 },
      expect.anything(),
    );

    expect(screen.getByText("1 document · 42 passages · 812 ms")).toBeInTheDocument();
    expect(screen.getByText("pph pajak penghasilan")).toBeInTheDocument();
    const passages = within(screen.getByRole("list", { name: "Matching passages" })).getAllByRole("listitem");
    expect(passages).toHaveLength(2);
    expect(within(passages[0]).getByText("Pasal 2 ayat (1)")).toBeInTheDocument();
    expect(within(passages[0]).getByText("p. 3")).toBeInTheDocument();
    expect(within(passages[0]).getByRole("link", { name: /Open at passage/ })).toHaveAttribute(
      "href",
      "https://peraturan.pajak.go.id/pp-58-2023.pdf#page=3",
    );
    expect(within(passages[1]).getByText("pp. 4–5")).toBeInTheDocument();
    expect(within(passages[1]).queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Official file/ })).toHaveAttribute("href", response.results[0].document_url);
  });

  it("waits for the configured default domain instead of searching twice", async () => {
    setMockLocation("/search", "q=pph");
    renderWithProviders(<SearchView />);

    await screen.findByRole("link", { name: response.results[0].title });
    expect(searchResources).toHaveBeenCalledTimes(1);
    expect(searchResources).toHaveBeenCalledWith(expect.objectContaining({ q: "pph", domain: "finance" }), expect.anything());
  });

  it("keeps filter changes as a draft until the search is submitted", async () => {
    setMockLocation("/search", "q=pph&domain=tax");
    renderWithProviders(<SearchView />);
    await screen.findByRole("link", { name: response.results[0].title });
    await screen.findByRole("option", { name: "Berlaku (15)" });

    await userEvent.selectOptions(screen.getByLabelText("Status"), "active");
    expect(screen.getByText("Filters changed. Press Search to apply them.")).toBeInTheDocument();
    expect(navigation.router.replace).not.toHaveBeenCalled();
    expect(searchResources).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(navigation.router.replace).toHaveBeenCalledWith("/search?q=pph&domain=tax&status=active", { scroll: false });
  });

  it("does not repeat an identical search but re-runs a failed one on request", async () => {
    vi.mocked(searchResources).mockRejectedValueOnce(
      new ApiError({ code: "embedding_failed", message: "The embedding service is rate limited.", status: 422, stage: "embed" }),
    );
    setMockLocation("/search", "q=pph&domain=tax");
    renderWithProviders(<SearchView />);

    expect(await screen.findByText("The embedding service is rate limited.")).toBeInTheDocument();
    expect(screen.getByText("Stage: embed")).toBeInTheDocument();
    expect(searchResources).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    await screen.findByRole("link", { name: response.results[0].title });
    expect(searchResources).toHaveBeenCalledTimes(2);

    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(searchResources).toHaveBeenCalledTimes(2);
    expect(navigation.router.replace).not.toHaveBeenCalled();
  });
});
